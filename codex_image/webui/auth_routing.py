from __future__ import annotations

import json
from typing import Any

from codex_image.auth import load_auth_state
from codex_image.client import CodexImageClient, CodexImagesImageClient, OpenAIImagesImageClient, OpenAIResponsesImageClient

from .api_transport_constants import (
    API_MODES,
    DEFAULT_API_IMAGES_CONCURRENCY,
    DEFAULT_API_MODE,
    MAX_API_IMAGES_CONCURRENCY,
    MIN_API_IMAGES_CONCURRENCY,
    normalize_api_images_concurrency,
    normalize_api_mode,
)
from .queue import QueueChannel
from .schemas import DEFAULT_WEBUI_API_SETTINGS_PATH
from .provider_settings import ApiSettings
from .startup_auth import AUTH_SOURCES, detect_startup_auth_source
from .storage import TaskStorage
from .task_metadata_schema import TaskMetadata

from codex_image.webui.task_outputs import apply_api_images_concurrency_metadata

CODEX_MODES = {"images", "responses"}
DEFAULT_CODEX_MODE = "images"
DEFAULT_API_PROVIDER_ID = "default"
BACKEND_CODEX_IMAGES = "codex_images"
BACKEND_CODEX_RESPONSES = "codex_responses"
BACKEND_OPENAI_RESPONSES = "openai_responses"
BACKEND_OPENAI_IMAGES = "openai_images"

def normalize_codex_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in CODEX_MODES else DEFAULT_CODEX_MODE


def api_client_from_settings(
    settings: dict[str, Any],
    *,
    api_mode: str | None = None,
    transport: Any | None = None,
) -> Any:
    mode = normalize_api_mode(api_mode or settings.get("api_mode"))
    client_class = OpenAIResponsesImageClient if mode == "responses" else OpenAIImagesImageClient
    return client_class(
        api_key=str(settings["api_key"]),
        base_url=str(settings["base_url"]),
        image_model=str(settings["image_model"]),
        transport=transport,
    )


def backend_for_api_mode(api_mode: Any) -> str:
    return BACKEND_OPENAI_RESPONSES if normalize_api_mode(api_mode) == "responses" else BACKEND_OPENAI_IMAGES


def _backend_for_codex_mode(codex_mode: Any) -> str:
    return BACKEND_CODEX_RESPONSES if normalize_codex_mode(codex_mode) == "responses" else BACKEND_CODEX_IMAGES


def codex_mode_for_task_metadata(metadata: TaskMetadata | None, api_settings: ApiSettings | None = None) -> str:
    params = metadata.get("params") if isinstance(metadata, dict) and isinstance(metadata.get("params"), dict) else {}
    if params.get("codex_mode") is not None:
        return normalize_codex_mode(params.get("codex_mode"))
    backend = str(
        (metadata or {}).get("requested_backend")
        or (metadata or {}).get("backend")
        or ""
    ).strip()
    if backend == BACKEND_CODEX_RESPONSES:
        return "responses"
    if backend == BACKEND_CODEX_IMAGES:
        return "images"
    settings_mode = api_settings.read().get("codex_mode") if api_settings is not None else DEFAULT_CODEX_MODE
    return normalize_codex_mode(settings_mode)


def _backend_for_queue_channel(
    channel: QueueChannel,
    metadata: TaskMetadata | None = None,
    *,
    api_settings: ApiSettings | None = None,
) -> str:
    if channel.auth_source == "api":
        params = metadata.get("params") if isinstance(metadata, dict) and isinstance(metadata.get("params"), dict) else {}
        if api_settings is not None:
            settings = api_settings.read()
            provider = api_settings.provider_settings(str(params.get("api_provider_id") or settings.get("active_provider_id") or ""))
            settings_mode = provider.get("api_mode")
        else:
            settings_mode = DEFAULT_API_MODE
        return backend_for_api_mode(params.get("api_mode") or settings_mode)
    return _backend_for_codex_mode(codex_mode_for_task_metadata(metadata, api_settings))


