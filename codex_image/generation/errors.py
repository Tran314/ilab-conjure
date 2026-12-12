from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import re
from typing import Any, Mapping
import unicodedata

from codex_image.http_connection import exception_chain, transport_failure


class GenerationOutcomeUnknownError(RuntimeError):
    """Submission may have succeeded; automatic generation replay is unsafe."""


class GenerationTimeoutError(TimeoutError):
    """A total deadline expired after generation may already have been sent."""

    partial_result = None


_MESSAGES = {
    "authentication_failed": "Provider authentication failed.",
    "rate_limited": "The provider rate limit was reached.",
    "invalid_parameters": "The provider rejected the request parameters.",
    "operation_unsupported": "The selected provider does not support this operation.",
    "input_limit_exceeded": "The selected model accepts fewer input images.",
    "upstream_error": "The provider request failed.",
    "asset_download_failed": "A generated asset could not be downloaded.",
    "request_timeout": "The provider request timed out.",
    "upstream_gateway_timeout": "The upstream gateway timed out (HTTP 524).",
    "provider_credentials_missing": "The saved provider credentials are no longer available.",
    "provider_credentials_origin_changed": (
        "The provider address changed after this task was queued. Review the provider settings "
        "and submit the task again."
    ),
    "snapshot_manifest_incompatible": "The queued request is incompatible with the current model manifest.",
}
_ANSI_ESCAPE_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-_])")
_AUTH_VALUE_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|api[-_ ]?key|x-goog-api-key|x-api-key|token)"
    r"\s*[:=]\s*(?:bearer\s+|basic\s+)?[^\s,;]+"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[^\s,;]+")
_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)([?&](?:access_?token|auth|authorization|api_?key|key|signature|secret|token)=)[^&#\s]+"
)


def sanitize_generation_error_text(
    value: Any,
    *,
    sensitive_values: tuple[str, ...] = (),
    prompt_values: tuple[str, ...] = (),
    limit: int = 2000,
) -> str:
    text = str(value)
    for prompt in prompt_values:
        if prompt:
            text = text.replace(prompt, "<redacted prompt>")
    for secret in sensitive_values:
        if secret:
            text = text.replace(secret, "<redacted credential>")
    text = _ANSI_ESCAPE_RE.sub("", text)
    text = _AUTH_VALUE_RE.sub(lambda match: f"{match.group(1)}=<redacted credential>", text)
    text = _BEARER_RE.sub("<redacted credential>", text)
    text = _SENSITIVE_QUERY_RE.sub(r"\1<redacted credential>", text)
    text = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[: max(0, int(limit))]


def transport_failure_message(exc: BaseException) -> str | None:
    """Return the transport's redacted diagnostic when one is available."""
    failure = transport_failure(exc)
    return str(failure) if failure is not None else None


_REQUEST_ID_HEADERS = (
    "x-request-id",
    "request-id",
    "x-oneapi-request-id",
    "x-newapi-request-id",
    "x-amzn-requestid",
    "cf-ray",
)


def upstream_request_id_from_headers(
    headers: Any,
    *,
    sensitive_values: tuple[str, ...] = (),
    prompt_values: tuple[str, ...] = (),
    limit: int = 200,
) -> str | None:
    """Extract a sanitized upstream correlation id from response headers."""
    if not isinstance(headers, Mapping):
        return None
    by_name = {str(key).lower(): value for key, value in headers.items()}
    for name in _REQUEST_ID_HEADERS:
        value = str(by_name.get(name) or "").strip()
        if not value:
            continue
        safe = sanitize_generation_error_text(
            value, sensitive_values=sensitive_values, prompt_values=prompt_values, limit=limit
        )
        if safe:
            return safe
    return None


