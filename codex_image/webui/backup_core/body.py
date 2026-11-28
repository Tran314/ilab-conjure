"""Bounded request-body reading for backup routes.

One implementation of the content-length-bounded body read both backup route
modules need, parameterized by error-code prefix so wire-visible codes stay
byte-identical. The strictest variant of each historical copy is kept:

- the declared content-length is parsed defensively; a non-integer header is
  rejected rather than silently ignored (user-config behavior);
- empty stream pieces are skipped without counting (history behavior — no
  behavioral difference, but it is the tighter loop).
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, Request
from pydantic import ValidationError


def backup_http_error(status: int, code: str, *, include_message: bool) -> HTTPException:
    detail: dict[str, str] = {"code": code}
    if include_message:
        detail["message"] = code
    return HTTPException(status_code=status, detail=detail)


async def bounded_request_body(
    request: Request,
    maximum: int,
    *,
    too_large_code: str,
    invalid_code: str | None = None,
    include_message: bool,
    reject_declared: bool = True,
) -> bytes:
    """Read a request body with a hard byte ceiling.

    ``invalid_code`` is used when the declared content-length is not an integer;
    when None a malformed header is treated as absent (history behavior for
    chunk bodies).
    """
    if reject_declared:
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                declared_length = int(declared)
            except ValueError:
                if invalid_code is not None:
                    raise backup_http_error(422, invalid_code, include_message=include_message) from None
            else:
                if declared_length > maximum:
                    raise backup_http_error(413, too_large_code, include_message=include_message)
    body = bytearray()
    async for piece in request.stream():
        if not piece:
            continue
        if len(body) + len(piece) > maximum:
            raise backup_http_error(413, too_large_code, include_message=include_message)
        body.extend(piece)
    return bytes(body)


async def validated_json_body(
    request: Request,
    model: type,
    *,
    maximum: int,
    prefix: str,
    include_message: bool,
) -> Any:
    """Bounded-read a JSON control body and validate it against ``model``.

    Error contract per domain prefix: 413 ``<prefix>_request_too_large``,
    422 ``<prefix>_request_invalid``.
    """
    try:
        declared = request.headers.get("content-length")
        if declared is not None and int(declared) > maximum:
            raise backup_http_error(
                413, f"{prefix}_request_too_large", include_message=include_message
            )
        body = await bounded_request_body(
            request,
            maximum,
            too_large_code=f"{prefix}_request_too_large",
            invalid_code=None,
            include_message=include_message,
            reject_declared=False,
        )
        raw = json.loads(body)
        return model.model_validate(raw)
    except HTTPException:
        raise
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        raise backup_http_error(
            422, f"{prefix}_request_invalid", include_message=include_message
        ) from None


def integer_header(
    request: Request,
    name: str,
    *,
    invalid_code: str,
    include_message: bool,
) -> int:
    value = request.headers.get(name)
    try:
        number = int(value or "")
    except ValueError:
        raise backup_http_error(422, invalid_code, include_message=include_message) from None
    if number < 0:
        raise backup_http_error(422, invalid_code, include_message=include_message)
    return number


__all__ = (
    "backup_http_error",
    "bounded_request_body",
    "integer_header",
    "validated_json_body",
)
