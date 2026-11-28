from __future__ import annotations

from typing import Mapping

from .contracts import ParameterCodec, ProtocolAdapter


class ProviderRegistry:
    def __init__(
        self,
        *,
        protocols: Mapping[str, ProtocolAdapter],
        codecs: Mapping[str, ParameterCodec],
    ) -> None:
        self._protocols = dict(protocols)
        self._codecs = dict(codecs)

    def protocol(self, profile: str) -> ProtocolAdapter:
        try:
            return self._protocols[profile]
        except KeyError as exc:
            raise ValueError(f"Unknown protocol profile: {profile}") from exc

    def codec(self, codec_id: str) -> ParameterCodec:
        try:
            return self._codecs[codec_id]
        except KeyError as exc:
            raise ValueError(f"Unknown parameter codec: {codec_id}") from exc


def default_registry(
    *,
    codex_auth_state=None,
    codex_auth_provider=None,
    transport=None,
    transport_factory=None,
) -> ProviderRegistry:
    """Build the default registry with one transport injection point.

    ``transport_factory`` is the single construction path every adapter uses
    for its transport, so the caller controls type, timeouts, and cancellation
    semantics (``httpx_transport`` scopes) uniformly. ``transport`` is sugar
    for a factory returning that one already-built instance. With neither
    given, construction falls back to ``UrllibTransport``.
    """
    if transport is not None and transport_factory is not None:
        raise ValueError("pass either transport or transport_factory, not both")
    if transport_factory is None:
        if transport is not None:
            transport_factory = lambda: transport  # noqa: E731 — one frozen instance
        else:
            from codex_image.http import UrllibTransport

            transport_factory = UrllibTransport
    # One injection point: every adapter transport is constructed here through
    # the injected factory; adapters never construct their own.
    transport_instance = transport_factory()
    from .codex import CodexImagesAdapter, CodexResponsesAdapter
    from .codecs import (
        GeminiGenerateContentImageCodec,
        GeminiGenerateContentImageConfigCodec,
        GeminiOpenAIImagesCodec,
        GeminiOpenRouterImagesCodec,
        GeminiT8ImagesCodec,
        GptCodexImagesCodec,
        GptCodexResponsesCodec,
        GptOpenAIImagesCodec,
        GptOpenAIResponsesCodec,
    )
    from .gemini import Change2ProGeminiAdapter, GeminiGenerateContentAdapter
    from .openai import OpenAIImagesAdapter, OpenAIResponsesAdapter
    from .t8 import T8ImagesAdapter

    return ProviderRegistry(
        protocols={
            "codex_images": CodexImagesAdapter(
                auth_state=codex_auth_state,
                auth_provider=codex_auth_provider,
                transport=transport_instance,
            ),
            "codex_responses": CodexResponsesAdapter(
                auth_state=codex_auth_state,
                auth_provider=codex_auth_provider,
                transport=transport_instance,
            ),
            "openai_images": OpenAIImagesAdapter(transport=transport_instance),
            "openai_responses": OpenAIResponsesAdapter(transport=transport_instance),
            "gemini_generate_content": GeminiGenerateContentAdapter(transport=transport_instance),
            "gemini_change2pro_generate_content": Change2ProGeminiAdapter(transport=transport_instance),
            "t8_images": T8ImagesAdapter(transport=transport_instance),
            "openrouter_images": OpenAIImagesAdapter(transport=transport_instance),
        },
        codecs={
            "gpt_codex_images": GptCodexImagesCodec(),
            "gpt_codex_responses": GptCodexResponsesCodec(),
            "gpt_openai_images": GptOpenAIImagesCodec(),
            "gpt_openai_responses": GptOpenAIResponsesCodec(),
            "gemini_generate_content_image": GeminiGenerateContentImageCodec(),
            "gemini_generate_content_image_config": GeminiGenerateContentImageConfigCodec(),
            "gemini_openai_images": GeminiOpenAIImagesCodec(),
            "gemini_t8_images": GeminiT8ImagesCodec(),
            "gemini_openrouter_images": GeminiOpenRouterImagesCodec(),
        },
    )


__all__ = ("ProviderRegistry", "default_registry")
