"""Zip central-directory and member validation machinery.

One implementation of the path-traversal/size/count/compression-bound scan
both backup domains apply to uploaded archives. Every rejection carries the
domain-supplied error code; nothing here knows which domain is driving.
"""

from __future__ import annotations

import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from typing import Callable

from .timestamps import ZIP_STREAM_BYTES


SUPPORTED_COMPRESSION = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})


@dataclass(frozen=True)
class CentralDirectoryCodes:
    """Error codes the domain wants for each rejection reason."""

    too_many_entries: str
    duplicate_member: str
    member_too_large: str
    expanded_too_large: str
    compression_ratio: str
    compression_unsupported: str
    encrypted_forbidden: str
    invalid_path: str
    # Members with file types other than regular/symlink. History distinguishes
    # symlinks (`symlink_forbidden`) from other specials; user-config treats
    # both plus directories as one "non-regular" error. Supplying the same code
    # for both keys reproduces the user-config behavior.
    symlink_forbidden: str
    non_regular: str
    zip_invalid: str
    # Optional per-entry hook for the manifest oversize pre-check; None skips it.
    manifest_too_large: str | None = None


@dataclass(frozen=True)
class CentralDirectoryLimits:
    max_entries: int
    max_member_bytes: int
    max_expanded_bytes: int
    max_compression_ratio: float
    max_manifest_bytes: int | None = None


class CentralDirectoryValidator:
    """Scans ``ZipInfo`` records enforcing count/size/type/compression bounds.

    ``validate`` returns a ``{validated_path: ZipInfo}`` map in archive order.
    ``path_validator`` is the domain member-path validator: it receives the raw
    ``ZipInfo.orig_filename`` and returns the canonical path or raises
    ``ValueError`` with the domain's invalid-path code.
    """

    def __init__(
        self,
        limits: CentralDirectoryLimits,
        codes: CentralDirectoryCodes,
        path_validator: Callable[[str], str],
        *,
        casefold_collision_check: bool = False,
        reject_directories: bool = False,
        enforce_ratio_only_when_nonempty: bool = False,
    ) -> None:
        self._limits = limits
        self._codes = codes
        self._path_validator = path_validator
        self._casefold_collision_check = casefold_collision_check
        self._reject_directories = reject_directories
        self._enforce_ratio_only_when_nonempty = enforce_ratio_only_when_nonempty

    def validate(self, infos: list[zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
        limits = self._limits
        codes = self._codes
        if len(infos) > limits.max_entries:
            raise ValueError(codes.too_many_entries)
        paths: dict[str, zipfile.ZipInfo] = {}
        folded_paths: set[str] = set()
        expanded = 0
        for info in infos:
            # ZipInfo.filename is normalized on Windows and truncates NULs;
            # validate the original central-directory name before using it.
            path = self._path_validator(info.orig_filename)
            if path in paths:
                raise ValueError(codes.duplicate_member)
            if self._casefold_collision_check:
                folded = unicodedata.normalize("NFC", path).casefold()
                if folded in folded_paths:
                    raise ValueError(codes.duplicate_member)
                folded_paths.add(folded)
            mode = (info.external_attr >> 16) & 0xFFFF
            file_type = stat.S_IFMT(mode)
            if self._reject_directories:
                if info.is_dir() or file_type not in {0, stat.S_IFREG}:
                    raise ValueError(codes.non_regular)
            else:
                if file_type == stat.S_IFLNK:
                    raise ValueError(codes.symlink_forbidden)
                if file_type not in {0, stat.S_IFREG}:
                    raise ValueError(codes.non_regular)
            if info.flag_bits & 0x1:
                raise ValueError(codes.encrypted_forbidden)
            if info.compress_type not in SUPPORTED_COMPRESSION:
                raise ValueError(codes.compression_unsupported)
            if info.file_size < 0 or info.compress_size < 0:
                raise ValueError(codes.zip_invalid)
            if (
                codes.manifest_too_large is not None
                and limits.max_manifest_bytes is not None
                and info.filename == "manifest.json"
                and info.file_size > limits.max_manifest_bytes
            ):
                raise ValueError(codes.manifest_too_large)
            if info.file_size > limits.max_member_bytes:
                raise ValueError(codes.member_too_large)
            expanded += info.file_size
            if expanded > limits.max_expanded_bytes:
                raise ValueError(codes.expanded_too_large)
            ratio = info.file_size / max(1, info.compress_size)
            exceeds = ratio > limits.max_compression_ratio
            if exceeds and (not self._enforce_ratio_only_when_nonempty or info.file_size > 0):
                raise ValueError(codes.compression_ratio)
            paths[path] = info
        return paths


def stream_member_bytes(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    maximum: int,
    too_large_code: str,
) -> bytes:
    """Read one member fully with a hard byte ceiling (manifest-sized reads)."""
    with archive.open(info, "r") as source:
        data = source.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(too_large_code)
    return data


__all__ = (
    "CentralDirectoryCodes",
    "CentralDirectoryLimits",
    "CentralDirectoryValidator",
    "SUPPORTED_COMPRESSION",
    "ZIP_STREAM_BYTES",
    "stream_member_bytes",
)
