from __future__ import annotations

from typing import Any

from codex_image.codex_images_client import CodexImagesImageClient
from codex_image.codex_responses_client import CodexImageClient
from codex_image.providers.contracts import ExecutionPlan
from codex_image.providers.gpt_client_execution import execute_plan_through_image_client


class CodexImagesAdapter:
    def __init__(self, *, auth_state=None, auth_provider=None, transport=None, client: Any = None) -> None:
        self._auth_state = auth_state
        self._auth_provider = auth_provider
        self._transport = transport
        self._client = client

    def _client_for(self, plan: ExecutionPlan) -> Any:
        if self._client is not None:
            return self._client
        return CodexImagesImageClient(
            self._auth_state,
            auth_provider=self._auth_provider,
            transport=self._transport,
            image_model=plan.binding.remote_model_id,
        )

    def execute(self, plan: ExecutionPlan):
        client = self._client_for(plan)
        return execute_plan_through_image_client(client, plan)


class CodexResponsesAdapter:
    def __init__(self, *, auth_state=None, auth_provider=None, transport=None, client: Any = None) -> None:
        self._auth_state = auth_state
        self._auth_provider = auth_provider
        self._transport = transport
        self._client = client

    def _client_for(self, plan: ExecutionPlan) -> Any:
        if self._client is not None:
            return self._client
        return CodexImageClient(
            self._auth_state,
            auth_provider=self._auth_provider,
            transport=self._transport,
        )

    def execute(self, plan: ExecutionPlan):
        client = self._client_for(plan)
        return execute_plan_through_image_client(client, plan)


__all__ = ("CodexImagesAdapter", "CodexResponsesAdapter")
