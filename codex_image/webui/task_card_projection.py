from __future__ import annotations

import re
from math import gcd
from typing import Any

from codex_image.generation.catalog import GPT_IMAGE_MODEL_IDS


TASK_CARD_PARAMETER_KEYS = ("canvas.aspect_ratio", "canvas.resolution")
KNOWN_RATIO_ORIENTATIONS = {
    "1:1": "square",
    "4:5": "portrait",
    "5:4": "landscape",
    "3:4": "portrait",
    "4:3": "landscape",
    "2:3": "portrait",
    "3:2": "landscape",
    "9:16": "portrait",
    "16:9": "landscape",
    "9:21": "portrait",
    "21:9": "landscape",
}
GPT_IMAGE_2_PRESET_SIZES_BY_RESOLUTION = {
    "1K": frozenset(
        {
            "1024x1024",
            "1024x1280",
            "1280x1024",
            "1152x1536",
            "1536x1152",
            "1024x1536",
            "1536x1024",
            "864x1536",
            "1536x864",
            "672x1568",
            "1568x672",
        }
    ),
    "2K": frozenset(
        {
            "2048x2048",
            "1600x2000",
            "2000x1600",
            "1536x2048",
            "2048x1536",
            "1344x2016",
            "2016x1344",
            "1152x2048",
            "2048x1152",
            "1152x2688",
            "2688x1152",
        }
    ),
    "4K": frozenset(
        {
            "2880x2880",
            "2560x3200",
            "3200x2560",
            "2448x3264",
            "3264x2448",
            "2336x3504",
            "3504x2336",
            "2160x3840",
            "3840x2160",
            "1632x3808",
            "3808x1632",
        }
    ),
}


def safe_task_canvas_parameters(generation_snapshot: object) -> dict[str, str]:
    if not isinstance(generation_snapshot, dict):
        return {}
    requested_parameters = generation_snapshot.get("requested_parameters")
    if not isinstance(requested_parameters, dict):
        return {}
    safe: dict[str, str] = {}
    for key in TASK_CARD_PARAMETER_KEYS:
        value = requested_parameters.get(key)
        if isinstance(value, str) and value.strip():
            safe[key] = value.strip()
    if str(generation_snapshot.get("canonical_model_id") or "").strip() in GPT_IMAGE_MODEL_IDS:
        for key, value in _gpt_image_2_card_canvas_parameters(requested_parameters).items():
            safe.setdefault(key, value)
    return safe


def _gpt_image_2_card_canvas_parameters(requested_parameters: dict[str, Any]) -> dict[str, str]:
    size = normalize_canvas_size(requested_parameters.get("canvas.size"))
    if not size:
        return {}
    parameters: dict[str, str] = {}
    ratio = known_ratio_from_size(size)
    if ratio:
        parameters["canvas.aspect_ratio"] = ratio
    for resolution, preset_sizes in GPT_IMAGE_2_PRESET_SIZES_BY_RESOLUTION.items():
        if size in preset_sizes:
            parameters["canvas.resolution"] = resolution
            break
    return parameters


def project_task_generation_snapshot(generation_snapshot: object) -> dict[str, Any]:
    if not isinstance(generation_snapshot, dict):
        return {}
    projected: dict[str, Any] = {}
    canonical_model_id = str(generation_snapshot.get("canonical_model_id") or "").strip()
    if canonical_model_id:
        projected["canonical_model_id"] = canonical_model_id
    requested_parameters = safe_task_canvas_parameters(generation_snapshot)
    if requested_parameters:
        projected["requested_parameters"] = requested_parameters
    return projected


def normalize_canvas_size(value: Any) -> str:
    text = str(value or "").strip().lower()
    dimensions = size_dimensions(text)
    if dimensions is None:
        return ""
    return f"{dimensions[0]}x{dimensions[1]}"


def known_ratio_from_size(size: str) -> str:
    dimensions = size_dimensions(size)
    if dimensions is None:
        return ""
    width, height = dimensions
    divisor = gcd(width, height)
    ratio = f"{width // divisor}:{height // divisor}"
    return ratio if ratio in KNOWN_RATIO_ORIENTATIONS else ""


def size_dimensions(size: str) -> tuple[int, int] | None:
    if "x" not in size:
        return None
    raw_width, raw_height = size.lower().split("x", 1)
    try:
        width = int(raw_width)
        height = int(raw_height)
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height

