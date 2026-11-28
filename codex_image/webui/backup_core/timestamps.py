"""Time, digest and filesystem-durability primitives shared by backup layers."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path


ZIP_STREAM_BYTES = 1024 * 1024


def timestamp_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def timestamp_of(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def file_sha256(path: Path, *, chunk_bytes: int = ZIP_STREAM_BYTES) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while chunk := source.read(chunk_bytes):
            digest.update(chunk)
    return digest.hexdigest()


def fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


__all__ = (
    "ZIP_STREAM_BYTES",
    "file_sha256",
    "fsync_directory",
    "parse_timestamp",
    "timestamp_now",
    "timestamp_of",
)
