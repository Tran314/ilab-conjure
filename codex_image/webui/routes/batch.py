"""Batch cartesian generation routes.

``POST /api/batch-generate`` expands style x template reference-asset
selections into one standard generation task per combination and enqueues
them through the regular queue. ``GET /api/batch/{batch_id}`` aggregates the
group status; ``POST /api/batch/{batch_id}/retry-failed`` re-queues the failed
combinations one task at a time (no batch atomicity — partial success stays).
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from codex_image.webui.batch_generation import (
    MAX_BATCH_REFERENCE_ASSETS,
    MAX_BATCH_TASKS,
    MAX_BATCH_TEMPLATE_ASSETS,
    batch_reference_image_order,
    cartesian_pairs,
    new_batch_id,
    summarize_batch,
)
from codex_image.webui.context import WebUIContext
from codex_image.webui.routes.generation import (
    codex_mode_for_binding,
    commit_reference_assets,
    persist_generation_submission,
    prepare_generation_submission,
    request_auth_source,
    validate_task_image_resources,
)
from codex_image.webui.image_uploads import (
    InvalidRasterImage,
    validate_raster_image,
)
from codex_image.webui.plan_executor import bytes_to_data_url
from codex_image.webui.plan_executor import (
    file_to_data_url as _file_to_data_url,
)
from codex_image.webui.reference_image_order import ordered_reference_data_urls
from codex_image.webui.storage_utils import utc_now
from codex_image.webui.cancellation import USER_CANCELLATION_ERROR
from codex_image.webui.task_enrichment import (
    with_file_urls as _with_file_urls,
)
from codex_image.webui.task_outputs import retryable_failed_output_indexes as _retryable_failed_output_indexes


class BatchImageInput(BaseModel):
    """One cartesian-side selection: a stored image id or a fresh upload."""

    kind: str
    id: str | None = None
    data_url: str | None = None
    name: str | None = None


class BatchGenerateRequest(BaseModel):
    reference_images: list[BatchImageInput] = Field(min_length=1)
    template_images: list[BatchImageInput] = Field(min_length=1)
    prompt: str = Field(min_length=1)
    ui_language: str = "zh-CN"
    canonical_model_id: str | None = None
    provider_id: str | None = None
    binding_id: str | None = None
    parameters_json: str | None = None
    main_model: str | None = None
    prompt_fidelity: str | None = None
    prompt_for_model: str | None = None
    model: str | None = None
    size: str | None = None
    resolution: str | None = None
    ratio: str | None = None
    orientation: str | None = None
    quality: str | None = None
    background: str | None = None
    output_format: str | None = None
    moderation: str | None = None
    output_compression: str | None = None
    n: int | None = Field(default=None, ge=1, le=4)
    codex_mode: str | None = None
    api_mode: str | None = None
    api_provider_id: str | None = None

    @field_validator("prompt")
    @classmethod
    def validate_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must not be empty")
        return value


def _batch_tasks(ctx: WebUIContext, batch_id: str) -> list[dict[str, Any]]:
    return [
        summary
        for summary in ctx.storage.task_index.list_summaries()
        if str(summary.get("batch_id") or "") == batch_id
    ]


def _decode_batch_upload(data_url: str, *, filename: str | None) -> Any:
    """Decode one base64 data-URL upload through the shared raster validation."""
    if not data_url.startswith("data:"):
        raise HTTPException(status_code=422, detail="Upload entries must carry a data: URL")
    header, _, encoded = data_url.partition(",")
    if "base64" not in header:
        raise HTTPException(status_code=422, detail="Upload data URLs must be base64-encoded")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Upload data URL is not valid base64") from exc
    try:
        return validate_raster_image(data, filename=filename)
    except InvalidRasterImage as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _predicted_upload_asset(image: Any) -> dict[str, Any]:
    """Predicted reference-asset identity for a not-yet-committed upload."""
    return {
        "id": image.sha256,
        "sha256": image.sha256,
        "filename": image.filename,
        "mime_type": image.mime_type,
        "size_bytes": len(image.data),
    }


def _batch_side_inputs(
    ctx: WebUIContext,
    entries: list[BatchImageInput],
    *,
    field: str,
) -> tuple[list[str], dict[str, str], list[Any], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Resolve one cartesian side into durable image ids.

    Every stored id (gallery item or reference asset) must exist in exactly one
    store; uploads are validated as rasters and keyed by their content sha256 —
    committing them to the reference asset store happens once for the whole
    batch, after validation. Returns the ordered id list, each id's store kind,
    the validated uploads, the predicted upload asset dicts (input order), and
    the stored-item metadata by id.
    """
    ids: list[str] = []
    kinds: dict[str, str] = {}
    uploads: list[Any] = []
    predicted: list[dict[str, Any]] = []
    stored: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry.kind == "upload":
            if not entry.data_url:
                raise HTTPException(status_code=422, detail=f"{field} upload entries must carry a data URL")
            image = _decode_batch_upload(entry.data_url, filename=entry.name)
            if image.sha256 in kinds:
                continue
            uploads.append(image)
            predicted.append(_predicted_upload_asset(image))
            kinds[image.sha256] = "asset"
            ids.append(image.sha256)
            continue
        if entry.kind not in {"gallery", "asset"} or not entry.id:
            raise HTTPException(status_code=422, detail=f"{field} entries must be gallery, asset or upload images")
        image_id = str(entry.id).strip()
        if image_id in kinds:
            continue
        item = _lookup_batch_image(ctx, image_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Image not found: {image_id}")
        kinds[image_id] = item[0]
        stored[image_id] = item[1]
        ids.append(image_id)
    if not ids:
        raise HTTPException(status_code=422, detail=f"{field} must select at least one image")
    limit = MAX_BATCH_REFERENCE_ASSETS if field == "reference_images" else MAX_BATCH_TEMPLATE_ASSETS
    if len(ids) > limit:
        raise HTTPException(status_code=422, detail=f"{field} supports at most {limit} images")
    return ids, kinds, uploads, predicted, stored


def _lookup_batch_image(ctx: WebUIContext, image_id: str) -> tuple[str, dict[str, Any]] | None:
    """Find one stored image in the gallery or reference asset store."""
    try:
        item = ctx.gallery_storage.read_item(image_id)
        image_path = ctx.gallery_storage.image_path(image_id)
    except (FileNotFoundError, ValueError):
        item = None
    if item is not None:
        result = dict(item)
        result["size_bytes"] = image_path.stat().st_size
        return "gallery", result
    try:
        asset = ctx.reference_asset_storage.read_item(image_id)
        asset_path = ctx.reference_asset_storage.image_path(image_id)
    except (FileNotFoundError, ValueError):
        return None
    result = dict(asset)
    result["size_bytes"] = asset_path.stat().st_size
    return "asset", result


def _default(value: Any, fallback: Any) -> Any:
    return fallback if value is None else value


def register_batch_routes(app: FastAPI, ctx: WebUIContext) -> None:
    @app.post("/api/batch-generate")
    def batch_generate(payload: BatchGenerateRequest) -> dict[str, Any]:
        h = ctx.route_helpers
        style_ids, style_kinds, style_uploads, style_predicted, style_stored = _batch_side_inputs(
            ctx, payload.reference_images, field="reference_images",
        )
        template_ids, template_kinds, template_uploads, template_predicted, template_stored = _batch_side_inputs(
            ctx, payload.template_images, field="template_images",
        )
        pairs = cartesian_pairs(style_ids, template_ids)
        if len(pairs) > MAX_BATCH_TASKS:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "batch_too_large",
                    "message": f"A batch supports at most {MAX_BATCH_TASKS} combinations.",
                },
            )

        auth_source = request_auth_source(ctx, payload.provider_id)
        if auth_source == "codex" and not h["codex_auth_checker"]():
            raise HTTPException(status_code=401, detail="Codex auth is not available")
        provider_hint = (
            payload.provider_id
            if auth_source == "api" and payload.provider_id
            else payload.api_provider_id
        )
        effective_api_provider_id = h["request_api_provider_id"](auth_source, provider_hint)
        effective_api_provider_name = h["request_api_provider_name"](auth_source, effective_api_provider_id)
        effective_api_mode = h["request_api_mode"](auth_source, payload.api_mode, effective_api_provider_id)
        effective_codex_mode = codex_mode_for_binding(
            payload.provider_id,
            payload.binding_id,
            h["request_codex_mode"](auth_source, payload.codex_mode),
        )
        effective_api_images_concurrency = h["request_api_images_concurrency"](
            auth_source, effective_api_provider_id,
        )
        requested_backend = h["backend_for_submit"](auth_source, effective_api_mode, effective_codex_mode)

        kinds = {**style_kinds, **template_kinds}
        stored_by_id = {**style_stored, **template_stored}
        uploads_by_id: dict[str, Any] = {}
        for image in [*style_uploads, *template_uploads]:
            uploads_by_id.setdefault(image.sha256, image)
        predicted_by_id: dict[str, dict[str, Any]] = {}
        for predicted in [*style_predicted, *template_predicted]:
            predicted_by_id.setdefault(str(predicted["id"]), predicted)

        batch_id = new_batch_id()
        created_at = utc_now()
        submitted: list[dict[str, Any]] = []
        total = len(pairs)
        main_model = _default(payload.main_model, "") or ""
        # Canonical submissions carry every parameter inside parameters_json;
        # legacy fallback fields are only read when no canonical selection is
        # supplied (mirrors generation_command_from_form).
        canonical = bool(
            str(payload.canonical_model_id or "").strip()
            and str(payload.provider_id or "").strip()
            and payload.parameters_json is not None
        )

        # Commit uploads into the reference asset store once for the whole
        # batch — content-addressed ids dedupe cross-side reuse, and the
        # protect_submission lock mirrors the single-task generate path so
        # concurrent deletion cannot race the commit.
        upload_images = list(uploads_by_id.values())
        with ctx.reference_asset_storage.protect_submission(uploads_by_id.keys()):
            committed_by_id: dict[str, dict[str, Any]] = {}
            if upload_images:
                committed_uploads = commit_reference_assets(
                    ctx,
                    uploads=upload_images,
                    predicted_assets=list(predicted_by_id.values()),
                )
                committed_by_id = {str(item.get("id") or item.get("sha256") or ""): item for item in committed_uploads}

            for index, pair in enumerate(pairs):
                pair_ids = [pair[0], pair[1]]
                image_order = batch_reference_image_order(pair, kinds)
                pair_assets = [
                    committed_by_id.get(image_id) or predicted_by_id[image_id]
                    for image_id in pair_ids
                    if kinds[image_id] == "asset"
                ]
                pair_galleries = [
                    stored_by_id[image_id]
                    for image_id in pair_ids
                    if kinds[image_id] == "gallery"
                ]
                validate_task_image_resources(reference_assets=pair_assets, gallery_refs=pair_galleries)

                def data_url_for(image_id: str) -> str:
                    upload = uploads_by_id.get(image_id)
                    if upload is not None:
                        return bytes_to_data_url(
                            upload.data,
                            filename=upload.filename,
                            mime_type=upload.mime_type,
                        )
                    if kinds[image_id] == "gallery":
                        return _file_to_data_url(
                            ctx.gallery_storage.image_path(image_id),
                            mime_type=str(stored_by_id[image_id].get("mime_type") or ""),
                        )
                    asset_meta = committed_by_id.get(image_id) or stored_by_id.get(image_id) or {}
                    return _file_to_data_url(
                        ctx.reference_asset_storage.image_path(image_id),
                        mime_type=str(asset_meta.get("mime_type") or ""),
                    )

                data_urls_by_id = {image_id: data_url_for(image_id) for image_id in pair_ids}
                asset_urls = [data_urls_by_id[image_id] for image_id in pair_ids if kinds[image_id] == "asset"]
                gallery_urls = [data_urls_by_id[image_id] for image_id in pair_ids if kinds[image_id] == "gallery"]
                ordered_urls = ordered_reference_data_urls(
                    pair_assets, asset_urls, pair_galleries, gallery_urls, image_order,
                )
                prepared_submission = prepare_generation_submission(
                    ctx,
                    operation="generate",
                    prompt=payload.prompt,
                    prompt_for_model=payload.prompt_for_model,
                    ui_language=payload.ui_language,
                    prompt_fidelity=_default(payload.prompt_fidelity, "strict"),
                    main_model=main_model,
                    model=_default(payload.model, "gpt-image-2"),
                    size=_default(payload.size, "auto"),
                    resolution=payload.resolution,
                    ratio=payload.ratio,
                    orientation=payload.orientation,
                    quality=_default(payload.quality, "low"),
                    background=payload.background,
                    output_format=_default(payload.output_format, "png"),
                    input_fidelity=None,
                    moderation=payload.moderation,
                    output_compression=payload.output_compression,
                    n=int(payload.n or 1),
                    web_search=False,
                    auth_source=auth_source,
                    effective_api_mode=effective_api_mode,
                    effective_codex_mode=effective_codex_mode,
                    effective_api_provider_id=effective_api_provider_id,
                    effective_api_provider_name=effective_api_provider_name,
                    effective_api_images_concurrency=effective_api_images_concurrency,
                    requested_backend=requested_backend,
                    canonical_model_id=payload.canonical_model_id if canonical else None,
                    provider_id=payload.provider_id if canonical else None,
                    binding_id=payload.binding_id if canonical else None,
                    parameters_json=payload.parameters_json if canonical else None,
                    explicit_form_fields=frozenset(),
                    image_data_urls=ordered_urls,
                    mask_data_url=None,
                    reference_file_inputs=[],
                )
                task = ctx.storage.create_task("generate")
                persist_generation_submission(
                    ctx,
                    prepared=prepared_submission,
                    operation="generate",
                    task_id=task.task_id,
                    created_at=created_at,
                    prompt=payload.prompt,
                    requested_backend=requested_backend,
                    auth_source=auth_source,
                    effective_api_provider_id=effective_api_provider_id,
                    effective_api_provider_name=effective_api_provider_name,
                    effective_api_images_concurrency=effective_api_images_concurrency,
                    input_files=[],
                    mask_file=None,
                    gallery_refs=pair_galleries,
                    reference_assets=list(pair_assets),
                    file_references=[],
                    reference_image_order=image_order,
                )

                def stamp_batch_metadata(metadata: dict[str, Any], *, index: int = index, total: int = total) -> None:
                    metadata["batch_id"] = batch_id
                    metadata["batch_index"] = index
                    metadata["batch_size"] = total

                metadata = ctx.storage.mutate_metadata(task.task_id, stamp_batch_metadata)
                submitted.append(
                    _with_file_urls(
                        metadata,
                        ctx.active_task_ids,
                        ctx.gallery_storage,
                        ctx.reference_asset_storage,
                        ctx.reference_file_storage,
                    )
                )
        return {
            "batch_id": batch_id,
            "total": total,
            "tasks": submitted,
        }

    @app.get("/api/batch/{batch_id}")
    def batch_status(batch_id: str) -> dict[str, Any]:
        tasks = _batch_tasks(ctx, batch_id)
        if not tasks:
            raise HTTPException(status_code=404, detail="Batch not found")
        return summarize_batch(tasks, batch_id=batch_id)

    @app.post("/api/batch/{batch_id}/retry-failed")
    def batch_retry_failed(batch_id: str) -> dict[str, Any]:
        tasks = _batch_tasks(ctx, batch_id)
        if not tasks:
            raise HTTPException(status_code=404, detail="Batch not found")
        h = ctx.route_helpers
        waiting = ctx.queue_storage.read_state()["waiting"]
        retried: list[str] = []
        skipped: list[dict[str, Any]] = []
        for summary in tasks:
            if str(summary.get("status") or "") not in {"failed", "partial_failed"}:
                continue
            task_id = str(summary.get("task_id") or "")
            if not task_id:
                continue
            try:
                if (
                    h["queue_has_running_task"](task_id)
                    or task_id in ctx.active_task_ids
                    or task_id in waiting
                ):
                    skipped.append({"task_id": task_id, "reason": "not_retryable"})
                    continue

                def _retry(metadata: dict[str, Any]) -> None:
                    now = utc_now()
                    retry_slots = _retryable_failed_output_indexes(metadata)
                    metadata["status"] = "queued"
                    metadata["queued_at"] = now
                    metadata["updated_at"] = now
                    metadata["attempts"] = 0
                    metadata["max_attempts"] = (
                        ctx.queue_manager.max_attempts if ctx.queue_manager is not None else 1
                    )
                    metadata["retrying_failed_slots"] = retry_slots
                    metadata["retry_failed_slots"] = retry_slots
                    metadata["retry_requested_at"] = now
                    metadata["error"] = ""
                    if metadata.get("last_error") == USER_CANCELLATION_ERROR:
                        metadata.pop("last_error", None)
                    metadata.pop("generation_error", None)
                    # reset_cancellation semantics: cancellation flags are stale
                    # once the user explicitly retries the combination.
                    for key in ("cancel_requested", "cancel_requested_at", "cancelled_at"):
                        metadata.pop(key, None)

                ctx.storage.mutate_metadata(task_id, _retry)
                if ctx.queue_manager is not None:
                    ctx.queue_manager.attempts.pop(task_id, None)
                    ctx.queue_manager.failed_channels.pop(task_id, None)
                ctx.queue_storage.enqueue(task_id)
                retried.append(task_id)
            except FileNotFoundError:
                skipped.append({"task_id": task_id, "reason": "missing"})
        if retried and ctx.queue_manager is not None:
            channels = h["queue_channels_for_source"]("api")
            ctx.queue_manager.channels = channels
            ctx.queue_manager.max_attempts = h["queue_max_attempts_for_channels"](channels)
        if retried:
            h["wake_queue_worker"]()
        return {
            "batch_id": batch_id,
            "retried_task_ids": retried,
            "skipped": skipped,
        }
