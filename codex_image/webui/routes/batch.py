"""Batch cartesian generation routes.

``POST /api/batch-generate`` expands style x template reference-asset
selections into one standard generation task per combination and enqueues
them through the regular queue. ``GET /api/batch/{batch_id}`` aggregates the
group status; ``POST /api/batch/{batch_id}/retry-failed`` re-queues the failed
combinations one task at a time (no batch atomicity — partial success stays).
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from codex_image.webui.batch_generation import (
    MAX_BATCH_TASKS,
    batch_reference_image_order,
    cartesian_pairs,
    new_batch_id,
    normalize_batch_asset_ids,
    summarize_batch,
)
from codex_image.webui.context import WebUIContext
from codex_image.webui.routes.generation import (
    codex_mode_for_binding,
    persist_generation_submission,
    prepare_generation_submission,
    request_auth_source,
    validate_task_image_resources,
)
from codex_image.webui.plan_executor import (
    file_to_data_url as _file_to_data_url,
)
from codex_image.webui.reference_image_order import ordered_reference_data_urls
from codex_image.webui.storage_utils import utc_now
from codex_image.webui.cancellation import USER_CANCELLATION_ERROR
from codex_image.webui.task_enrichment import (
    dedupe_preserve_order as _dedupe_preserve_order,
    with_file_urls as _with_file_urls,
)
from codex_image.webui.task_outputs import retryable_failed_output_indexes as _retryable_failed_output_indexes


class BatchGenerateRequest(BaseModel):
    reference_asset_ids: list[str] = Field(min_length=1)
    template_asset_ids: list[str] = Field(min_length=1)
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


def _default(value: Any, fallback: Any) -> Any:
    return fallback if value is None else value


def register_batch_routes(app: FastAPI, ctx: WebUIContext) -> None:
    @app.post("/api/batch-generate")
    def batch_generate(payload: BatchGenerateRequest) -> dict[str, Any]:
        h = ctx.route_helpers
        try:
            style_ids = normalize_batch_asset_ids(payload.reference_asset_ids, field="reference_asset_ids")
            template_ids = normalize_batch_asset_ids(payload.template_asset_ids, field="template_asset_ids")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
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

        all_ids = _dedupe_preserve_order(style_ids + template_ids)
        assets_by_id: dict[str, dict[str, Any]] = {}
        for asset_id in all_ids:
            try:
                item = ctx.gallery_storage.read_item(asset_id)
                image_path = ctx.gallery_storage.image_path(asset_id)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(status_code=404, detail=f"Gallery item not found: {asset_id}") from exc
            item = dict(item)
            item["size_bytes"] = image_path.stat().st_size
            assets_by_id[asset_id] = item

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

        for index, pair in enumerate(pairs):
            pair_ids = [pair[0], pair[1]]
            predicted_assets = [assets_by_id[asset_id] for asset_id in pair_ids]
            image_order = batch_reference_image_order(pair)
            validate_task_image_resources(reference_assets=[], gallery_refs=predicted_assets)
            gallery_data_urls = [
                _file_to_data_url(
                    ctx.gallery_storage.image_path(asset_id),
                    mime_type=str(assets_by_id[asset_id].get("mime_type") or ""),
                )
                for asset_id in pair_ids
            ]
            ordered_urls = ordered_reference_data_urls(
                [], [], predicted_assets, gallery_data_urls, image_order,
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
                gallery_refs=predicted_assets,
                reference_assets=[],
                file_references=[],
                reference_image_order=image_order,
            )

            def _stamp(metadata: dict[str, Any], *, index: int = index, total: int = total) -> None:
                metadata["batch_id"] = batch_id
                metadata["batch_index"] = index
                metadata["batch_size"] = total

            metadata = ctx.storage.mutate_metadata(task.task_id, _stamp)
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