def backend_for_submit(auth_source: str, api_mode: str | None, codex_mode: str | None = None) -> str:
    return backend_for_api_mode(api_mode) if auth_source == "api" else _backend_for_codex_mode(codex_mode)


def request_api_provider_id(auth_source: str, api_provider_id: str | None, api_settings: ApiSettings) -> str | None:
    if auth_source != "api":
        return None
    settings = api_settings.read()
    provider = api_settings.provider_settings(api_provider_id or str(settings.get("active_provider_id") or ""))
    return str(provider["id"])


def request_api_provider_name(auth_source: str, api_provider_id: str | None, api_settings: ApiSettings) -> str | None:
    if auth_source != "api":
        return None
    provider = api_settings.provider_settings(api_provider_id)
    return str(provider.get("name") or provider.get("id") or "").strip() or None


def request_api_mode(auth_source: str, api_mode: str | None, api_settings: ApiSettings, api_provider_id: str | None = None) -> str | None:
    if auth_source != "api":
        return None
    if api_mode is not None and str(api_mode).strip():
        return normalize_api_mode(api_mode)
    provider = api_settings.provider_settings(api_provider_id)
    return normalize_api_mode(provider.get("api_mode"))


def request_codex_mode(auth_source: str, codex_mode: str | None, api_settings: ApiSettings) -> str | None:
    if auth_source != "codex":
        return None
    if codex_mode is not None and str(codex_mode).strip():
        return normalize_codex_mode(codex_mode)
    return normalize_codex_mode(api_settings.read().get("codex_mode"))


def request_api_images_concurrency(auth_source: str, api_settings: ApiSettings, api_provider_id: str | None = None) -> int:
    if auth_source != "api":
        return DEFAULT_API_IMAGES_CONCURRENCY
    provider = api_settings.provider_settings(api_provider_id)
    return normalize_api_images_concurrency(provider.get("images_concurrency"))


def task_metadata_uses_api(metadata: TaskMetadata) -> bool:
    params = metadata.get("params") if isinstance(metadata.get("params"), dict) else {}
    return (
        str(metadata.get("assigned_auth_source") or "") == "api"
        or bool(metadata.get("api_provider_id"))
        or bool(params.get("api_provider_id"))
    )


def apply_retry_api_provider(
    storage: TaskStorage,
    task_id: str,
    metadata: TaskMetadata,
    api_settings: ApiSettings,
    api_provider_id: str | None = None,
) -> None:
    if not task_metadata_uses_api(metadata):
        return
    # A versioned generation snapshot is the routing identity for the queued
    # task. Retrying failed outputs must not silently adopt a different relay.
    if isinstance(metadata.get("generation_snapshot"), dict):
        return
    provider_id = request_api_provider_id("api", api_provider_id, api_settings)
    provider_name = request_api_provider_name("api", provider_id, api_settings)
    api_mode = request_api_mode("api", None, api_settings, provider_id)
    params = dict(metadata.get("params") or {})
    params["api_provider_id"] = provider_id
    params["api_mode"] = api_mode
    if provider_name:
        params["api_provider_name"] = provider_name
    else:
        params.pop("api_provider_name", None)
    params["api_images_concurrency"] = request_api_images_concurrency("api", api_settings, provider_id)
    metadata["params"] = params
    metadata["requested_backend"] = backend_for_submit("api", api_mode)
    metadata["api_provider_id"] = provider_id
    if provider_name:
        metadata["api_provider_name"] = provider_name
    else:
        metadata.pop("api_provider_name", None)
    apply_api_images_concurrency_metadata(metadata, params)
    update_stored_request_api_provider(storage, task_id, params)


