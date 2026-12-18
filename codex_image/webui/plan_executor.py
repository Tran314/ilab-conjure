"""Single plan-driven execution engine for queued generation tasks.

Merged from the former executor / executor_transport / executor_inputs /
executor_progress modules: transport retry/timeout machinery, input image and
reference resolution, completed-output progress restoration, and the per-slot
orchestration loop. Every task executes through an ExecutionPlan restored
from its generation snapshot; there is no second execution path.
"""

from __future__ import annotations

import asyncio
import base64
import errno
import hashlib
import http.client
import json
import logging
import mimetypes
import os
import re
import ssl
import time
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, AsyncContextManager, Callable
from urllib import error as urllib_error

import httpx
from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError

from codex_image.client import (
    DEFAULT_MAIN_MODEL,
    CodexImagesImageClient,
    ImageResult,
    OpenAIImagesImageClient,
    OpenAIResponsesImageClient,
    ResponsesInputFile,
    ResponsesRequestError,
)
from codex_image.generation.errors import (
    GenerationOutcomeUnknownError,
    GenerationProviderError,
    GenerationTimeoutError,
    sanitize_generation_error_text,
)
from codex_image.generation.partial_results import results_completed_before
from codex_image.openai_images_client import OpenAIImagesRequestError
from codex_image.httpx_transport import cancellable_http_request_scope
from codex_image.http_connection import transport_failure
from codex_image.prompt_guard import build_guarded_prompt, build_prompt_guard_instructions
from codex_image.providers.result_assets import asset_load_failure

from .api_transport_constants import (
    DEFAULT_PROMPT_FIDELITY,
    PROMPT_FIDELITY_MODES,
    normalize_api_images_concurrency as _normalize_api_images_concurrency,
    normalize_api_mode as _normalize_api_mode,
)
from .execution_plan_client import ExecutionPlanImageClient
from .network_egress import (
    DEFAULT_IMAGE_REQUEST_RETRY_COUNT,
    DEFAULT_IMAGE_REQUEST_TIMEOUT_SECONDS,
    MAX_IMAGE_REQUEST_RETRY_COUNT,
    MIN_IMAGE_REQUEST_RETRY_COUNT,
    environment_timeout_seconds as _environment_timeout_seconds,
)
from .prompt_ratio import append_ratio_prompt_instruction
from .reference_file_capabilities import effective_reference_file_main_model, is_explicit_file_input_rejection
from .reference_files import (
    ReferenceFileStorage,
    dedupe_reference_file_records,
    reference_file_task_record,
    validate_reference_file,
    validate_reference_file_total,
)
from .reference_image_order import ordered_reference_data_urls
from .provider_responses import EXECUTION_REQUEST_CONTEXT
from .storage import GalleryStorage, ReferenceAssetStorage, TaskStorage
from .storage_utils import utc_now
from .task_metadata_schema import TaskMetadata

from codex_image.webui.task_outputs import append_output_record_state as _append_output_record_state, finalize_generated_task as _finalize_generated_task, is_non_retryable_error as _is_non_retryable_error, output_file_from_url as _output_file_from_url, output_thumbnail_fields as _output_thumbnail_fields, output_url as _output_url, positive_int as _positive_int, write_progress_metadata as _write_progress_metadata
from codex_image.webui.task_enrichment import dedupe_preserve_order as _dedupe_preserve_order, gallery_ref_response as _gallery_ref_response, reference_asset_response as _reference_asset_response
from .task_outputs import save_generated_output as _save_generated_output

MAX_TRANSIENT_IMAGE_REQUEST_ATTEMPTS = DEFAULT_IMAGE_REQUEST_RETRY_COUNT + 1
TRANSIENT_IMAGE_RETRY_BASE_DELAY_SECONDS = 0.5
TRANSIENT_IMAGE_RETRY_MAX_DELAY_SECONDS = 2.0


def image_request_timeout_seconds() -> float:
    return _environment_timeout_seconds() or DEFAULT_IMAGE_REQUEST_TIMEOUT_SECONDS

_image_request_timeout_seconds_fn = image_request_timeout_seconds


def normalize_prompt_fidelity(value: Any) -> str:
    mode = str(value or DEFAULT_PROMPT_FIDELITY).strip().lower()
    if mode == "raw":
        return "original"
    return mode if mode in PROMPT_FIDELITY_MODES else DEFAULT_PROMPT_FIDELITY


def _direct_images_transport(auth_source: str, api_mode: str | None) -> bool:
    return auth_source in {"api", "codex"} and _normalize_api_mode(api_mode) == "images"


def prompt_for_transport(
    prompt: str,
    *,
    auth_source: str,
    api_mode: str | None,
    prompt_fidelity: str,
    instructions: str,
    locale: str | None = None,
) -> str:
    if _direct_images_transport(auth_source, api_mode) and normalize_prompt_fidelity(prompt_fidelity) == "strict":
        return build_guarded_prompt(prompt, instructions, locale=locale)
    return prompt


def instructions_for_transport(*, auth_source: str, api_mode: str | None, instructions: str) -> str | None:
    if not instructions:
        return None
    if _direct_images_transport(auth_source, api_mode):
        return None
    return instructions


@asynccontextmanager
async def noop_request_context():
    yield


def _format_elapsed_seconds(seconds: float) -> str:
    return f"{max(0.0, seconds):.2f}".rstrip("0").rstrip(".")


def _exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        chain.append(current)
        reason = current.reason if isinstance(current, urllib_error.URLError) else None
        for nested in (reason, current.__cause__, current.__context__):
            if isinstance(nested, BaseException):
                pending.append(nested)
    return chain


def _is_ambiguous_image_error(exc: BaseException) -> bool:
    chain = _exception_chain(exc)
    if transport_failure(exc) is not None or asset_load_failure(exc) is not None:
        # Connection retries belong to the individual HTTP request, including asset downloads.
        return False
    # A 404 or gateway timeout can arrive after the generation POST was accepted.
    if isinstance(exc, (OpenAIImagesRequestError, ResponsesRequestError)) and exc.status in {404, 524}:
        return True
    # A structured provider failure already carries the definitive upstream
    # response. Its diagnostic suffix ("upstream HTTP 503") is correlation
    # data, not evidence that the generation POST went unanswered.
    if isinstance(exc, GenerationProviderError) and exc.detail.upstream_status is not None:
        return False
    message = "\n".join(str(item).lower() for item in chain)
    if re.search(r"\bhttp(?:\s+(?:error|status))?\s*[:=]?\s*5\d\d\b", message):
        return True

    retryable_types = (
        ssl.SSLEOFError,
        ConnectionResetError,
        ConnectionAbortedError,
        BrokenPipeError,
        http.client.RemoteDisconnected,
    )
    retryable_errnos = {
        errno.ECONNABORTED,
        errno.ECONNRESET,
        errno.EPIPE,
    }
    for item in chain:
        if isinstance(item, retryable_types):
            return True
        if isinstance(item, OSError) and item.errno in retryable_errnos:
            return True

    return any(
        marker in message
        for marker in (
            "unexpected_eof_while_reading",
            "eof occurred in violation of protocol",
            "connection reset by peer",
            "connection aborted",
            "remote end closed connection without response",
            "remote disconnected",
            "broken pipe",
        )
    )