def upstream_message_from_body(
    body: Any,
    *,
    sensitive_values: tuple[str, ...] = (),
    prompt_values: tuple[str, ...] = (),
    limit: int = 300,
    structured_only: bool = False,
) -> str | None:
    """Extract a short, sanitized diagnostic from an upstream response body.

    Error envelopes are preferred over raw text. For successful HTTP responses
    that still failed locally (no image, safety block, text-only answer), the
    Gemini/OpenAI status fields are surfaced instead of dumping the payload, so
    a multi-megabyte base64 body never reaches the error message.
    """
    if body is None:
        return None
    if isinstance(body, (bytes, bytearray, memoryview)):
        raw = bytes(body)
    else:
        raw = str(body).encode("utf-8", errors="replace")
    if not raw:
        return None
    text = raw[:65536].decode("utf-8", errors="replace")
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        payload = None

    candidate: Any = None
    if isinstance(payload, Mapping):
        error = payload.get("error")
        error_map = error if isinstance(error, Mapping) else {}
        containers = [payload]
        nested = payload.get("data")
        if isinstance(nested, Mapping):
            containers.append(nested)
        for container in containers:
            container_error = container.get("error")
            container_error_map = (
                container_error if isinstance(container_error, Mapping) else {}
            )
            for value in (
                container_error_map.get("message"),
                container.get("message"),
                container.get("detail"),
                container_error if isinstance(container_error, str) else None,
                container_error_map.get("status"),
            ):
                if isinstance(value, str) and value.strip():
                    candidate = value
                    break
            if candidate is not None:
                break
        if candidate is None:
            fields: list[str] = []
            feedback = payload.get("promptFeedback")
            if isinstance(feedback, Mapping):
                block_reason = feedback.get("blockReason") or feedback.get("block_reason")
                if isinstance(block_reason, str) and block_reason.strip():
                    fields.append(f"promptFeedback.blockReason={block_reason.strip()}")
            candidates = payload.get("candidates")
            if isinstance(candidates, list):
                for item in candidates:
                    if not isinstance(item, Mapping):
                        continue
                    reason = item.get("finishReason") or item.get("finish_reason")
                    if isinstance(reason, str) and reason.strip():
                        fields.append(f"finishReason={reason.strip()}")
            if fields:
                candidate = ", ".join(dict.fromkeys(fields))
        if candidate is None and not structured_only:
            candidate = text
    else:
        # Non-JSON error bodies (gateway HTML, proxy text) still describe the
        # upstream failure; a JSON success payload does not.
        candidate = text

    if candidate is None:
        return None
    safe = sanitize_generation_error_text(
        candidate, sensitive_values=sensitive_values, prompt_values=prompt_values, limit=limit
    )
    return safe or None


def _exception_upstream_diagnostics(
    exc: BaseException,
    *,
    sensitive_values: tuple[str, ...],
    prompt_values: tuple[str, ...],
) -> dict[str, Any]:
    # Output aggregation re-raises a plain RuntimeError chained from the
    # provider's HTTP exception; the response attributes live on the cause.
    carrier = next(
        (item for item in exception_chain(exc) if getattr(item, "body", None) is not None),
        None,
    )
    if carrier is None:
        return {}
    carrier_sensitive = getattr(carrier, "sensitive_values", ())
    if carrier_sensitive:
        sensitive_values = tuple(
            dict.fromkeys((*sensitive_values, *(str(value) for value in carrier_sensitive if value)))
        )
    body = carrier.body
    diagnostics: dict[str, Any] = {}
    try:
        status = int(getattr(carrier, "status", getattr(carrier, "status_code", 0)))
    except (TypeError, ValueError):
        status = 0
    if 100 <= status <= 599 and status != 200:
        # A synthetic status 200 means the transport succeeded and the error
        # arrived inside the response stream; the stream text is the detail.
        diagnostics["upstream_status"] = status
    diagnostics["upstream_request_id"] = upstream_request_id_from_headers(
        getattr(carrier, "headers", None),
        sensitive_values=sensitive_values,
        prompt_values=prompt_values,
    )
    diagnostics["upstream_message"] = upstream_message_from_body(
        body,
        sensitive_values=sensitive_values,
        prompt_values=prompt_values,
        limit=300,
    )
    return diagnostics


