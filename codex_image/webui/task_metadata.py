"""Re-export lattice for task metadata helpers.

The storage write contract schema lives in ``task_metadata_schema.py``
(:class:`~codex_image.webui.task_metadata_schema.TaskMetadata`). Generated-
response shaping here and in ``task_enrichment.py`` reads that same type.
"""

from __future__ import annotations

from .task_enrichment import (
    dedupe_preserve_order,
    enrich_gallery_refs,
    enrich_reference_files,
    enrich_reference_assets,
    gallery_category_response,
    gallery_item_response,
    gallery_ref_response,
    infer_gallery_refs_from_prompt,
    input_sources,
    input_urls,
    params,
    reference_asset_response,
    with_file_urls,
)
from .task_outputs import (
    accept_partial_task_successes,
    api_images_concurrency_metadata_value,
    append_output_record_state,
    apply_api_images_concurrency_metadata,
    apply_api_provider_metadata,
    complete_task,
    completed_output_records_for_accept,
    delete_unselected_task_outputs,
    downloadable_output_paths,
    fail_task,
    finalize_generated_task,
    is_non_retryable_error,
    normalize_api_images_concurrency_for_metadata,
    ordered_output_progress,
    output_file_from_url,
    output_record_filename,
    output_thumbnail_fields,
    output_url,
    partial_failure_message,
    positive_int,
    retryable_failed_output_indexes,
    safe_output_path,
    safe_nonnegative_int,
    set_task_output_selected,
    visible_completed_output_records,
    write_progress_metadata,
    write_queued_metadata,
    write_running_metadata,
)

