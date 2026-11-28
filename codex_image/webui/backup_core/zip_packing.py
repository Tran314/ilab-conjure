"""Zip member packing with digest/size verification.

One implementation of the write-source-into-zip-member loop both export
services use: stream a file (or inline bytes) into a zip member in bounded
chunks, verify byte count and sha256 against the plan, report progress.
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Callable


def pack_member_from_source(
    archive: zipfile.ZipFile,
    member_path: str,
    source_path: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    chunk_bytes: int,
    changed_code: str,
    unreadable_code: str,
    progress: Callable[[int], None] | None = None,
    should_cancel: Callable[[], None] | None = None,
) -> int:
    """Stream ``source_path`` into a new zip member with verification."""
    digest = hashlib.sha256()
    actual_size = 0
    with archive.open(member_path, "w", force_zip64=True) as member:
        try:
            with source_path.open("rb") as source:
                while True:
                    if should_cancel is not None:
                        should_cancel()
                    chunk = source.read(chunk_bytes)
                    if not chunk:
                        break
                    if actual_size + len(chunk) > expected_size:
                        raise ValueError(changed_code)
                    member.write(chunk)
                    digest.update(chunk)
                    actual_size += len(chunk)
                    if progress is not None:
                        progress(len(chunk))
        except OSError as exc:
            raise ValueError(unreadable_code) from exc
    if actual_size != expected_size or digest.hexdigest() != expected_sha256:
        raise ValueError(changed_code)
    return actual_size


def pack_member_from_bytes(
    archive: zipfile.ZipFile,
    member_path: str,
    payload: bytes,
    *,
    expected_size: int,
    expected_sha256: str,
    chunk_bytes: int,
    changed_code: str,
    progress: Callable[[int], None] | None = None,
    should_cancel: Callable[[], None] | None = None,
) -> int:
    """Write inline bytes into a new zip member with verification."""
    digest = hashlib.sha256()
    actual_size = 0
    with archive.open(member_path, "w", force_zip64=True) as member:
        for offset in range(0, len(payload), chunk_bytes):
            if should_cancel is not None:
                should_cancel()
            chunk = payload[offset : offset + chunk_bytes]
            if actual_size + len(chunk) > expected_size:
                raise ValueError(changed_code)
            member.write(chunk)
            digest.update(chunk)
            actual_size += len(chunk)
            if progress is not None:
                progress(len(chunk))
    if actual_size != expected_size or digest.hexdigest() != expected_sha256:
        raise ValueError(changed_code)
    return actual_size


__all__ = ("pack_member_from_bytes", "pack_member_from_source")