@dataclass(frozen=True)
class GenerationErrorDetail:
    code: str
    message: str
    retryable: bool
    provider_id: str
    canonical_model_id: str
    protocol_profile: str
    upstream_status: int | None = None
    upstream_request_id: str | None = None
    upstream_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GenerationProviderError(RuntimeError):
    def __init__(self, detail: GenerationErrorDetail, *, status_code: int = 502) -> None:
        super().__init__(detail.message)
        self.detail = detail
        self.status_code = status_code


def provider_error(
    code: str,
    *,
    provider_id: str,
    canonical_model_id: str,
    protocol_profile: str,
    status_code: int = 502,
    retryable: bool | None = None,
    upstream_status: int | None = None,
    upstream_request_id: str | None = None,
    upstream_message: str | None = None,
) -> GenerationProviderError:
    if code not in _MESSAGES:
        code = "upstream_error"
    if retryable is None:
        retryable = code in {"rate_limited", "upstream_error", "asset_download_failed", "request_timeout"}
    message = _MESSAGES[code]
    annotations = []
    if upstream_status is not None:
        annotations.append(f"upstream HTTP {upstream_status}")
    if upstream_request_id:
        annotations.append(f"request id {upstream_request_id}")
    if annotations:
        message = f"{message.rstrip('.')} ({', '.join(annotations)})."
    if upstream_message:
        message = f"{message} Upstream detail: {upstream_message}"
    return GenerationProviderError(
        GenerationErrorDetail(
            code=code,
            message=message,
            retryable=retryable,
            provider_id=str(provider_id),
            canonical_model_id=str(canonical_model_id),
            protocol_profile=str(protocol_profile),
            upstream_status=upstream_status,
            upstream_request_id=upstream_request_id,
            upstream_message=upstream_message,
        ),
        status_code=status_code,
    )


def provider_error_from_exception(
    exc: BaseException,
    *,
    provider_id: str,
    canonical_model_id: str,
    protocol_profile: str,
    sensitive_values: tuple[str, ...] = (),
    prompt_values: tuple[str, ...] = (),
) -> GenerationProviderError:
    text = str(exc).lower()
    http_status = _explicit_http_status(exc, text)
    if http_status == 524:
        code, status = "upstream_gateway_timeout", 524
    elif isinstance(exc, TimeoutError) or "timed out" in text or "timeout" in text:
        code, status = "request_timeout", 504
    elif http_status is not None:
        if http_status in {401, 403}:
            code, status = "authentication_failed", 502
        elif http_status == 429:
            code, status = "rate_limited", 503
        elif http_status in {400, 422}:
            code, status = "invalid_parameters", 400
        else:
            code, status = "upstream_error", 502
    elif "unauthorized" in text or "authentication" in text:
        code, status = "authentication_failed", 502
    elif "rate limit" in text:
        code, status = "rate_limited", 503
    elif "invalid parameter" in text:
        code, status = "invalid_parameters", 400
    else:
        code, status = "upstream_error", 502
    return provider_error(
        code,
        provider_id=provider_id,
        canonical_model_id=canonical_model_id,
        protocol_profile=protocol_profile,
        status_code=status,
        **_exception_upstream_diagnostics(
            exc,
            sensitive_values=sensitive_values,
            prompt_values=prompt_values,
        ),
    )


def _explicit_http_status(exc: BaseException, text: str) -> int | None:
    for attribute in ("status_code", "status"):
        raw = getattr(exc, attribute, None)
        try:
            status = int(raw)
        except (TypeError, ValueError):
            continue
        if 100 <= status <= 599:
            return status
    match = re.search(
        r"\bhttp(?:\s+(?:error|status))?\s*[:=]?\s*(\d{3})\b",
        text,
        flags=re.IGNORECASE,
    )
    if match is None:
        match = re.search(
            r"\bstatus(?:\s+code)?\s*[:=]\s*(\d{3})\b",
            text,
            flags=re.IGNORECASE,
        )
    if match is None:
        return None
    status = int(match.group(1))
    return status if 100 <= status <= 599 else None


__all__ = (
    "GenerationErrorDetail",
    "GenerationProviderError",
    "provider_error",
    "provider_error_from_exception",
    "sanitize_generation_error_text",
    "upstream_message_from_body",
    "upstream_request_id_from_headers",
)
