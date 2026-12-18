"""Shared upstream diagnostics for every provider adapter error path.

Every adapter raises ``GenerationProviderError`` with the upstream HTTP status,
request id and a short sanitized upstream message so a failed task never shows
a bare "The provider request failed." without correlation data.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from codex_image.client_types import collect_responses_file_data_values
from codex_image.generation.errors import (
    GenerationProviderError,
    provider_error,
    provider_error_from_exception,
    sanitize_generation_error_text,
    upstream_message_from_body,
    upstream_request_id_from_headers,
)
from codex_image.providers.contracts import ExecutionPlan


def plan_error_values(plan: ExecutionPlan) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Credential, reference-content and prompt values that must never reach a message."""
    prompt = str(plan.command.prompt or "")
    # Short prompts are substrings of model names and error codes; redacting
    # them corrupts the diagnostic without protecting anything meaningful.
    prompt_values = (prompt,) if len(prompt.strip()) >= 8 else ()
    reference_values = [
        str(value)
        for value in (
            plan.command.mask_image,
            plan.command.markup_image,
            *(image.data_url for image in plan.command.image_inputs),
            *(file.file_data for file in plan.command.reference_files),
        )
        if value
    ]
    sensitive_values = [plan.provider.api_key]
    for reference_value in reference_values:
        # ``file_data`` lets the shared redactor expand a data URL into its
        # base64 payload and decoded text, so an upstream echo of either form
        # never persists reference contents or credentials in task metadata.
        sensitive_values.extend(
            collect_responses_file_data_values({"file_data": reference_value})
        )
    sensitive_values = [value for value in sensitive_values if value]
    return tuple(dict.fromkeys(sensitive_values)), prompt_values


def response_diagnostics(
    plan: ExecutionPlan, response: Any, *, include_message: bool = True
) -> dict[str, Any]:
    sensitive_values, prompt_values = plan_error_values(plan)
    status = int(response.status)
    return {
        "upstream_status": status,
        "upstream_request_id": upstream_request_id_from_headers(
            response.headers,
            sensitive_values=sensitive_values,
            prompt_values=prompt_values,
        ),
        "upstream_message": (
            upstream_message_from_body(
                response.body,
                sensitive_values=sensitive_values,
                prompt_values=prompt_values,
                limit=300,
                structured_only=True,
            )
            if include_message
            else None
        ),
    }


def provider_http_error(
    plan: ExecutionPlan,
    code: str,
    *,
    status_code: int,
    retryable: bool | None,
    response: Any,
) -> GenerationProviderError:
    return provider_error(
        code,
        provider_id=plan.provider.id,
        canonical_model_id=plan.model.id,
        protocol_profile=plan.binding.protocol_profile,
        status_code=status_code,
        retryable=retryable,
        **response_diagnostics(plan, response),
    )


def provider_transport_error(
    plan: ExecutionPlan,
    exc: BaseException,
) -> GenerationProviderError:
    sensitive_values, prompt_values = plan_error_values(plan)
    error = provider_error_from_exception(
        exc,
        provider_id=plan.provider.id,
        canonical_model_id=plan.model.id,
        protocol_profile=plan.binding.protocol_profile,
        sensitive_values=sensitive_values,
        prompt_values=prompt_values,
    )
    detail_text = sanitize_generation_error_text(
        exc,
        sensitive_values=sensitive_values,
        prompt_values=prompt_values,
        limit=300,
    )
    # provider_error_from_exception already annotates transport diagnostics;
    # appending the same text again would duplicate the Detail suffix.
    if not detail_text or detail_text in error.detail.message:
        return error
    return GenerationProviderError(
        replace(error.detail, message=f"{error.detail.message} Detail: {detail_text}"),
        status_code=error.status_code,
    )


__all__ = (
    "plan_error_values",
    "provider_http_error",
    "provider_transport_error",
    "response_diagnostics",
)
