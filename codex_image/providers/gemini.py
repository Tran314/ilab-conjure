from __future__ import annotations

import json
import time
from concurrent.futures import CancelledError
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

from codex_image.client_types import OPENAI_COMPATIBLE_USER_AGENT
from codex_image.generation.errors import (
    GenerationProviderError,
    provider_error,
    sanitize_generation_error_text,
    upstream_message_from_body,
)
from codex_image.generation.types import GeneratedAsset, GenerationResult
from codex_image.generation.partial_results import PartialGenerationError
from codex_image.providers.auth import auth_scheme_for_protocol
from codex_image.providers.contracts import ExecutionPlan
from codex_image.providers.error_diagnostics import (
    plan_error_values,
    provider_http_error,
    provider_transport_error,
    response_diagnostics,
)
from codex_image.providers.result_assets import (
    AssetLoadError,
    LoadedAsset,
    download_asset_url,
    load_response_asset,
)


def _field(value: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in value:
            return value[name]
    return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _grounding_entry(value: Any) -> dict[str, Any] | None:
    metadata = _mapping(value)
    if not metadata:
        return None
    search_entry = _mapping(_field(metadata, "searchEntryPoint", "search_entry_point"))
    rendered_content = _field(search_entry, "renderedContent", "rendered_content")
    sources: list[dict[str, str]] = []
    chunks = _field(metadata, "groundingChunks", "grounding_chunks")
    if isinstance(chunks, list):
        for chunk in chunks:
            chunk_value = _mapping(chunk)
            image = _mapping(_field(chunk_value, "image"))
            web = _mapping(_field(chunk_value, "web"))
            source = image or web
            if not source:
                continue
            page_uri = _field(source, "uri", "pageUri", "page_uri")
            image_uri = _field(source, "imageUri", "image_uri")
            title = _field(source, "title")
            normalized = {
                key: str(item)
                for key, item in (
                    ("page_uri", page_uri),
                    ("image_uri", image_uri),
                    ("title", title),
                )
                if item
            }
            if normalized:
                sources.append(normalized)
    entry: dict[str, Any] = {}
    if isinstance(rendered_content, str) and rendered_content.strip():
        entry["rendered_content"] = rendered_content
    if sources:
        entry["sources"] = sources
    return entry or None


def parse_gemini_generate_content_response(
    body: bytes,
    *,
    provider_id: str,
    canonical_model_id: str,
    protocol_profile: str,
    url_loader: Callable[[str], LoadedAsset | bytes] | None = None,
    upstream_status: int | None = None,
    upstream_request_id: str | None = None,
    sensitive_values: tuple[str, ...] = (),
    prompt_values: tuple[str, ...] = (),
) -> GenerationResult:
    def failure_message(*, structured_only: bool) -> str | None:
        return upstream_message_from_body(
            body,
            sensitive_values=sensitive_values,
            prompt_values=prompt_values,
            limit=300,
            structured_only=structured_only,
        )

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise provider_error(
            "upstream_error",
            provider_id=provider_id,
            canonical_model_id=canonical_model_id,
            protocol_profile=protocol_profile,
            retryable=False,
            upstream_status=upstream_status,
            upstream_request_id=upstream_request_id,
            upstream_message=failure_message(structured_only=False),
        ) from exc

    assets: list[GeneratedAsset] = []
    outcomes: list[GeneratedAsset | Exception] = []
    completed_at: list[float] = []

    def append_asset(item: dict[str, Any]) -> None:
        try:
            loaded = load_response_asset(item, url_loader=url_loader)
        except CancelledError as exc:
            if assets:
                raise PartialGenerationError(GenerationResult(
                    assets=tuple(assets), asset_outcomes=tuple(outcomes), text_parts=tuple(text_parts),
                    usage=dict(_mapping(_field(payload, "usageMetadata", "usage_metadata"))),
                ), tuple(completed_at)) from exc
            raise
        except Exception as exc:
            failure = AssetLoadError("generated asset could not be loaded")
            failure.__cause__ = exc
            outcomes.append(failure)
            completed_at.append(time.monotonic())
            return
        asset = GeneratedAsset(image_bytes=loaded.image_bytes, mime_type=loaded.mime_type,
                               width=loaded.width, height=loaded.height)
        assets.append(asset)
        outcomes.append(asset)
        completed_at.append(time.monotonic())

    text_parts: list[str] = []
    grounding: list[dict[str, Any]] = []
    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    if isinstance(candidates, list):
        for candidate in candidates:
            candidate_value = _mapping(candidate)
            content = _mapping(_field(candidate_value, "content"))
            parts = _field(content, "parts")
            if isinstance(parts, list):
                for part in parts:
                    part_value = _mapping(part)
                    text = _field(part_value, "text")
                    if isinstance(text, str) and text:
                        text_parts.append(text)
                    if _field(part_value, "thought") is True:
                        continue
                    inline_data = _mapping(_field(part_value, "inlineData", "inline_data"))
                    encoded = _field(inline_data, "data")
                    mime_type = str(
                        _field(inline_data, "mimeType", "mime_type") or "image/png"
                    )
                    has_inline_image = ("inlineData" in part_value or "inline_data" in part_value)
                    if has_inline_image and mime_type.lower().startswith("image/"):
                        append_asset({"b64_json": encoded, "mime_type": mime_type})
                    file_data = _mapping(_field(part_value, "fileData", "file_data"))
                    file_uri = _field(file_data, "fileUri", "file_uri", "uri", "url")
                    file_mime_type = str(
                        _field(file_data, "mimeType", "mime_type") or ""
                    )
                    if not ("fileData" in part_value or "file_data" in part_value):
                        continue
                    if not file_mime_type or file_mime_type.lower().startswith("image/"):
                        append_asset({"url": str(file_uri or ""), "mime_type": file_mime_type})
            item = _grounding_entry(
                _field(candidate_value, "groundingMetadata", "grounding_metadata")
            )
            if item:
                grounding.append(item)

    if not assets and outcomes:
        cause = outcomes[0]
        detail = cause.__cause__ if getattr(cause, "__cause__", None) is not None else cause
        raise provider_error(
            "asset_download_failed", provider_id=provider_id,
            canonical_model_id=canonical_model_id, protocol_profile=protocol_profile,
            retryable=False,
            upstream_status=upstream_status,
            upstream_request_id=upstream_request_id,
            upstream_message=sanitize_generation_error_text(
                detail,
                sensitive_values=sensitive_values,
                prompt_values=prompt_values,
                limit=300,
            ) or None,
        ) from outcomes[0]
    if not assets:
        upstream_detail = failure_message(structured_only=True)
        # finishReason=STOP is the normal terminal state and explains nothing
        # about a missing image; the candidate's own text is the diagnostic.
        non_diagnostic = upstream_detail is None or upstream_detail.replace(" ", "") == "finishReason=STOP"
        if non_diagnostic and text_parts:
            # Text-only responses (refusals, model explanations) carry their only
            # diagnostic in the candidate text; surface it instead of a bare error.
            upstream_detail = sanitize_generation_error_text(
                text_parts[0],
                sensitive_values=sensitive_values,
                prompt_values=prompt_values,
                limit=300,
            ) or None
        if not upstream_detail:
            # An empty successful response still needs a distinguishable detail so
            # the failure is not a bare "The provider request failed.".
            upstream_detail = "upstream returned no image content"
        raise provider_error(
            "upstream_error",
            provider_id=provider_id,
            canonical_model_id=canonical_model_id,
            protocol_profile=protocol_profile,
            retryable=False,
            upstream_status=upstream_status,
            upstream_request_id=upstream_request_id,
            upstream_message=upstream_detail,
        )

    usage = _mapping(_field(payload, "usageMetadata", "usage_metadata"))
    provider_metadata: dict[str, Any] = {}
    if grounding:
        provider_metadata["grounding"] = grounding
    model_version = _field(payload, "modelVersion", "model_version")
    if model_version:
        provider_metadata["model_version"] = str(model_version)
    return GenerationResult(
        assets=tuple(assets),
        text_parts=tuple(text_parts),
        usage=dict(usage),
        provider_metadata=provider_metadata,
        asset_outcomes=tuple(outcomes),
    )


def _http_error(plan: ExecutionPlan, response: Any) -> GenerationProviderError:
    status = int(response.status)
    if status in {400, 422}:
        code, public_status = "invalid_parameters", 400
    elif status in {401, 403}:
        code, public_status = "authentication_failed", 502
    elif status == 429:
        code, public_status = "rate_limited", 503
    else:
        code, public_status = "upstream_error", 502
    return provider_http_error(
        plan,
        code,
        status_code=public_status,
        # generateContent is synchronous: a definitive status (including 404 for
        # unknown models) means the request was rejected, never accepted.
        retryable=False if status >= 500 or status == 404 or code == "invalid_parameters" else None,
        response=response,
    )


def _transport_error(plan: ExecutionPlan, exc: Exception) -> GenerationProviderError:
    return provider_transport_error(plan, exc)


class GeminiGenerateContentAdapter:
    def __init__(self, *, transport=None, transport_factory=None) -> None:
        if transport is not None and transport_factory is not None:
            raise ValueError("pass either transport or transport_factory, not both")
        if transport is None:
            if transport_factory is None:
                raise TypeError(
                    "GeminiGenerateContentAdapter requires a transport or a transport_factory; "
                    "construct adapters through providers.registry.default_registry, the single "
                    "transport injection point"
                )
            transport = transport_factory()
        self._transport = transport

    def execute(self, plan: ExecutionPlan) -> GenerationResult:
        scheme = auth_scheme_for_protocol(plan.binding.protocol_profile)
        if scheme != "x-goog-api-key":
            raise ValueError("Gemini generateContent requires x-goog-api-key authentication")
        request = plan.protocol_request
        body = json.dumps(request.json_body or {}, separators=(",", ":")).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": OPENAI_COMPATIBLE_USER_AGENT,
            "x-goog-api-key": plan.provider.api_key,
        }
        try:
            response = self._transport.request(
                method=request.method,
                url=self._request_url(plan),
                headers=headers,
                body=body,
            )
        except GenerationProviderError:
            raise
        except Exception as exc:
            raise _transport_error(plan, exc) from exc
        if response.status < 200 or response.status >= 300:
            raise _http_error(plan, response)

        def load_url(url: str) -> LoadedAsset:
            return download_asset_url(
                url,
                transport=self._transport,
                provider_base_url=plan.provider.base_url,
                authorization=None,
            )

        sensitive_values, prompt_values = plan_error_values(plan)
        # The parser extracts a structured reason (finishReason/blockReason) from
        # the success body; do not scan the multi-megabyte image payload here.
        response_info = response_diagnostics(plan, response, include_message=False)
        return parse_gemini_generate_content_response(
            response.body,
            provider_id=plan.provider.id,
            canonical_model_id=plan.model.id,
            protocol_profile=plan.binding.protocol_profile,
            url_loader=load_url,
            upstream_status=response_info["upstream_status"],
            upstream_request_id=response_info["upstream_request_id"],
            sensitive_values=sensitive_values,
            prompt_values=prompt_values,
        )

    def _request_url(self, plan: ExecutionPlan) -> str:
        return f"{plan.provider.base_url.rstrip('/')}{plan.protocol_request.path}"


class Change2ProGeminiAdapter(GeminiGenerateContentAdapter):
    """Route a shared OpenAI ``/v1`` provider base to Change2Pro Gemini ``/v1beta``."""

    def _request_url(self, plan: ExecutionPlan) -> str:
        parsed = urlsplit(plan.provider.base_url)
        base_path = parsed.path.rstrip("/")
        if base_path.endswith("/v1") or base_path.endswith("/v1beta"):
            base_path = base_path.rsplit("/", 1)[0]
        root = urlunsplit((parsed.scheme, parsed.netloc, base_path, "", "")).rstrip("/")
        return f"{root}/v1beta{plan.protocol_request.path}"


__all__ = (
    "Change2ProGeminiAdapter",
    "GeminiGenerateContentAdapter",
    "parse_gemini_generate_content_response",
)
