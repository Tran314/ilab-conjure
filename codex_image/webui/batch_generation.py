"""Batch cartesian generation orchestration — pure helpers.

The batch submission expands style (reference) assets x template assets into
one standard generation task per combination. Every task keeps the exact same
shape as a single ``/api/generate`` submission; the only additions are the
``batch_id`` / ``batch_index`` / ``batch_size`` metadata fields and the fixed
reference ordering [style, template] (image-to-image models are sensitive to
reference order — the first image is the subject).
"""

from __future__ import annotations

import uuid
from typing import Any

from codex_image.webui.task_enrichment import task_output_projection

MAX_BATCH_REFERENCE_ASSETS = 10
MAX_BATCH_TEMPLATE_ASSETS = 10
MAX_BATCH_TASKS = 100


def normalize_batch_image_ids(values: Any, *, field: str) -> list[str]:
    """Validate one side of the cartesian input as a deduped image-id list.

    Gallery item ids and reference asset ids both flow through here — uploads
    are committed to the reference asset store before expansion, so every id
    is content-addressed regardless of which store owns the record.
    """
    if not isinstance(values, list):
        raise ValueError(f"{field} must be a list of image ids")
    ids: list[str] = []
    seen: set[str] = set()
    for item in values:
        image_id = str(item or "").strip()
        if not image_id or image_id in seen:
            continue
        seen.add(image_id)
        ids.append(image_id)
    if not ids:
        raise ValueError(f"{field} must select at least one image")
    limit = MAX_BATCH_REFERENCE_ASSETS if field == "reference_image_ids" else MAX_BATCH_TEMPLATE_ASSETS
    if len(ids) > limit:
        raise ValueError(f"{field} supports at most {limit} images")
    return ids


def cartesian_pairs(
    reference_image_ids: list[str],
    template_image_ids: list[str],
) -> list[tuple[str, str]]:
    """Expand the full cartesian product, style-major ordering."""
    return [
        (reference_id, template_id)
        for reference_id in reference_image_ids
        for template_id in template_image_ids
    ]


def new_batch_id() -> str:
    return uuid.uuid4().hex


def batch_reference_image_order(
    pair: tuple[str, str],
    kinds: dict[str, str],
) -> list[dict[str, str]]:
    """Fixed reference order for one combination: style first, template second.

    ``kinds`` maps every image id to its durable store (``"gallery"`` or
    ``"asset"``) — uploads are committed as reference assets, gallery picks
    stay gallery refs.
    """
    return [
        {"kind": kinds[pair[0]], "id": pair[0]},
        {"kind": kinds[pair[1]], "id": pair[1]},
    ]


def summarize_batch(tasks: list[dict[str, Any]], *, batch_id: str) -> dict[str, Any]:
    """Aggregate the status of every task sharing one batch id."""
    status_counts: dict[str, int] = {}
    completed = 0
    failed = 0
    cancelled = 0
    running = 0
    queued = 0
    retryable_failed: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    for metadata in sorted(
        tasks,
        key=lambda item: (
            item.get("batch_index") if isinstance(item.get("batch_index"), int) else 1 << 30,
            str(item.get("task_id") or ""),
        ),
    ):
        status = "cancelled" if metadata.get("cancelled_at") else str(metadata.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
        if status == "completed":
            completed += 1
        elif status in {"failed", "partial_failed"}:
            failed += 1
        elif status == "cancelled":
            cancelled += 1
        elif status in {"running", "cancelling"}:
            running += 1
        elif status in {"queued", "submitting"}:
            queued += 1
        entry = {
            "task_id": str(metadata.get("task_id") or ""),
            "batch_index": metadata.get("batch_index"),
            "status": status,
            "reference_asset_id": None,
            "template_asset_id": None,
        }
        entry.update(task_output_projection(metadata, entry["task_id"]))
        order = metadata.get("reference_image_order")
        if isinstance(order, list):
            asset_ids = [
                str(entry_item.get("id"))
                for entry_item in order
                if isinstance(entry_item, dict) and entry_item.get("kind") in {"asset", "gallery"}
            ]
            if len(asset_ids) >= 2:
                entry["reference_asset_id"] = asset_ids[0]
                entry["template_asset_id"] = asset_ids[1]
        entries.append(entry)
        if status in {"failed", "partial_failed"}:
            retryable_failed.append({"task_id": entry["task_id"], "batch_index": entry["batch_index"]})
    total = len(entries)
    if running or queued:
        batch_status = "running"
    elif failed:
        batch_status = "failed" if total == failed else "partial_failed"
    elif cancelled:
        batch_status = "cancelled" if total == cancelled else "partial_cancelled"
    elif total and completed == total:
        batch_status = "completed"
    elif total:
        batch_status = "running"
    else:
        batch_status = "unknown"
    superseded_ids = {
        str(metadata.get("batch_superseded_by") or "")
        for metadata in tasks
        if str(metadata.get("batch_superseded_by") or "")
    }
    superseded_by = (
        next(iter(superseded_ids))
        if len(superseded_ids) == 1
        and all(str(metadata.get("batch_superseded_by") or "") in superseded_ids for metadata in tasks)
        else ""
    )
    return {
        "batch_id": batch_id,
        "total": total,
        "completed": completed,
        "failed": failed,
        "cancelled": cancelled,
        "running": running,
        "queued": queued,
        "status": batch_status,
        "status_counts": status_counts,
        "tasks": entries,
        "retryable_failed_tasks": retryable_failed,
        "superseded_by": superseded_by,
    }