def _is_retryable_transient_image_error(exc: BaseException) -> bool:
    # Only a transport's explicit pre-send connection error is safe to replay.
    # HttpxTransport normally handles these itself and diagnoses exhaustion.
    return transport_failure(exc) is None and isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))


def _transient_image_retry_delay_seconds(failed_attempt: int) -> float:
    exponent = max(0, int(failed_attempt) - 1)
    return min(
        TRANSIENT_IMAGE_RETRY_MAX_DELAY_SECONDS,
        TRANSIENT_IMAGE_RETRY_BASE_DELAY_SECONDS * (2**exponent),
    )


def _image_request_attempts(value: Any, default: int = 1) -> int:
    try:
        attempts = int(getattr(value, "_image_request_attempts", default))
    except (TypeError, ValueError):
        attempts = default
    return max(1, attempts)


async def _call_image_client_once(
    method: Callable[..., ImageResult],
    *,
    timeout_seconds: float | None,
    kwargs: dict[str, Any],
) -> ImageResult:
    loop = asyncio.get_running_loop()
    with cancellable_http_request_scope(loop) as cancellation_scope:
        call = asyncio.create_task(asyncio.to_thread(method, **kwargs))
        started_at = time.monotonic()
        try:
            done, _ = await asyncio.wait({call}, timeout=timeout_seconds)
            if done:
                return call.result()
            raise TimeoutError
        except TimeoutError as exc:
            if call.done() and not call.cancelled():
                raise
            elapsed = _format_elapsed_seconds(time.monotonic() - started_at)
            timeout_error = GenerationTimeoutError(
                f"Image request timed out after {elapsed}s (timeout limit {timeout_seconds:g}s)"
            )
            cancellation_scope.cancel()
            try:
                await asyncio.shield(call)
            except asyncio.CancelledError:
                current_task = asyncio.current_task()
                if current_task is not None and current_task.cancelling():
                    raise
            except BaseException as stopped:
                timeout_error.partial_result = results_completed_before(stopped, started_at + timeout_seconds)
            await cancellation_scope.wait_closed()
            raise timeout_error from exc
        except asyncio.CancelledError:
            cancellation_scope.cancel()
            # Keep the provider slot until both the caller and its I/O have stopped.
            # A custom synchronous transport may need to finish naturally.
            try:
                await asyncio.shield(call)
            except BaseException:
                pass
            await cancellation_scope.wait_closed()
            raise


async def call_image_client(
    request_context: Callable[[dict[str, Any]], AsyncContextManager[None]] | None,
    params: dict[str, Any],
    method: Callable[..., ImageResult],
    timeout_seconds: float | None = None,
    retry_count: int = DEFAULT_IMAGE_REQUEST_RETRY_COUNT,
    **kwargs: Any,
) -> ImageResult:
    try:
        parsed_retry_count = int(retry_count)
    except (TypeError, ValueError):
        parsed_retry_count = DEFAULT_IMAGE_REQUEST_RETRY_COUNT
    normalized_retry_count = min(
        MAX_IMAGE_REQUEST_RETRY_COUNT,
        max(MIN_IMAGE_REQUEST_RETRY_COUNT, parsed_retry_count),
    )
    total_attempts = normalized_retry_count + 1
    for attempt in range(1, total_attempts + 1):
        context = request_context(params) if request_context is not None else noop_request_context()
        try:
            async with context:
                result = await _call_image_client_once(
                    method,
                    timeout_seconds=timeout_seconds,
                    kwargs=kwargs,
                )
        except Exception as exc:
            setattr(exc, "_image_request_attempts", attempt)
            if isinstance(exc, TimeoutError) and not isinstance(exc, GenerationTimeoutError):
                raise GenerationTimeoutError(str(exc)) from exc
            if _is_ambiguous_image_error(exc):
                raise GenerationOutcomeUnknownError(str(exc)) from exc
            if (
                attempt >= total_attempts
                or not _is_retryable_transient_image_error(exc)
            ):
                raise
            await asyncio.sleep(_transient_image_retry_delay_seconds(attempt))
            continue
        setattr(result, "_image_request_attempts", attempt)
        return result
    raise RuntimeError("Image request retry loop completed without a result")


def direct_images_concurrent_enabled(client: Any, auth_source: str, api_mode: str | None) -> bool:
    declared = getattr(client, "direct_images_concurrent", None)
    if isinstance(declared, bool):
        return declared
    # Read the module globals late: tests patch the client classes on this module.
    module_globals = globals()
    image_client_classes = (
        module_globals.get("OpenAIImagesImageClient", OpenAIImagesImageClient),
        module_globals.get("CodexImagesImageClient", CodexImagesImageClient),
    )
    api_responses_client_classes = (
        module_globals.get("OpenAIResponsesImageClient", OpenAIResponsesImageClient),
    )
    mode = _normalize_api_mode(api_mode)
    if auth_source == "api" and mode == "responses":
        return isinstance(client, api_responses_client_classes)
    return auth_source in {"api", "codex"} and mode == "images" and isinstance(client, image_client_classes)


def debug_sse_path(storage: TaskStorage, task_id: str) -> Path | None:
    enabled = os.getenv("CODEX_IMAGE_DEBUG_SSE", "").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return None
    return storage.debug_sse_path(task_id)


def is_usage_limit_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return (
        "usage_limit_reached" in message
        or "usage limit" in message
        or "insufficient_user_quota" in message
        or "余额不足" in message
        or "预扣费额度失败" in message
    )


