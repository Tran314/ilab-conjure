"""Schema for persisted task metadata — the single write contract.

Every write of ``metadata.json`` under ``source-data/tasks/<task_id>/`` funnels
through ``TaskStorage.write_metadata`` / ``mutate_metadata``. This module
defines the validated shape those writes must satisfy.

Stage 1 (governance backlog B4.1): lenient mode — unknown keys pass through
unchanged so legacy/forward-compatible fields keep persisting byte-identically.
Tightening (rejecting undeclared keys) is a follow-up batch once all writers
are migrated; see ``docs/architecture/governance-backlog.md``.

``TaskMetadata`` subclasses ``dict``: the nine writer modules mutate metadata
incrementally (``metadata["status"] = "running"``, ``metadata.update(...)``,
``metadata.pop(...)``) and dozens of readers test ``isinstance(metadata,
dict)`` or ``json.dumps`` it directly. A dict subclass keeps all of that
byte-compatible while construction — and every ``write_metadata`` call —
validates the declared fields against the pydantic schema below.
"""

from __future__ import annotations

from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, ValidationError

__all__ = [
    "TaskMetadata",
    "TaskMetadataValidationError",
    "validate_task_metadata",
]


class TaskMetadataValidationError(ValueError):
    """Raised when a metadata write violates the declared schema."""

    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors_list = errors
        summary = "; ".join(
            f"{'.'.join(str(part) for part in error.get('loc', ()))}: {error.get('msg', '')}"
            for error in errors
        )
        super().__init__(f"task metadata validation failed: {summary}")


class _TaskMetadataFields(BaseModel):
    """Typed view over the declared metadata fields.

    All fields optional except ``task_id``: metadata is built up incrementally
    across the task lifecycle, so any single write may carry a subset. Types
    reflect what the writer modules actually persist (docs/architecture/
    state-ownership.md §1). ``extra="allow"`` is the stage-1 lenient contract:
    unknown keys pass validation and persist unchanged. Collection and
    enrichment fields are typed ``Any`` in stage 1 because readers degrade
    gracefully on corrupt legacy shapes (tests pin this); scalar identity,
    lifecycle, and core dict payloads validate strictly. Stage 2 tightens the
    collection fields and flips extra to forbid.
    """

    model_config = ConfigDict(extra="allow", strict=True)

    task_id: str

    # Lifecycle timestamps (ISO-8601 strings as persisted)
    created_at: str | None = None
    updated_at: str | None = None
    viewed_at: str | None = None
    queued_at: str | None = None
    started_at: str | None = None
    attempt_started_at: str | None = None
    completed_at: str | None = None
    terminal_at: str | None = None
    archived_at: str | None = None
    retry_requested_at: str | None = None
    partial_failure_cleared_at: str | None = None
    outputs_pruned_at: str | None = None

    # Identity / status
    mode: str | None = None
    status: str | None = None
    backend: str | None = None
    requested_backend: str | None = None

    # Prompt and generation inputs
    prompt: str | None = None
    prompt_for_model: str | None = None
    execution_model_prompt: str | None = None
    execution_prompt: str | None = None
    execution_instructions: str | None = None
    prompt_locale: str | None = None
    prompt_constraints: Any = None
    prompt_image_mentions: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    generation_snapshot: dict[str, Any] | None = None
    request: dict[str, Any] | None = None

    # Input references
    input_files: Any = None
    mask_file: str | None = None
    markup_file: str | None = None
    input_urls: Any = None
    input_thumbnail_urls: Any = None
    input_sources: Any = None
    gallery_refs: Any = None
    reference_assets: Any = None
    reference_files: Any = None
    reference_file_count: int | None = None
    reference_image_order: Any = None

    # Batch orchestration grouping (cartesian batch submissions)
    batch_id: str | None = None
    batch_index: int | None = None
    batch_size: int | None = None

    # Output records
    generated_count: int | None = None
    failed_count: int | None = None
    total_count: int | None = None
    original_total_count: int | None = None
    cleared_failed_count: int | None = None
    pruned_output_count: int | None = None
    output_file: str | None = None
    output_files: Any = None
    output_url: str | None = None
    output_urls: Any = None
    thumbnail_urls: Any = None
    outputs: Any = None
    output_size: str | None = None
    output_sizes: Any = None
    output_format: str | None = None
    output_formats: Any = None
    quality: str | None = None
    qualities: Any = None
    background: str | None = None
    backgrounds: Any = None
    revised_prompt: str | None = None
    revised_prompts: Any = None
    usage: dict[str, Any] | None = None
    usages: Any = None
    tool_usage: dict[str, Any] | None = None
    tool_usages: Any = None
    selected_output_indexes: Any = None
    deleted_output_indexes: Any = None

    # Error / retry state
    execution_count: int | None = None
    error: str | None = None
    last_error: str | None = None
    generation_error: dict[str, Any] | None = None
    attempts: int | None = None
    max_attempts: int | None = None
    retrying_failed_slots: Any = None
    retry_failed_slots: Any = None

    # Cancellation state
    cancel_requested: bool | None = None
    cancel_requested_at: str | None = None
    cancelled_at: str | None = None

    # Queue assignment / runtime bookkeeping
    assigned_auth_source: str | None = None
    assigned_account_id: str | None = None
    network_egress: dict[str, Any] | None = None
    provider_task: dict[str, Any] | None = None

    # API-provider bookkeeping
    api_provider_id: str | None = None
    api_provider_name: str | None = None
    api_images_concurrency: int | None = None


def validate_task_metadata(payload: Mapping[str, Any]) -> None:
    """Validate *payload* against the declared schema.

    Raises :class:`TaskMetadataValidationError` on any violation. Unknown keys
    pass validation — they persist unchanged in lenient stage 1.
    """
    try:
        _TaskMetadataFields.model_validate(dict(payload))
    except ValidationError as exc:
        raise TaskMetadataValidationError(exc.errors()) from exc


class TaskMetadata(dict):
    """Validated task metadata mapping — the storage write contract type.

    Behaves exactly like the plain dict writers used before (same keys, same
    values, same JSON serialization), so incremental mutation across the task
    lifecycle and ``isinstance(metadata, dict)`` reader checks are unchanged.
    The difference is the contract: construction validates the payload, and
    ``TaskStorage.write_metadata`` re-validates after its own mutations before
    persisting.
    """

    def __init__(self, data: Mapping[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(data or {}, **kwargs)
        validate_task_metadata(self)