DIMENSION_SIZE_RE = re.compile(r"^\s*(\d{1,5})\s*[xX×]\s*(\d{1,5})\s*$")

def sidebar_task_card(metadata: dict[str, Any], *, terminal_at: str = "") -> dict[str, Any]:
    task_id = str(metadata.get("task_id") or "")
    params = metadata.get("params") if isinstance(metadata.get("params"), dict) else {}
    generation_snapshot = project_task_generation_snapshot(metadata.get("generation_snapshot"))
    size = sidebar_display_size(metadata, params)
    requested_size = sidebar_requested_size(params) or size
    thumbnail_url = first_sidebar_thumbnail_url(metadata)
    card = {
        "task_id": task_id,
        "summary_only": True,
        "created_at": metadata.get("created_at") or "",
        "updated_at": metadata.get("updated_at") or "",
        "viewed_at": metadata.get("viewed_at") or "",
        "queued_at": metadata.get("queued_at") or "",
        "started_at": metadata.get("started_at") or "",
        "attempt_started_at": metadata.get("attempt_started_at") or "",
        "completed_at": metadata.get("completed_at") or "",
        "terminal_at": metadata.get("terminal_at") or terminal_at or metadata.get("completed_at") or "",
        "status": metadata.get("status") or "",
        "mode": metadata.get("mode") or "",
        "batch_id": metadata.get("batch_id") or "",
        "prompt": truncate_text(metadata.get("prompt") or metadata.get("prompt_for_model") or "", 260),
        "output_size": size,
        "params": {
            "size": requested_size,
            "ratio": params.get("ratio") or "",
            "resolution": params.get("resolution") or "",
            "orientation": params.get("orientation") or "",
            "n": nonnegative_int(metadata.get("total_count") or params.get("n") or 1, 1),
            "prompt_fidelity": params.get("prompt_fidelity") or "",
            "api_provider_id": params.get("api_provider_id") or "",
            "api_provider_name": params.get("api_provider_name") or "",
        },
        "generation_snapshot": generation_snapshot,
        "backend": metadata.get("backend") or metadata.get("requested_backend") or "",
        "requested_backend": metadata.get("requested_backend") or metadata.get("backend") or "",
        "api_provider_id": metadata.get("api_provider_id") or params.get("api_provider_id") or "",
        "api_provider_name": metadata.get("api_provider_name") or params.get("api_provider_name") or "",
        "generated_count": nonnegative_int(metadata.get("generated_count"), 0),
        "failed_count": nonnegative_int(metadata.get("failed_count"), 0),
        "total_count": nonnegative_int(metadata.get("total_count") or params.get("n"), 1),
        "attempts": nonnegative_int(metadata.get("attempts"), 0),
        "max_attempts": nonnegative_int(metadata.get("max_attempts"), 0),
        "last_error": metadata.get("last_error") or metadata.get("error") or "",
        "error": metadata.get("error") or "",
        "cancel_requested": bool(metadata.get("cancel_requested")),
        "cancelled_at": metadata.get("cancelled_at") or "",
        "retrying_failed_slots": metadata.get("retrying_failed_slots") if isinstance(metadata.get("retrying_failed_slots"), list) else [],
        "input_thumbnail_urls": sidebar_input_thumbnail_urls(metadata),
        "thumbnail_urls": [thumbnail_url] if thumbnail_url else [],
    }
    return {key: value for key, value in card.items() if value not in ("", [], {}) or key in {"task_id", "summary_only", "params"}}


def sidebar_display_size(metadata: dict[str, Any], params: dict[str, Any]) -> str:
    for value in (
        metadata.get("output_size"),
        first_dimension_list_value(metadata.get("output_sizes")),
        first_output_dimension_value(metadata),
        params.get("size"),
    ):
        size = normalize_dimension_size(value)
        if size:
            return size
    requested_size = str(params.get("size") or "")
    return requested_size if requested_size and not requested_size.isdigit() else ""


def sidebar_requested_size(params: dict[str, Any]) -> str:
    return normalize_dimension_size(params.get("size"))


def normalize_dimension_size(value: Any) -> str:
    match = DIMENSION_SIZE_RE.match(str(value or ""))
    if not match:
        return ""
    width = int(match.group(1))
    height = int(match.group(2))
    if width <= 0 or height <= 0:
        return ""
    return f"{width}x{height}"