def parse_optional_int(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def normalize_compression(output_format: str, value: str | None) -> int | None:
    if output_format.lower() == "png":
        return None
    return parse_optional_int(value)


_SUPPORTED_REQUEST_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
_PIL_FORMAT_MIME_TYPES = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


_data_url_cache: dict[str, tuple[int, int, str]] = {}
_data_url_cache_bytes = 0
# Bound by bytes, not entry count: one 1024px noise reference encodes to ~2MB
# of base64, so a count-only cap leaves the worst case at ~130MB. Evict oldest
# insertions one at a time instead of clearing everything on overflow.
_DATA_URL_CACHE_BYTE_BUDGET = 64 * 1024 * 1024
_DATA_URL_CACHE_ENTRY_LIMIT = 256


def file_to_data_url(path: Path, *, mime_type: str | None = None) -> str:
    """Encode a local image as a data URL, memoized by (path, size, mtime).

    Reference assets and gallery images are content-addressed or immutable
    while referenced, so repeat encodes of the same bytes across batch tasks
    are pure waste: each base64 pass costs megabytes of copy per output slot.
    """
    try:
        stat = path.stat()
    except OSError:
        stat = None
    global _data_url_cache_bytes
    cache_key = str(path)
    if stat is not None:
        cached = _data_url_cache.get(cache_key)
        if cached is not None and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
            return cached[2]
        if cached is not None:
            _data_url_cache_bytes -= len(cached[2])
            _data_url_cache.pop(cache_key, None)
    data = path.read_bytes()
    encoded = bytes_to_data_url(
        data,
        filename=path.name,
        mime_type=mime_type,
    )
    if stat is not None:
        encoded_bytes = len(encoded)
        if encoded_bytes <= _DATA_URL_CACHE_BYTE_BUDGET:
            _data_url_cache[cache_key] = (stat.st_size, stat.st_mtime_ns, encoded)
            _data_url_cache_bytes += encoded_bytes
            while (
                len(_data_url_cache) > 1
                and (
                    _data_url_cache_bytes > _DATA_URL_CACHE_BYTE_BUDGET
                    or len(_data_url_cache) > _DATA_URL_CACHE_ENTRY_LIMIT
                )
            ):
                oldest_key, oldest = next(iter(_data_url_cache.items()))
                _data_url_cache.pop(oldest_key)
                _data_url_cache_bytes -= len(oldest[2])
        _data_url_cache[cache_key] = (stat.st_size, stat.st_mtime_ns, encoded)
    return encoded


def bytes_to_data_url(
    data: bytes,
    *,
    filename: str,
    mime_type: str | None = None,
) -> str:
    resolved_mime_type = image_mime_type(mime_type, filename, data) or "application/octet-stream"
    request_data, request_mime_type = _request_image_payload(data, resolved_mime_type)
    return f"data:{request_mime_type};base64,{base64.b64encode(request_data).decode('ascii')}"


def image_mime_type(declared_mime_type: str | None, filename: str, data: bytes) -> str | None:
    candidates = [
        str(declared_mime_type or "").strip(),
        str(mimetypes.guess_type(filename)[0] or "").strip(),
        sniff_image_mime_type(data),
    ]
    for candidate in candidates:
        normalized = _normalize_mime_type(candidate)
        if normalized.startswith("image/"):
            return normalized
    return None


def _normalize_mime_type(value: str | None) -> str:
    return str(value or "").split(";", 1)[0].strip().lower()


def _request_image_payload(data: bytes, mime_type: str) -> tuple[bytes, str]:
    normalized_mime_type = _normalize_mime_type(mime_type)
    detected_mime_type, is_animated, image_was_decoded = _detect_pillow_request_mime_type(data)
    if detected_mime_type in _SUPPORTED_REQUEST_IMAGE_MIME_TYPES and not (detected_mime_type == "image/gif" and is_animated):
        return data, detected_mime_type
    if normalized_mime_type in _SUPPORTED_REQUEST_IMAGE_MIME_TYPES and not image_was_decoded:
        return data, normalized_mime_type
    if normalized_mime_type not in _SUPPORTED_REQUEST_IMAGE_MIME_TYPES or detected_mime_type is None or is_animated:
        return _convert_image_to_png(data), "image/png"
    return data, normalized_mime_type


def _detect_pillow_request_mime_type(data: bytes) -> tuple[str | None, bool, bool]:
    try:
        with Image.open(BytesIO(data)) as image:
            image_format = str(image.format or "").upper()
            return _PIL_FORMAT_MIME_TYPES.get(image_format), bool(getattr(image, "is_animated", False)), True
    except (OSError, UnidentifiedImageError):
        return None, False, False


def _convert_image_to_png(data: bytes) -> bytes:
    try:
        with Image.open(BytesIO(data)) as image:
            image.seek(0)
            converted = ImageOps.exif_transpose(image)
            if converted.mode in {"P", "LA"} or "transparency" in converted.info:
                converted = converted.convert("RGBA")
            elif converted.mode not in {"1", "L", "RGB", "RGBA"}:
                converted = converted.convert("RGB")
            buffer = BytesIO()
            converted.save(buffer, format="PNG")
            return buffer.getvalue()
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Unsupported image type: could not decode image") from exc


def sniff_image_mime_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def resolve_reference_assets(
    storage: ReferenceAssetStorage,
    asset_ids: list[str],
    *,
    touch: bool = True,
    include_data_urls: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    refs: list[dict[str, Any]] = []
    data_urls: list[str] = []
    for asset_id in _dedupe_preserve_order(asset_ids):
        try:
            item = storage.touch(asset_id) if touch else storage.read_item(asset_id)
            path = storage.image_path(asset_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid reference asset id: {asset_id}") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Reference asset not found: {asset_id}") from exc
        refs.append(_reference_asset_response(item))
        if include_data_urls:
            data_urls.append(file_to_data_url(path, mime_type=str(item.get("mime_type") or "")))
    return refs, data_urls


def resolve_gallery_refs(
    gallery_storage: GalleryStorage,
    item_ids: list[str],
    *,
    include_data_urls: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    refs: list[dict[str, Any]] = []
    data_urls: list[str] = []
    for item_id in _dedupe_preserve_order(item_ids):
        try:
            item = gallery_storage.read_item(item_id)
            path = gallery_storage.image_path(item_id)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=f"Gallery item not found: {item_id}") from exc
        item = dict(item)
        item["size_bytes"] = path.stat().st_size
        with path.open("rb") as handle:
            item["sha256"] = hashlib.file_digest(handle, "sha256").hexdigest()
        refs.append(_gallery_ref_response(item))
        if include_data_urls:
            data_urls.append(file_to_data_url(path, mime_type=str(item.get("mime_type") or "")))
    return refs, data_urls


def reference_file_to_responses_input(
    path: Path,
    record: dict[str, Any],
    *,
    data: bytes | None = None,
) -> ResponsesInputFile:
    payload = path.read_bytes() if data is None else data
    mime_type = str(record.get("mime_type") or "application/octet-stream")
    return ResponsesInputFile(
        filename=str(record.get("filename") or "reference-file"),
        mime_type=mime_type,
        file_data=f"data:{mime_type};base64,{base64.b64encode(payload).decode('ascii')}",
        detail="auto" if record.get("family") == "pdf" else None,
    )


def resolve_reference_files(
    storage: ReferenceFileStorage,
    records: Any,
) -> tuple[list[dict[str, Any]], list[ResponsesInputFile]]:
    if records in (None, []):
        return [], []
    if not isinstance(records, list):
        raise HTTPException(
            status_code=404,
            detail={"code": "reference_file_missing", "message": "A referenced file is no longer available."},
        )

    try:
        normalized_records = dedupe_reference_file_records(
            reference_file_task_record(record) for record in records
        )
        validate_reference_file_total(normalized_records)
        response_inputs: list[ResponsesInputFile] = []
        for record in normalized_records:
            asset_id = str(record["id"])
            stored_metadata = storage.read_item(asset_id)
            stored_record = reference_file_task_record(
                {
                    **stored_metadata,
                    "filename": stored_metadata.get("last_filename"),
                    "mime_type": stored_metadata.get("last_mime_type"),
                    "family": stored_metadata.get("last_family"),
                }
            )
            if stored_record["size_bytes"] != record["size_bytes"]:
                raise ValueError("reference_file_invalid")
            path = storage.verified_file_path(asset_id, expected_size=int(record["size_bytes"]))
            data = path.read_bytes()
            validated = validate_reference_file(
                str(record["filename"]),
                data,
                str(record["mime_type"]),
            )
            if (
                validated.asset_id != asset_id
                or validated.size_bytes != record["size_bytes"]
                or validated.mime_type != record["mime_type"]
                or validated.family != record["family"]
            ):
                raise ValueError("reference_file_invalid")
            response_inputs.append(reference_file_to_responses_input(path, record, data=data))
    except (FileNotFoundError, OSError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "reference_file_missing", "message": "A referenced file is no longer available."},
        ) from exc
    return normalized_records, response_inputs


def is_reference_file_missing_error(exc: BaseException) -> bool:
    return (
        isinstance(exc, HTTPException)
        and exc.status_code == 404
        and isinstance(exc.detail, dict)
        and exc.detail.get("code") == "reference_file_missing"
    )


def task_cancel_requested(storage: TaskStorage, task_id: str) -> bool:
    try:
        metadata = storage.read_metadata(task_id)
    except FileNotFoundError:
        return True
    return bool(metadata.get("cancel_requested"))


def raise_if_task_cancelled(storage: TaskStorage, task_id: str) -> None:
    if task_cancel_requested(storage, task_id):
        raise asyncio.CancelledError()


def _deferred_thumbnail_fields(
    storage: TaskStorage, task_id: str, output_index: int, output_path: Path
) -> dict[str, Any]:
    """Thumbnail fields without generating pixels on the caller's critical path.

    No pixel probing here: the transparency check needs a full decode for
    alpha-bearing outputs (~10ms per megapixel) and this function runs on the
    event loop inside the slot critical path. The background flush performs
    the probe in a worker thread and merges ``has_transparency`` into the same
    record before the terminal write; this fast path only adopts derivative
    files that already exist on disk.
    """
    if output_path.suffix.lower() in {".svg", ".gif"}:
        return {
            "thumbnail_file": storage.output_file(output_path),
            "thumbnail_url": _output_url(storage, output_path),
            "sidebar_thumbnail_file": storage.output_file(output_path),
            "sidebar_thumbnail_url": _output_url(storage, output_path),
        }
    fields: dict[str, Any] = {}
    thumbnail_path = storage.output_thumbnail_path(task_id, output_index)
    webp_thumbnail_path = thumbnail_path.with_suffix(".webp")
    if not thumbnail_path.exists() and webp_thumbnail_path.exists():
        thumbnail_path = webp_thumbnail_path
    if thumbnail_path.exists():
        fields["thumbnail_file"] = storage.output_file(thumbnail_path)
        fields["thumbnail_url"] = _output_url(storage, thumbnail_path)
    sidebar_thumbnail_path = storage.output_sidebar_thumbnail_path(task_id, output_index)
    if sidebar_thumbnail_path.exists():
        fields["sidebar_thumbnail_file"] = storage.output_file(sidebar_thumbnail_path)
        fields["sidebar_thumbnail_url"] = _output_url(storage, sidebar_thumbnail_path)
    return fields


async def _generate_output_thumbnails(
    storage: TaskStorage,
    task_id: str,
    output_index: int,
    output_path: Path,
    output_record: dict[str, Any],
) -> None:
    """Fill the deferred thumbnail fields of one record off the critical path.

    The serving routes can produce the same derivatives lazily, so a failure
    here degrades to on-demand generation rather than missing thumbnails.
    """
    fields = await asyncio.to_thread(_output_thumbnail_fields, storage, task_id, output_index, output_path)
    output_record.update(fields)


def restore_completed_output_progress(
    storage: TaskStorage,
    metadata: TaskMetadata,
    params: dict[str, Any],
    total_count: int,
) -> tuple[list[ImageResult], list[Path], list[dict[str, Any]]]:
    raw_records = [
        dict(record)
        for record in metadata.get("outputs", [])
        if isinstance(record, dict)
    ]
    if not raw_records:
        output_files = metadata.get("output_files") if isinstance(metadata.get("output_files"), list) else []
        output_urls = metadata.get("output_urls") if isinstance(metadata.get("output_urls"), list) else []
        raw_records = [
            {
                "index": index,
                "status": "completed",
                "file": str(filename),
                "url": str(output_urls[index - 1]) if index <= len(output_urls) else "",
            }
            for index, filename in enumerate(output_files, start=1)
        ]

    restored: dict[int, tuple[ImageResult, Path, dict[str, Any]]] = {}
    for fallback_index, record in enumerate(raw_records, start=1):
        if record.get("status") not in {None, "", "completed"}:
            continue
        index = _positive_int(record.get("index")) or fallback_index
        if index < 1 or index > total_count or index in restored:
            continue
        filename = str(record.get("file") or "").strip()
        if not filename and record.get("url"):
            filename = _output_file_from_url(str(record["url"]))
        if not filename:
            continue
        path = storage.output_path(filename)
        if not path.exists():
            continue
        try:
            image_bytes = path.read_bytes()
        except OSError:
            continue

        output_format = str(record.get("format") or path.suffix.lstrip(".") or params.get("output_format") or "png")
        size = str(record.get("size") or params.get("size") or "")
        quality = str(record.get("quality") or params.get("quality") or "")
        background = str(record.get("background") or params.get("background") or "")
        usage = record.get("usage") if isinstance(record.get("usage"), dict) else {}
        tool_usage = record.get("tool_usage") if isinstance(record.get("tool_usage"), dict) else {}
        restored_record = dict(record)
        restored_record.update(
            {
                "index": index,
                "status": "completed",
                "file": storage.output_file(path),
                "url": _output_url(storage, path),
                "size": size,
                "format": output_format,
                "quality": quality,
                "background": background,
                "usage": usage,
            }
        )
        if tool_usage:
            restored_record["tool_usage"] = tool_usage
        restored[index] = (
            ImageResult(
                image_bytes=image_bytes,
                revised_prompt=str(record.get("revised_prompt") or ""),
                output_format=output_format,
                size=size,
                background=background,
                quality=quality,
                usage=usage,
                tool_usage=tool_usage,
            ),
            path,
            restored_record,
        )

    ordered = [restored[index] for index in sorted(restored)]
    return (
        [result for result, _, _ in ordered],
        [path for _, path, _ in ordered],
        [record for _, _, record in ordered],
    )


def _elapsed_seconds(started_at: float) -> float:
    return round(max(0.0, time.monotonic() - started_at), 3)


def _output_error_message(
    exc: Exception, *, elapsed_seconds: float, timeout_seconds: float | None,
    error_sanitizer: Callable[[BaseException], str] = sanitize_generation_error_text,
) -> str:
    message = error_sanitizer(exc)
    if timeout_seconds is None:
        return message
    legacy_timeout = f"Image request timed out after {timeout_seconds:g}s"
    if message.strip() == legacy_timeout:
        elapsed = _format_elapsed_seconds(elapsed_seconds)
        return f"Image request failed after {elapsed}s (timeout limit {timeout_seconds:g}s): {message}"
    return message


async def execute_stored_task(
    *,
    storage: TaskStorage,
    gallery_storage: GalleryStorage,
    reference_asset_storage: ReferenceAssetStorage,
    reference_file_storage: ReferenceFileStorage,
    task_id: str,
    client: Any,
    batch_delay_seconds: float,
    request_context: Callable[[dict[str, Any]], AsyncContextManager[None]] | None = None,
    image_request_timeout_seconds: float | None = None,
    image_request_retry_count: int = DEFAULT_IMAGE_REQUEST_RETRY_COUNT,
    error_sanitizer: Callable[[BaseException], str] = sanitize_generation_error_text,
) -> dict[str, Any]:
    metadata = storage.read_metadata(task_id)
    request = json.loads(storage.request_path(task_id).read_text(encoding="utf-8"))
    params = dict(metadata.get("params") or {})
    params["main_model"] = effective_reference_file_main_model(params.get("main_model"))
    mode = str(metadata["mode"])
    prompt = str(metadata["prompt"])
    prompt_fidelity = normalize_prompt_fidelity(params.get("prompt_fidelity") or "off")
    prompt_locale = str(metadata.get("prompt_locale") or "zh-CN")
    raw_constraints = metadata.get("prompt_constraints")
    prompt_constraints = [str(item) for item in raw_constraints] if isinstance(raw_constraints, list) else []
    assigned_auth_source = str(metadata.get("assigned_auth_source") or "")
    resolved_backend = str(metadata.get("backend") or metadata.get("requested_backend") or "")
    if resolved_backend in {"codex_responses", "openai_responses"}:
        effective_api_mode = "responses"
    elif resolved_backend in {"codex_images", "openai_images"}:
        effective_api_mode = "images"
    elif assigned_auth_source == "codex":
        effective_api_mode = _normalize_api_mode(params.get("codex_mode"))
    else:
        effective_api_mode = _normalize_api_mode(params.get("api_mode"))
    web_search_enabled = bool(params.get("web_search")) and effective_api_mode == "responses"
    if "execution_prompt" in metadata:
        model_prompt = str(
            metadata.get("execution_model_prompt")
            or metadata.get("prompt_for_model")
            or prompt
        )
        transport_prompt = str(metadata.get("execution_prompt") or "")
        transport_instructions = (
            str(metadata.get("execution_instructions") or "") or None
        )
    else:
        if prompt_fidelity == "original":
            model_prompt = prompt
            guard_instructions = ""
        else:
            model_prompt = append_ratio_prompt_instruction(
                str(metadata.get("prompt_for_model") or prompt),
                params.get("ratio"),
                locale=prompt_locale,
            )
            guard_instructions = (
                build_prompt_guard_instructions(
                    prompt_constraints,
                    locale=prompt_locale,
                )
                if prompt_fidelity == "strict"
                else ""
            )
        transport_prompt = prompt_for_transport(
            model_prompt,
            auth_source=assigned_auth_source,
            api_mode=effective_api_mode,
            prompt_fidelity=prompt_fidelity,
            instructions=guard_instructions,
            locale=prompt_locale,
        )
        transport_instructions = instructions_for_transport(
            auth_source=assigned_auth_source,
            api_mode=effective_api_mode,
            instructions=guard_instructions,
        )
    input_paths = [storage.input_path(str(name)) for name in metadata.get("input_files", [])]

    mask_name = metadata.get("mask_file")
    mask_data_url = None
    if isinstance(mask_name, str) and mask_name:
        mask_path = storage.input_path(mask_name)
        mask_data_url = file_to_data_url(mask_path) if mask_path.exists() else None

    raw_reference_assets = metadata.get("reference_assets")
    reference_asset_items = raw_reference_assets if isinstance(raw_reference_assets, list) else []
    reference_asset_ids = [
        str(item.get("id"))
        for item in reference_asset_items
        if isinstance(item, dict) and item.get("id")
    ]
    reference_assets, reference_asset_data_urls = resolve_reference_assets(reference_asset_storage, reference_asset_ids, touch=False)
    raw_reference_files = metadata.get("reference_files")
    reference_files = raw_reference_files if isinstance(raw_reference_files, list) else []
    gallery_refs, gallery_data_urls = resolve_gallery_refs(
        gallery_storage,
        [str(ref.get("id")) for ref in metadata.get("gallery_refs", []) if isinstance(ref, dict)],
    )
    data_urls = [file_to_data_url(path) for path in input_paths if path.exists()] + ordered_reference_data_urls(
        reference_assets, reference_asset_data_urls, gallery_refs, gallery_data_urls,
        metadata.get("reference_image_order"),
    )
    count = int(params.get("n") or 1)
    debug_sse_file = debug_sse_path(storage, task_id)
    effective_image_request_timeout_seconds = (
        _image_request_timeout_seconds_fn()
        if image_request_timeout_seconds is None
        else image_request_timeout_seconds
    )
    results, output_paths, output_records = restore_completed_output_progress(storage, metadata, params, count)
    output_failures: list[Exception] = []
    completed_output_numbers = {
        int(record["index"])
        for record in output_records
        if isinstance(record.get("index"), int) and record.get("status") == "completed"
    }
    retrying_failed_slots = [
        index
        for index in (_positive_int(value) for value in metadata.get("retrying_failed_slots", []))
        if index is not None and 1 <= index <= count
    ]
    raise_if_task_cancelled(storage, task_id)
    _write_progress_metadata(
        storage,
        task_id,
        created_at=str(metadata["created_at"]),
        mode=mode,
        prompt=prompt,
        prompt_for_model=model_prompt,
        total_count=count,
        results=results,
        output_paths=output_paths,
        input_files=input_paths,
        gallery_refs=gallery_refs,
        reference_assets=reference_assets,
        reference_files=reference_files,
        request_payload=request,
        params=params,
        output_records=output_records,
    )

    def image_prompt_kwargs() -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if transport_instructions:
            kwargs["instructions"] = transport_instructions
        if web_search_enabled:
            kwargs["web_search"] = True
        return kwargs

    candidate_output_numbers = retrying_failed_slots or list(range(1, count + 1))
    remaining_output_numbers = [index for index in candidate_output_numbers if index not in completed_output_numbers]
    if isinstance(client, ExecutionPlanImageClient):
        client.prepare_output_slots(remaining_output_numbers)

    async def run_queued_image_call(*args: Any, **kwargs: Any) -> ImageResult:
        if isinstance(client, ExecutionPlanImageClient):
            return await client.call_output(lambda: call_image_client(*args, **kwargs))
        return await call_image_client(*args, **kwargs)

    # Thumbnails generate in per-output background tasks started at slot
    # completion, so their decode/encode overlaps the remaining upstream
    # responses instead of the slot critical path. The terminal write must
    # carry their fields: consumers read completed records directly.
    thumbnail_flush_tasks: list[asyncio.Task[None]] = []

    if direct_images_concurrent_enabled(client, assigned_auth_source, effective_api_mode) and remaining_output_numbers:
        concurrency_limit = _normalize_api_images_concurrency(params.get("api_images_concurrency"))
        semaphore = asyncio.Semaphore(concurrency_limit)

        def write_progress_metadata() -> None:
            _write_progress_metadata(
                storage,
                task_id,
                created_at=str(metadata["created_at"]),
                mode=mode,
                prompt=prompt,
                prompt_for_model=model_prompt,
                total_count=count,
                results=results,
                output_paths=output_paths,
                input_files=input_paths,
                gallery_refs=gallery_refs,
                reference_assets=reference_assets,
                reference_files=reference_files,
                request_payload=request,
                params=params,
                output_records=output_records,
            )
        slot_slots_pending = len(remaining_output_numbers)

        def slot_finished() -> bool:
            """Count down live slot coroutines; True only for the last one."""
            nonlocal slot_slots_pending
            slot_slots_pending -= 1
            return slot_slots_pending <= 0

        def coalesced_completion_write() -> None:
            """Simultaneous completions share one write; staggered ones do not.

            Slots that finish while others are still running must publish
            their completion promptly (progressive visibility); slots that
            finish together with the last one are persisted by the terminal
            write moments later, making a duplicate progress write pure cost.
            """
            if not slot_finished():
                write_progress_metadata()
        usage_limit_failure: dict[str, Exception] = {}


        async def run_single_output(output_number: int) -> dict[str, Any]:
            slot_started_at = utc_now()
            slot_started_monotonic = time.monotonic()

            def failed_output(exc: Exception) -> dict[str, Any]:
                raise_if_task_cancelled(storage, task_id)
                output_failures.append(exc)
                elapsed_seconds = _elapsed_seconds(slot_started_monotonic)
                failed_at = utc_now()
                failed_record = {
                    "index": output_number,
                    "status": "failed",
                    "error": _output_error_message(
                        exc,
                        elapsed_seconds=elapsed_seconds,
                        timeout_seconds=effective_image_request_timeout_seconds,
                        error_sanitizer=error_sanitizer,
                    ),
                    "attempts": _image_request_attempts(exc),
                    "started_at": slot_started_at,
                    "updated_at": failed_at,
                    "failed_at": failed_at,
                    "elapsed_seconds": elapsed_seconds,
                }
                _append_output_record_state(output_records, failed_record)
                # Failures publish unconditionally: when every output fails the
                # task raises instead of finalizing, so there is no terminal
                # write to carry the record.
                write_progress_metadata()
                slot_finished()
                if is_usage_limit_error(exc):
                    # Provider-level circuit breaker: once the quota answer is
                    # known, every further upstream call is guaranteed to burn
                    # quota for nothing. Slots that have not sent their request
                    # yet must fail locally instead, matching the sequential
                    # path which aborts its remaining slots on the first such
                    # error. Requests already in flight keep their results.
                    usage_limit_failure.setdefault("exc", exc)
                if _is_non_retryable_error(exc) or is_usage_limit_error(exc):
                    return {"index": output_number, "fatal_error": exc, "failed_record": failed_record}
                return {"index": output_number, "failed_record": failed_record}

            try:
                async with semaphore:
                    raise_if_task_cancelled(storage, task_id)
                    tripped = usage_limit_failure.get("exc")
                    if tripped is not None:
                        return failed_output(tripped)
                    request_slot = request_context(params) if request_context is not None else noop_request_context()
                    async with request_slot:
                        slot_started_at = utc_now()
                        slot_started_monotonic = time.monotonic()
                        # Correlate this slot's upstream observations in the
                        # provider-response sidecar. The contextvar reaches the
                        # sync transport through asyncio.to_thread unchanged.
                        EXECUTION_REQUEST_CONTEXT.set({
                            "attempt": int(metadata.get("execution_count") or metadata.get("attempts") or 1),
                            "output_slot": output_number,
                            "channel_id": str(metadata.get("assigned_account_id") or metadata.get("assigned_auth_source") or ""),
                        })
                        try:
                            _append_output_record_state(
                                output_records,
                                {"index": output_number, "status": "running", "started_at": slot_started_at},
                            )
                            write_progress_metadata()
                            prompt_kwargs = image_prompt_kwargs()
                            response_input_files = []
                            try:
                                response_file_kwargs: dict[str, Any] = {}
                                if effective_api_mode == "responses":
                                    _, response_input_files = resolve_reference_files(
                                        reference_file_storage,
                                        raw_reference_files,
                                    )
                                    response_file_kwargs["reference_files"] = response_input_files
                                if mode == "edit":
                                    result = await run_queued_image_call(
                                        None,
                                        params,
                                        client.edit_image,
                                        timeout_seconds=effective_image_request_timeout_seconds,
                                        retry_count=image_request_retry_count,
                                        prompt=transport_prompt,
                                        images=data_urls,
                                        mask_image=mask_data_url,
                                        **prompt_kwargs,
                                        **response_file_kwargs,
                                        main_model=params.get("main_model", DEFAULT_MAIN_MODEL),
                                        model=params.get("model", "gpt-image-2"),
                                        size=params.get("size"),
                                        quality=params.get("quality"),
                                        background=params.get("background"),
                                        output_format=params.get("output_format", "png"),
                                        input_fidelity=params.get("input_fidelity"),
                                        moderation=params.get("moderation"),
                                        output_compression=params.get("output_compression"),
                                        debug_sse_path=debug_sse_file,
                                    )
                                else:
                                    result = await run_queued_image_call(
                                        None,
                                        params,
                                        client.generate_image,
                                        timeout_seconds=effective_image_request_timeout_seconds,
                                        retry_count=image_request_retry_count,
                                        prompt=transport_prompt,
                                        **prompt_kwargs,
                                        **response_file_kwargs,
                                        main_model=params.get("main_model", DEFAULT_MAIN_MODEL),
                                        model=params.get("model", "gpt-image-2"),
                                        reference_images=data_urls,
                                        size=params.get("size"),
                                        quality=params.get("quality"),
                                        background=params.get("background"),
                                        output_format=params.get("output_format", "png"),
                                        moderation=params.get("moderation"),
                                        output_compression=params.get("output_compression"),
                                        debug_sse_path=debug_sse_file,
                                    )
                            finally:
                                response_input_files.clear()
                            raise_if_task_cancelled(storage, task_id)
                            if not isinstance(result, ImageResult):
                                return {"index": output_number}
                            # Image bytes hit disk off the event loop so other
                            # slots and queue workers keep their provider slots busy.
                            output_path = await asyncio.to_thread(
                                _save_generated_output,
                                storage,
                                task_id,
                                result,
                                result.output_format or str(params.get("output_format") or "png"),
                                index=output_number,
                            )
                            results.append(result)
                            output_paths.append(output_path)
                            output_record = {
                                "index": output_number,
                                "status": "completed",
                                "file": storage.output_file(output_path),
                                "url": _output_url(storage, output_path),
                                "size": result.size,
                                "format": result.output_format,
                                "quality": result.quality,
                                "background": result.background,
                                "revised_prompt": result.revised_prompt,
                                "usage": result.usage,
                                "saved_at": utc_now(),
                            }
                            request_attempts = _image_request_attempts(result)
                            if request_attempts > 1:
                                output_record["attempts"] = request_attempts
                            if result.tool_usage:
                                output_record["tool_usage"] = result.tool_usage
                            completed_at = utc_now()
                            output_record.update(
                                {
                                    "started_at": slot_started_at,
                                    "updated_at": completed_at,
                                    "completed_at": completed_at,
                                    "elapsed_seconds": _elapsed_seconds(slot_started_monotonic),
                                }
                            )
                            # Thumbnails are deterministic derivatives of the
                            # output bytes; their decode/encode runs in a
                            # background task instead of this slot's critical
                            # path. The terminal write still carries the fields
                            # because the flush is awaited before finalizing.
                            output_record.update(
                                _deferred_thumbnail_fields(storage, task_id, output_number, output_path)
                            )
                            thumbnail_flush_tasks.append(
                                asyncio.create_task(
                                    _generate_output_thumbnails(storage, task_id, output_number, output_path, output_record)
                                )
                            )
                            _append_output_record_state(output_records, output_record)
                            completed_output_numbers.add(output_number)
                            coalesced_completion_write()
                            return {"index": output_number}
                        except Exception as exc:
                            if is_explicit_file_input_rejection(exc) or is_reference_file_missing_error(exc):
                                return {"index": output_number, "fatal_error": exc}
                            return failed_output(exc)
            except Exception as exc:
                return failed_output(exc)

        tasks = [asyncio.create_task(run_single_output(output_number)) for output_number in remaining_output_numbers]
        fatal_error: Exception | None = None
        try:
            for completed_task in asyncio.as_completed(tasks):
                item = await completed_task
                if isinstance(item.get("fatal_error"), Exception):
                    fatal_error = fatal_error or item["fatal_error"]
        except BaseException:
            current_task = asyncio.current_task()
            externally_cancelled = bool(
                current_task is not None and current_task.cancelling()
            )
            if task_cancel_requested(storage, task_id) and not externally_cancelled:
                await asyncio.gather(*tasks, return_exceptions=True)
            else:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            raise
        if fatal_error is not None and (
            not results
            or is_explicit_file_input_rejection(fatal_error)
            or is_reference_file_missing_error(fatal_error)
        ):
            raise fatal_error
    else:
        for output_index in range(count):
            output_number = output_index + 1
            if output_number in completed_output_numbers:
                continue
            raise_if_task_cancelled(storage, task_id)
            if output_index > 0 and batch_delay_seconds > 0:
                await asyncio.sleep(batch_delay_seconds)
                raise_if_task_cancelled(storage, task_id)
            result: ImageResult | None = None
            max_output_attempts = 1
            for attempt in range(1, max_output_attempts + 1):
                slot_started_at = utc_now()
                slot_started_monotonic = time.monotonic()
                EXECUTION_REQUEST_CONTEXT.set({
                    "attempt": int(metadata.get("execution_count") or metadata.get("attempts") or 1),
                    "output_slot": output_number,
                    "channel_id": str(metadata.get("assigned_account_id") or metadata.get("assigned_auth_source") or ""),
                })
                try:
                    prompt_kwargs = image_prompt_kwargs()
                    response_input_files = []
                    try:
                        response_file_kwargs: dict[str, Any] = {}
                        if effective_api_mode == "responses":
                            _, response_input_files = resolve_reference_files(
                                reference_file_storage,
                                raw_reference_files,
                            )
                            response_file_kwargs["reference_files"] = response_input_files
                        if mode == "edit":
                            result = await run_queued_image_call(
                                request_context,
                                params,
                                client.edit_image,
                                timeout_seconds=effective_image_request_timeout_seconds,
                                retry_count=image_request_retry_count,
                                prompt=transport_prompt,
                                images=data_urls,
                                mask_image=mask_data_url,
                                **prompt_kwargs,
                                **response_file_kwargs,
                                main_model=params.get("main_model", DEFAULT_MAIN_MODEL),
                                model=params.get("model", "gpt-image-2"),
                                size=params.get("size"),
                                quality=params.get("quality"),
                                background=params.get("background"),
                                output_format=params.get("output_format", "png"),
                                input_fidelity=params.get("input_fidelity"),
                                moderation=params.get("moderation"),
                                output_compression=params.get("output_compression"),
                                debug_sse_path=debug_sse_file,
                            )
                        else:
                            result = await run_queued_image_call(
                                request_context,
                                params,
                                client.generate_image,
                                timeout_seconds=effective_image_request_timeout_seconds,
                                retry_count=image_request_retry_count,
                                prompt=transport_prompt,
                                **prompt_kwargs,
                                **response_file_kwargs,
                                main_model=params.get("main_model", DEFAULT_MAIN_MODEL),
                                model=params.get("model", "gpt-image-2"),
                                reference_images=data_urls,
                                size=params.get("size"),
                                quality=params.get("quality"),
                                background=params.get("background"),
                                output_format=params.get("output_format", "png"),
                                moderation=params.get("moderation"),
                                output_compression=params.get("output_compression"),
                                debug_sse_path=debug_sse_file,
                            )
                    finally:
                        response_input_files.clear()
                    raise_if_task_cancelled(storage, task_id)
                    break
                except Exception as exc:
                    raise_if_task_cancelled(storage, task_id)
                    output_failures.append(exc)
                    if is_explicit_file_input_rejection(exc) or is_reference_file_missing_error(exc):
                        raise
                    # Do not replay this slot, but preserve partial success and
                    # continue the other images the user already requested.
                    if _is_non_retryable_error(exc) and not isinstance(
                        exc, (GenerationOutcomeUnknownError, GenerationTimeoutError)
                    ):
                        raise
                    if is_usage_limit_error(exc):
                        raise
                    if attempt >= max_output_attempts:
                        elapsed_seconds = _elapsed_seconds(slot_started_monotonic)
                        failed_at = utc_now()
                        output_records.append(
                            {
                                "index": output_number,
                                "status": "failed",
                                "error": _output_error_message(
                                    exc,
                                    elapsed_seconds=elapsed_seconds,
                                    timeout_seconds=effective_image_request_timeout_seconds,
                                    error_sanitizer=error_sanitizer,
                                ),
                                "attempts": _image_request_attempts(exc, attempt),
                                "started_at": slot_started_at,
                                "updated_at": failed_at,
                                "failed_at": failed_at,
                                "elapsed_seconds": elapsed_seconds,
                            }
                        )
                        _write_progress_metadata(
                            storage,
                            task_id,
                            created_at=str(metadata["created_at"]),
                            mode=mode,
                            prompt=prompt,
                            prompt_for_model=model_prompt,
                            total_count=count,
                            results=results,
                            output_paths=output_paths,
                            input_files=input_paths,
                            gallery_refs=gallery_refs,
                            reference_assets=reference_assets,
                            reference_files=reference_files,
                            request_payload=request,
                            params=params,
                            output_records=output_records,
                        )
                    else:
                        continue
            if result is None:
                continue
            # Match the concurrent path: multi-megabyte writes must not stall
            # the event loop that schedules this task's remaining slots.
            output_path = await asyncio.to_thread(
                _save_generated_output,
                storage,
                task_id,
                result,
                result.output_format or str(params.get("output_format") or "png"),
                index=output_number,
            )
            results.append(result)
            output_paths.append(output_path)
            output_record = {
                "index": output_number,
                "status": "completed",
                "file": storage.output_file(output_path),
                "url": _output_url(storage, output_path),
                "size": result.size,
                "format": result.output_format,
                "quality": result.quality,
                "background": result.background,
                "revised_prompt": result.revised_prompt,
                "usage": result.usage,
                "saved_at": utc_now(),
            }
            request_attempts = _image_request_attempts(result)
            if request_attempts > 1:
                output_record["attempts"] = request_attempts
            if result.tool_usage:
                output_record["tool_usage"] = result.tool_usage
            completed_at = utc_now()
            output_record.update(
                {
                    "started_at": slot_started_at,
                    "updated_at": completed_at,
                    "completed_at": completed_at,
                    "elapsed_seconds": _elapsed_seconds(slot_started_monotonic),
                }
            )
            output_record.update(
                _deferred_thumbnail_fields(storage, task_id, output_number, output_path)
            )
            thumbnail_flush_tasks.append(
                asyncio.create_task(
                    _generate_output_thumbnails(storage, task_id, output_number, output_path, output_record)
                )
            )
            output_records.append(output_record)
            completed_output_numbers.add(output_number)
            # Progressive visibility is contractual for sequential slots: each
            # output must publish the moment its own upstream response lands.
            # Only the thumbnail pixels are deferred; the record is complete.
            _write_progress_metadata(
                storage,
                task_id,
                created_at=str(metadata["created_at"]),
                mode=mode,
                prompt=prompt,
                prompt_for_model=model_prompt,
                total_count=count,
                results=results,
                output_paths=output_paths,
                input_files=input_paths,
                gallery_refs=gallery_refs,
                reference_assets=reference_assets,
                reference_files=reference_files,
                request_payload=request,
                params=params,
                output_records=output_records,
            )


    if not results and any(record.get("status") == "failed" for record in output_records):
        failure_messages = [str(record.get("error") or "") for record in output_records if record.get("status") == "failed"]
        error = RuntimeError("; ".join(message for message in failure_messages if message) or "All outputs failed")
        if output_failures:
            # Keep structured provider and request-stage information through aggregation.
            terminal = next((failure for failure in output_failures
                             if transport_failure(failure) is not None or _is_non_retryable_error(failure)),
                            output_failures[0])
            raise error from terminal
        raise error

    for flush_task in thumbnail_flush_tasks:
        try:
            await flush_task
        except Exception:
            logging.getLogger(__name__).debug("deferred thumbnail generation failed for task %s", task_id, exc_info=True)

    return _finalize_generated_task(
        storage,
        task_id,
        str(metadata["created_at"]),
        mode,
        prompt,
        model_prompt,
        results,
        input_paths,
        gallery_refs,
        reference_assets,
        request,
        params,
        output_paths,
        output_records,
        reference_files,
    )