def update_stored_request_api_provider(storage: TaskStorage, task_id: str, params: dict[str, Any]) -> None:
    try:
        request_payload = json.loads(storage.request_path(task_id).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(request_payload, dict):
        return
    api_mode = normalize_api_mode(params.get("api_mode"))
    request_payload["webui_requested_backend"] = backend_for_api_mode(api_mode)
    request_payload["webui_api_provider_id"] = params.get("api_provider_id")
    if params.get("api_provider_name"):
        request_payload["webui_api_provider_name"] = params.get("api_provider_name")
    else:
        request_payload.pop("webui_api_provider_name", None)
    if params.get("api_images_concurrency") is not None:
        request_payload["webui_api_images_concurrency"] = normalize_api_images_concurrency(params.get("api_images_concurrency"))
    else:
        request_payload.pop("webui_api_images_concurrency", None)
    storage.write_request(task_id, request_payload)


def client_for_auth_source(
    source: str,
    *,
    api_settings: ApiSettings | None = None,
    codex_mode: str | None = None,
    transport: Any | None = None,
) -> Any:
    normalized = source if source in AUTH_SOURCES else default_auth_source()
    if normalized == "api":
        settings = (api_settings or ApiSettings(DEFAULT_WEBUI_API_SETTINGS_PATH)).read()
        provider = (api_settings or ApiSettings(DEFAULT_WEBUI_API_SETTINGS_PATH)).provider_settings(str(settings.get("active_provider_id") or ""))
        return api_client_from_settings(
            provider,
            api_mode=str(provider.get("api_mode") or DEFAULT_API_MODE),
            transport=transport,
        )
    settings = (api_settings or ApiSettings(DEFAULT_WEBUI_API_SETTINGS_PATH)).read()
    mode = normalize_codex_mode(codex_mode or settings.get("codex_mode"))
    client_class = CodexImageClient if mode == "responses" else CodexImagesImageClient
    return client_class(load_auth_state(), transport=transport)


def api_queue_channel_count(api_settings: ApiSettings | None = None) -> int:
    if api_settings is None:
        return DEFAULT_API_IMAGES_CONCURRENCY
    settings = api_settings.read()
    provider = api_settings.provider_settings(str(settings.get("active_provider_id") or ""))
    return normalize_api_images_concurrency(provider.get("images_concurrency"))


def queue_channels_for_source(source: str, *, api_settings: ApiSettings | None = None) -> list[QueueChannel]:
    if source == "api":
        if api_settings is None:
            provider_limits = [(DEFAULT_API_PROVIDER_ID, DEFAULT_API_IMAGES_CONCURRENCY)]
        else:
            provider_limits = [
                (connection.id, normalize_api_images_concurrency(connection.concurrency))
                for connection in api_settings.read_connections()
            ]
        return [
            QueueChannel(
                channel_id=f"provider:{provider_id}:{slot_index}",
                auth_source="api",
                account_id=None,
                provider_id=provider_id,
                slot_index=slot_index,
            )
            for provider_id, limit in provider_limits
            for slot_index in range(limit)
        ]
    return [QueueChannel(channel_id="codex:local", auth_source="codex", account_id=None)]


def auth_status(source: str, *, api_settings: ApiSettings | None = None) -> dict[str, Any]:
    selected = source if source in AUTH_SOURCES else default_auth_source()
    codex_available = codex_auth_available()
    api_public = (api_settings or ApiSettings(DEFAULT_WEBUI_API_SETTINGS_PATH)).public_settings()
    api_available = bool(api_public["base_url"] and api_public["api_key_set"])

    effective_source = ""
    auth_available = False
    if selected == "codex":
        effective_source = "codex" if codex_available else ""
        auth_available = codex_available
    elif selected == "api":
        effective_source = "api" if api_available else ""
        auth_available = api_available

    return {
        "selected_source": selected,
        "effective_source": effective_source,
        "auth_available": auth_available,
        "sources": {
            "codex": {
                "available": codex_available,
                "mode": api_public.get("codex_mode", DEFAULT_CODEX_MODE),
            },
            "api": {
                **api_public,
                "available": api_available,
            },
        },
    }


def codex_auth_available() -> bool:
    try:
        state = load_auth_state()
    except Exception:
        return False
    return bool(state.access_token)


def default_auth_source() -> str:
    return detect_startup_auth_source()
