"""Rollback journaling primitives.

``atomic_json_write`` is the single implementation of the write-temp-fsync-
replace-restricted JSON write both domains use for status/plan/result/journal
files. ``merge_journal_tasks`` upserts one per-task record into an existing
journal payload, preserving the prior failure-domain semantics: a missing file
starts an empty list while a malformed one is rejected.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ...file_permissions import restrict_file_descriptor
from .timestamps import fsync_directory


def atomic_json_write(
    path: Path,
    payload: object,
    *,
    directory: Path,
    sort_keys: bool = True,
    fsync_dir: bool = True,
    ensure_ascii: bool = False,
) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=directory,
    )
    temporary = Path(temporary_name)
    try:
        restrict_file_descriptor(descriptor)
        with os.fdopen(descriptor, "w", encoding="utf-8") as destination:
            descriptor = -1
            json.dump(
                payload,
                destination,
                ensure_ascii=ensure_ascii,
                separators=(",", ":"),
                sort_keys=sort_keys,
            )
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary, path)
        if fsync_dir:
            fsync_directory(directory)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def merge_journal_tasks(
    path: Path,
    task_record: dict[str, Any],
    *,
    invalid_code: str,
) -> list[dict[str, Any]]:
    """Upsert ``task_record`` (keyed on ``task_id``) into a journal file's list."""
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        tasks: list[dict[str, Any]] = []
    else:
        if not isinstance(existing, dict) or not isinstance(existing.get("tasks"), list):
            raise ValueError(invalid_code)
        tasks = [
            item
            for item in existing["tasks"]
            if isinstance(item, dict) and item.get("task_id") != task_record["task_id"]
        ]
    tasks.append(task_record)
    return tasks


__all__ = ("atomic_json_write", "merge_journal_tasks")