def first_dimension_list_value(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    for item in value:
        size = normalize_dimension_size(item)
        if size:
            return size
    return ""


def first_output_dimension_value(metadata: dict[str, Any]) -> str:
    outputs = metadata.get("outputs")
    if not isinstance(outputs, list):
        return ""
    for output in outputs:
        if not isinstance(output, dict):
            continue
        size = normalize_dimension_size(output.get("size"))
        if size:
            return size
    return ""


def sidebar_input_thumbnail_urls(metadata: dict[str, Any]) -> list[str]:
    urls = metadata.get("input_thumbnail_urls")
    if isinstance(urls, list):
        clean_urls = [str(url) for url in urls if url]
        if clean_urls:
            return clean_urls
    input_sources = metadata.get("input_sources")
    if isinstance(input_sources, list):
        source_urls: list[str] = []
        for source in input_sources:
            if not isinstance(source, dict) or source.get("missing"):
                continue
            url = source.get("thumbnail_url") or source.get("image_url")
            if url:
                source_urls.append(str(url))
        if source_urls:
            return source_urls
    task_id = str(metadata.get("task_id") or "")
    input_files = metadata.get("input_files")
    if not task_id or not isinstance(input_files, list):
        return []
    return [f"/api/tasks/{task_id}/inputs/{index}/thumbnail" for index, _ in enumerate(input_files, start=1)]


def first_sidebar_thumbnail_url(metadata: dict[str, Any]) -> str:
    thumbnail_route = first_output_thumbnail_route(metadata)
    if thumbnail_route:
        return thumbnail_route
    thumbnail_urls = metadata.get("thumbnail_urls")
    if isinstance(thumbnail_urls, list):
        for url in thumbnail_urls:
            if url:
                return str(url)
    outputs = metadata.get("outputs")
    if isinstance(outputs, list):
        for output in outputs:
            if not isinstance(output, dict):
                continue
            thumbnail_url = output.get("thumbnail_url") or output_file_url(output.get("thumbnail_file"))
            if thumbnail_url:
                return thumbnail_url
    task_id = str(metadata.get("task_id") or "")
    output_files = metadata.get("output_files")
    if task_id and isinstance(output_files, list) and output_files:
        return f"/api/tasks/{task_id}/outputs/1/thumbnail"
    output_file = metadata.get("output_file")
    if task_id and output_file:
        return f"/api/tasks/{task_id}/outputs/1/thumbnail"
    return ""


def first_output_thumbnail_route(metadata: dict[str, Any]) -> str:
    task_id = str(metadata.get("task_id") or "")
    if not task_id:
        return ""
    output_files = metadata.get("output_files") if isinstance(metadata.get("output_files"), list) else []
    output_urls = metadata.get("output_urls") if isinstance(metadata.get("output_urls"), list) else []
    outputs = metadata.get("outputs")
    if isinstance(outputs, list):
        for fallback_index, output in enumerate(outputs, start=1):
            if not isinstance(output, dict):
                continue
            status = str(output.get("status") or "completed")
            if status != "completed":
                continue
            index = positive_int(output.get("index")) or fallback_index
            if (
                output.get("file")
                or (index <= len(output_files) and output_files[index - 1])
                or is_local_output_url(output.get("url"))
                or (index <= len(output_urls) and is_local_output_url(output_urls[index - 1]))
            ):
                return f"/api/tasks/{task_id}/outputs/{index}/sidebar-thumbnail"
    if output_files:
        return f"/api/tasks/{task_id}/outputs/1/sidebar-thumbnail"
    if output_urls and is_local_output_url(output_urls[0]):
        return f"/api/tasks/{task_id}/outputs/1/sidebar-thumbnail"
    output_file = metadata.get("output_file")
    if output_file:
        return f"/api/tasks/{task_id}/outputs/1/sidebar-thumbnail"
    if is_local_output_url(metadata.get("output_url")):
        return f"/api/tasks/{task_id}/outputs/1/sidebar-thumbnail"
    return ""


def is_local_output_url(value: Any) -> bool:
    return str(value or "").startswith("/outputs/")


def output_file_url(filename: Any) -> str:
    parts = [part for part in str(filename or "").split("/") if part]
    return "/outputs/" + "/".join(parts) if parts else ""


def positive_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def truncate_text(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def nonnegative_int(value: Any, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return number if number >= 0 else fallback
