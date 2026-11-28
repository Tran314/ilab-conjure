"""Chunked-upload session state machine.

One implementation of the create/append/retry byte-level machinery both backup
import services use. Domains own their session dataclasses, records registry,
locking, capacity preflight and status persistence; this machine owns input
validation, offset enforcement, idempotent-retry detection, the atomic append
write (with truncate-back rollback) and digest bookkeeping.

Policy divergence retained by parameter (documented in the batch-2 report):
``verify_retry_bytes`` re-reads the stored chunk bytes on an idempotent retry
(history behavior). The user-config domain does not re-read; both detect any
tamper at validate-time via the whole-file digest.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Protocol

from .paths import SHA256_HEX_RE, validated_session_id, validated_upload_filename
from ...file_permissions import restrict_file_descriptor


class UploadRecord(Protocol):
    """Shape both domain ``_SessionRecord`` types already implement."""

    session: object
    digest: object  # hashlib sha256 object
    last_offset: int | None
    last_size: int
    last_sha256: str | None


@dataclass(frozen=True)
class UploadCodes:
    not_found: str
    filename_invalid: str
    size_invalid: str
    upload_too_large: str
    offset_invalid: str
    chunk_invalid: str
    chunk_too_large: str
    chunk_hash_mismatch: str
    chunk_retry_mismatch: str
    upload_overflow: str
    upload_state_invalid: str
    lifecycle_conflict: str
    upload_unreadable: str
    already_validated: str | None = None


class ChunkedUploadMachine:
    def __init__(
        self,
        codes: UploadCodes,
        *,
        max_upload_bytes: int,
        max_chunk_bytes: int,
        verify_retry_bytes: bool,
        filename_strip: bool = False,
        restrict_descriptor: Callable[[int], None] | None = None,
    ) -> None:
        self._codes = codes
        self._max_upload_bytes = max_upload_bytes
        self._max_chunk_bytes = max_chunk_bytes
        self._verify_retry_bytes = verify_retry_bytes
        self._filename_strip = filename_strip
        self._restrict_descriptor = (
            restrict_descriptor
            if restrict_descriptor is not None
            else restrict_file_descriptor
        )

    def validate_filename(self, filename: object) -> str:
        return validated_upload_filename(
            filename,
            self._codes.filename_invalid,
            strip=self._filename_strip,
        )

    def validate_size(self, size_bytes: object) -> int:
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes <= 0:
            raise ValueError(self._codes.size_invalid)
        if size_bytes > self._max_upload_bytes:
            raise ValueError(self._codes.upload_too_large)
        return size_bytes

    def validate_session_id(self, session_id: object) -> str:
        return validated_session_id(session_id, self._codes.not_found)

    def create_upload_file(self, upload_path: Path) -> None:
        """Create the empty upload target with restrictive permissions."""
        descriptor = os.open(upload_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            self._restrict_descriptor(descriptor)
        finally:
            os.close(descriptor)

    def validate_chunk_inputs(
        self,
        session_id: object,
        offset: object,
        chunk: object,
        sha256: object,
    ) -> tuple[str, int, bytes, str]:
        codes = self._codes
        normalized_id = self.validate_session_id(session_id)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError(codes.offset_invalid)
        if not isinstance(chunk, bytes) or not chunk:
            raise ValueError(codes.chunk_invalid)
        if len(chunk) > self._max_chunk_bytes:
            raise ValueError(codes.chunk_too_large)
        if not isinstance(sha256, str) or not SHA256_HEX_RE.fullmatch(sha256):
            raise ValueError(codes.chunk_hash_mismatch)
        actual_sha256 = hashlib.sha256(chunk).hexdigest()
        if actual_sha256 != sha256.lower():
            raise ValueError(codes.chunk_hash_mismatch)
        return normalized_id, offset, chunk, actual_sha256

    def append(
        self,
        record: UploadRecord,
        offset: int,
        chunk: bytes,
        actual_sha256: str,
        *,
        upload_path: Path,
        now: Callable[[], str],
        write_status: Callable[[object], None],
        before_write: Callable[[int], None] | None = None,
    ) -> object:
        """Append one validated chunk to the session upload.

        ``record`` is the domain session record (mutated in place, matching the
        pre-existing domain behavior); the updated session object is returned.
        ``write_status`` persists the updated session inside the same failure
        domain as the byte write: if either fails, the file is truncated back
        to its previous size so a retry stays possible.
        """
        codes = self._codes
        current = record.session
        status = getattr(current, "status")
        if status == "validated" and codes.already_validated is not None:
            raise ValueError(codes.already_validated)
        if status not in {"uploading", "uploaded"}:
            raise ValueError(codes.lifecycle_conflict)
        uploaded_bytes = getattr(current, "uploaded_bytes")
        size_bytes = getattr(current, "size_bytes")
        if offset != uploaded_bytes:
            if record.last_offset == offset:
                return self._retry_last_chunk(record, chunk, actual_sha256, upload_path)
            raise ValueError(codes.offset_invalid)
        if uploaded_bytes + len(chunk) > size_bytes:
            raise ValueError(codes.upload_overflow)
        if before_write is not None:
            before_write(len(chunk))
        previous_size = uploaded_bytes
        try:
            with upload_path.open("r+b") as destination:
                destination.seek(0, os.SEEK_END)
                if destination.tell() != previous_size:
                    raise ValueError(codes.upload_state_invalid)
                destination.write(chunk)
                destination.flush()
                os.fsync(destination.fileno())
            updated_bytes = previous_size + len(chunk)
            updated = replace(
                current,
                uploaded_bytes=updated_bytes,
                status="uploaded" if updated_bytes == size_bytes else "uploading",
                updated_at=now(),
            )
            write_status(updated)
        except Exception:
            try:
                with upload_path.open("r+b") as destination:
                    destination.truncate(previous_size)
                    destination.flush()
                    os.fsync(destination.fileno())
            except OSError:
                pass
            raise
        record.digest.update(chunk)
        record.last_offset = offset
        record.last_size = len(chunk)
        record.last_sha256 = actual_sha256
        record.session = updated
        return updated

    def _retry_last_chunk(
        self,
        record: UploadRecord,
        chunk: bytes,
        actual_sha256: str,
        upload_path: Path,
    ) -> object:
        codes = self._codes
        if record.last_sha256 != actual_sha256 or record.last_size != len(chunk):
            raise ValueError(codes.chunk_retry_mismatch)
        if self._verify_retry_bytes:
            try:
                with upload_path.open("rb") as source:
                    source.seek(record.last_offset or 0)
                    stored = source.read(len(chunk) + 1)
            except OSError as exc:
                raise ValueError(codes.upload_unreadable) from exc
            if stored != chunk:
                raise ValueError(codes.chunk_retry_mismatch)
        return record.session


__all__ = (
    "ChunkedUploadMachine",
    "UploadCodes",
    "UploadRecord",
)
