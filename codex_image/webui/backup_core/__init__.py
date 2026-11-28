"""Domain-independent backup infrastructure shared by the history-backup and
user-config-backup domain layers.

Error-code discipline: every primitive here raises ``ValueError`` carrying the
domain-supplied error code. Domains pass their externally contracted codes in
as parameters (or code sets on the state machines), so wire-visible codes stay
byte-identical while the machinery is written once. No core module contains a
domain error-prefix literal — enforced by tests/test_backup_core_contract.py.
"""

from .body import (
    backup_http_error,
    bounded_request_body,
    integer_header,
    validated_json_body,
)
from .jobs import preflight_capacity
from .paths import (
    SAFE_ARCHIVE_ID_RE,
    has_control_characters,
    reject_unsafe_portable_filename,
    validated_member_path,
    validated_session_id,
    validated_upload_filename,
)
from .rollback import atomic_json_write, merge_journal_tasks
from .staging import extract_member_verified
from .timestamps import (
    file_sha256,
    fsync_directory,
    parse_timestamp,
    timestamp_now,
    timestamp_of,
)
from .upload_state import ChunkedUploadMachine, UploadCodes
from .zip_packing import pack_member_from_bytes, pack_member_from_source
from .zip_validation import (
    ZIP_STREAM_BYTES,
    CentralDirectoryCodes,
    CentralDirectoryLimits,
    CentralDirectoryValidator,
    stream_member_bytes,
)

__all__ = (
    "CentralDirectoryCodes",
    "CentralDirectoryLimits",
    "CentralDirectoryValidator",
    "ChunkedUploadMachine",
    "SAFE_ARCHIVE_ID_RE",
    "UploadCodes",
    "ZIP_STREAM_BYTES",
    "atomic_json_write",
    "backup_http_error",
    "bounded_request_body",
    "extract_member_verified",
    "file_sha256",
    "fsync_directory",
    "has_control_characters",
    "integer_header",
    "merge_journal_tasks",
    "pack_member_from_bytes",
    "pack_member_from_source",
    "parse_timestamp",
    "preflight_capacity",
    "reject_unsafe_portable_filename",
    "stream_member_bytes",
    "timestamp_now",
    "timestamp_of",
    "validated_json_body",
    "validated_member_path",
    "validated_session_id",
    "validated_upload_filename",
)
