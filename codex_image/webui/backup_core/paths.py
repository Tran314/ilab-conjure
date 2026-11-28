"""Archive-id, member-path and upload-filename validation primitives."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path, PurePosixPath, PureWindowsPath


SAFE_ARCHIVE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SHA256_LOWER_RE = re.compile(r"^[0-9a-f]{64}$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def has_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def validated_member_path(
    value: object,
    invalid_code: str,
    *,
    require_nfkc_exact: bool = False,
) -> str:
    """Validate one zip member path against traversal/control/absolute forms.

    ``require_nfkc_exact`` selects the stricter user-config variant which also
    rejects paths whose NFKC normalization differs from the raw text and paths
    with a Windows drive prefix. Both variants reject backslashes, absolute
    paths, empty/dot/dot-dot segments and control characters.
    """
    if not isinstance(value, str) or not value:
        raise ValueError(invalid_code)
    if has_control_characters(value):
        raise ValueError(invalid_code)
    if "\\" in value or value.startswith("/") or PureWindowsPath(value).is_absolute():
        raise ValueError(invalid_code)
    raw_parts = value.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        raise ValueError(invalid_code)
    if require_nfkc_exact:
        if _WINDOWS_DRIVE_RE.match(value):
            raise ValueError(invalid_code)
        normalized = unicodedata.normalize("NFKC", value)
        normalized_parts = normalized.split("/")
        if (
            normalized != value
            or "\\" in normalized
            or normalized.startswith("/")
            or PureWindowsPath(normalized).is_absolute()
            or _WINDOWS_DRIVE_RE.match(normalized)
            or len(raw_parts) != len(normalized_parts)
            or any(part in {"", ".", ".."} for part in normalized_parts)
        ):
            raise ValueError(invalid_code)
        return PurePosixPath(value).as_posix()
    return "/".join(raw_parts)


def validated_upload_filename(
    filename: object,
    invalid_code: str,
    *,
    strip: bool = False,
) -> str:
    """Validate an upload filename: basename-only ``*.zip`` without controls."""
    if strip:
        clean = str(filename or "").strip()
        if (
            not clean
            or len(clean.encode("utf-8")) > 255
            or Path(clean).name != clean
            or not clean.lower().endswith(".zip")
            or any(ord(character) < 32 for character in clean)
        ):
            raise ValueError(invalid_code)
        return clean
    if not isinstance(filename, str) or not filename or len(filename) > 255:
        raise ValueError(invalid_code)
    if filename != Path(filename).name or "/" in filename or "\\" in filename:
        raise ValueError(invalid_code)
    if has_control_characters(filename):
        raise ValueError(invalid_code)
    if Path(filename).suffix.lower() != ".zip":
        raise ValueError(invalid_code)
    return filename


def validated_session_id(session_id: object, not_found_code: str) -> str:
    if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
        raise ValueError(not_found_code)
    return session_id


def is_safe_archive_id(value: str) -> bool:
    return bool(SAFE_ARCHIVE_ID_RE.fullmatch(value)) and value not in {".", ".."}


def reject_unsafe_portable_filename(filename: str, invalid_code: str) -> None:
    if (
        not filename
        or len(filename) > 255
        or filename in {".", ".."}
        or any(character in '<>:"/\\|?*' for character in filename)
        or has_control_characters(filename)
    ):
        raise ValueError(invalid_code)
    normalized = unicodedata.normalize("NFKC", filename)
    if normalized in {".", ".."} or any(character in "/\\" for character in normalized):
        raise ValueError(invalid_code)


__all__ = (
    "SAFE_ARCHIVE_ID_RE",
    "SESSION_ID_RE",
    "SHA256_HEX_RE",
    "SHA256_LOWER_RE",
    "has_control_characters",
    "is_safe_archive_id",
    "reject_unsafe_portable_filename",
    "validated_member_path",
    "validated_session_id",
    "validated_upload_filename",
)
