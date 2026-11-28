"""Verified zip-member extraction into staging files.

One implementation of stream-member-to-staged-file with byte-count and sha256
verification, restrictive permissions and fsync durability. Both backup import
pipelines stage archive members this way before restore.
"""

from __future__ import annotations

import hashlib
import os
import zipfile
from pathlib import Path

from ...file_permissions import restrict_file_descriptor
from .timestamps import ZIP_STREAM_BYTES


def extract_member_verified(
    archive: zipfile.ZipFile,
    source: zipfile.ZipInfo | str,
    target: Path,
    *,
    expected_size: int,
    expected_sha256: str,
    mismatch_code: str,
    hash_mismatch_code: str | None = None,
    max_bytes: int | None = None,
    oversize_code: str | None = None,
    chunk_bytes: int = ZIP_STREAM_BYTES,
    no_follow: bool = False,
    chmod_final: bool = False,
) -> None:
    """Stream one archive member into ``target`` with verification.

    - size over ``expected_size`` (or over ``max_bytes`` when given) aborts with
      ``mismatch_code``/``oversize_code`` respectively;
    - final size or sha256 mismatch raises ``mismatch_code``;
    - ``no_follow`` adds O_NOFOLLOW where the platform supports it;
    - ``chmod_final`` re-applies 0o600 after the write (user-config behavior).
    """
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if no_follow and hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(target, flags, 0o600)
    digest = hashlib.sha256()
    written = 0
    ceiling = expected_size if max_bytes is None else max(expected_size, max_bytes)
    read_size = chunk_bytes if max_bytes is None else min(chunk_bytes, max_bytes + 1)
    try:
        restrict_file_descriptor(descriptor)
        with os.fdopen(descriptor, "wb") as destination, archive.open(source, "r") as member:
            descriptor = -1
            while chunk := member.read(read_size):
                written += len(chunk)
                if written > expected_size or (max_bytes is not None and written > max_bytes):
                    raise ValueError(oversize_code if oversize_code is not None else mismatch_code)
                destination.write(chunk)
                digest.update(chunk)
            destination.flush()
            os.fsync(destination.fileno())
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if written != expected_size:
        raise ValueError(mismatch_code)
    if digest.hexdigest() != expected_sha256:
        raise ValueError(hash_mismatch_code if hash_mismatch_code is not None else mismatch_code)
    if chmod_final:
        os.chmod(target, 0o600)


__all__ = ("extract_member_verified",)
