"""Shared plan→client-kwargs execution for the four gpt image clients.

The four root-level clients (codex/openai × images/responses) are the
adapter transport for gpt-image profiles. Execution translates the frozen
plan command into the client's keyword API — one image per call; the queue
executor drives batching, retries, and slot bookkeeping. This module is the
single implementation of that translation; the codex/openai adapters
delegate to it.
"""

from __future__ import annotations

from typing import Any

from codex_image.generation.types import GeneratedAsset, GenerationResult
from codex_image.providers.contracts import ExecutionPlan
from codex_image.providers.transparency import transparency_request


def use_client_kwargs_execution(plan: ExecutionPlan) -> bool:
    """Gpt-codec plans for pre-2.6 models execute through the client keyword API.

    gpt-image-2.6 models and markup input use the codec-encoded direct
    transport instead (openai_images only).
    """
    return (
        plan.binding.parameter_codec.startswith("gpt_")
        and not plan.model.id.startswith("gpt-image-2.6-")
        and not plan.command.markup_image
    )


def execute_plan_through_image_client(client: Any, plan: ExecutionPlan) -> GenerationResult:
    command = plan.command
    params = {**command.parameters, **command.legacy_compat_parameters}
    transparency = transparency_request(command, plan.binding)
    common: dict[str, Any] = {
        "prompt": transparency.prompt,
        "main_model": command.main_model,
        "model": plan.binding.remote_model_id,
        "size": params.get("canvas.size"),
        "quality": params.get("gpt.quality"),
        "background": transparency.background,
        "output_format": params.get("output.format", "png"),
        "moderation": params.get("gpt.moderation"),
        "output_compression": params.get("gpt.output_compression"),
    }
    ephemeral_reference_files: list[Any] = []
    if plan.binding.protocol_profile.endswith("responses"):
        common["instructions"] = transparency.instructions
        common["web_search"] = bool(params.get("gpt.web_search"))
        ephemeral_reference_files = list(command.reference_files)
        common["reference_files"] = ephemeral_reference_files
    try:
        if command.operation == "edit":
            result = client.edit_image(
                **common,
                images=[image.data_url for image in command.image_inputs],
                mask_image=command.mask_image,
                input_fidelity=params.get("gpt.input_fidelity"),
            )
        else:
            result = client.generate_image(
                **common,
                reference_images=[image.data_url for image in command.image_inputs],
            )
    finally:
        ephemeral_reference_files.clear()
    return GenerationResult(
        assets=(GeneratedAsset(
            image_bytes=result.image_bytes,
            mime_type=f"image/{result.output_format or 'png'}",
            revised_prompt=result.revised_prompt,
            metadata={
                "size": result.size,
                "background": result.background,
                "quality": result.quality,
                "tool_usage": result.tool_usage,
            },
        ),),
        usage=dict(result.usage),
    )


__all__ = ("execute_plan_through_image_client", "use_client_kwargs_execution")
