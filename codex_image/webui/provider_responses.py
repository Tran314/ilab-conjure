"""Bounded, credential-scrubbed provider replies, separate from task projections.

Each record is one logical upstream request observation: when it was sent,
when it ended, which execution attempt and output slot issued it, and whether
its outcome is a provider reply, a definite pre-send failure, or an ambiguous
post-send loss. Unknown facts are never written as zero or fabricated: fields
stay absent unless the transport actually observed them.
"""
from __future__ import annotations

from collections import deque
import contextvars
import json
import logging
import math
import os
from pathlib import Path
import re
import stat
import time
from typing import Any
import httpx
from urllib.parse import urlsplit
from codex_image.http_connection import exception_chain, transport_failure

from codex_image.atomic_files import atomic_write_text
from .storage_utils import utc_now

SUFFIX = "provider-responses.json"
MAX_BODY_BYTES = 96 * 1024 * 1024
MAX_RECORD_BYTES = 256 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_RECORDS = 16
MAX_EVENTS = 64

_UPSTREAM_REQUEST_ID_HEADERS = (
    "x-request-id",
    "cf-ray",
    "openai-request-id",
    "openai-organization-request-id",
    "request-id",
    "x-ms-request-id",
)


def upstream_request_id(headers: Any) -> str:
    """Extract the provider-assigned request correlation id, never inventing one."""
    items = headers.items() if hasattr(headers, "items") else ()
    by_name = {str(name).strip().lower(): str(value).strip() for name, value in items}
    for name in _UPSTREAM_REQUEST_ID_HEADERS:
        value = by_name.get(name) or ""
        if value:
            return value[:160]
    return ""


# Correlation context bound by the plan executor around one output slot's
# request series. A contextvar survives the sync client hop through
# asyncio.to_thread without changing any transport signature.
EXECUTION_REQUEST_CONTEXT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "codex_image_webui_execution_request_context", default=None,
)


def current_execution_request_context() -> dict[str, Any]:
    context = EXECUTION_REQUEST_CONTEXT.get()
    if not isinstance(context, dict):
        return {}
    return {
        key: context[key]
        for key in ("attempt", "output_slot", "channel_id")
        if context.get(key) not in (None, "")
    }
_SECRET_KEYS = {
    "authorization", "proxyauthorization", "apikey", "xapikey", "xgoogapikey",
    "token", "accesstoken", "refreshtoken", "idtoken", "clientsecret",
    "password", "secret", "cookie", "setcookie",
}
_BINARY_KEYS = {"b64json", "imagedata", "imageb64", "partialimageb64", "filedata"}
_AUTH_TEXT = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:access_?token|auth|authorization|api_?key|key|signature|sig|secret|token|x-amz-signature|x-goog-signature)=)[^&#\s]+"
)
_KEY_TEXT = re.compile(
    r"(?i)\b(authorization|proxy-authorization|api[-_ ]?key|x-goog-api-key|x-api-key|access_token|refresh_token|password|secret)\s*[:=]\s*[^\s,;]+"
)
_URL_USERINFO = re.compile(r"(https?://)[^/\s@]+@", re.IGNORECASE)


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _scrub(value: Any, secrets: tuple[str, ...] = ()) -> Any:
    remaining = 8000

    def text(value: str) -> str:
        # Redact before truncating, including credentials echoed in error messages.
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        value = _AUTH_TEXT.sub(r"\1 [redacted]", value)
        value = _QUERY_SECRET.sub(r"\1[redacted]", value)
        value = _KEY_TEXT.sub(r"\1=[redacted]", value)
        value = _URL_USERINFO.sub(r"\1[redacted]@", value)
        if len(value) > 16384:
            return value[:16384] + "\n[omitted: text limit]"
        return value

    def visit(value: Any, depth: int = 0, parent: str = "") -> Any:
        nonlocal remaining
        remaining -= 1
        if depth > 24 or remaining < 0:
            return "[omitted: structure limit]"
        if isinstance(value, dict):
            result = {}
            for name, item in value.items():
                if remaining <= 0:
                    result["_omitted"] = "structure limit"
                    break
                normalized = _key(name)
                if normalized in _SECRET_KEYS:
                    item = "[redacted: credential]"
                elif (
                    normalized in _BINARY_KEYS
                    or (normalized == "data" and parent in {"inlinedata", "audio"})
                    or (normalized == "result" and value.get("type") == "image_generation_call")
                ):
                    item = "[omitted: binary data]"
                result[text(name)] = visit(item, depth + 1, normalized)
            return result
        if isinstance(value, list):
            result = []
            for item in value:
                if remaining <= 0:
                    result.append("[omitted: structure limit]")
                    break
                result.append(visit(item, depth + 1, parent))
            return result
        if isinstance(value, str):
            if value.startswith("data:") or (
                len(value) >= 512 and re.fullmatch(r"[A-Za-z0-9+/=]+", value)
            ):
                return "[omitted: binary data]"
            return text(value)
        if isinstance(value, float) and not math.isfinite(value):
            return "[omitted: non-finite number]"
        return value

    return visit(value)


def _observe_secret_values(request: dict[str, Any]) -> tuple[str, ...]:
    secrets: set[str] = set()
    for name, value in (request.get("headers") or {}).items():
        if _key(str(name)) in _SECRET_KEYS and value:
            raw = str(value).strip()
            secrets.add(raw)
            if raw.lower().startswith(("bearer ", "basic ")):
                secrets.add(raw.split(" ", 1)[1].strip())
    return tuple(sorted(secrets, key=len, reverse=True))


def _observation_base(
    request: dict[str, Any],
    *,
    sent_at: str | None,
    ended_at: str | None,
    duration_seconds: float | None,
) -> dict[str, Any]:
    secret_values = _observe_secret_values(request)
    url = urlsplit(str(request.get("url") or ""))
    record: dict[str, Any] = {
        "method": str(request.get("method") or ""),
        "endpoint": _scrub(f"{url.scheme}://{url.hostname or ''}{url.path}", secret_values),
        "received_at": ended_at or utc_now(),
    }
    if sent_at:
        record["sent_at"] = sent_at
    if duration_seconds is not None and duration_seconds >= 0:
        record["duration_seconds"] = round(duration_seconds, 3)
    return record


def request_error_record(
    exc: BaseException,
    request: dict[str, Any],
    *,
    sent_at: str | None,
    ended_at: str | None,
    duration_seconds: float | None,
    correlation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a request that produced no provider reply, distinguishing evidence.

    ``not_sent`` means the connection failed before the request bytes were
    written (definite, replay-safe); ``unknown`` means the transport lost the
    request after bytes may have been sent or while the reply was read.
    Exception types are kept, message text is dropped: even scrubbed text can
    echo prompt fragments or proxy internals.
    """
    record = _observation_base(
        request, sent_at=sent_at, ended_at=ended_at, duration_seconds=duration_seconds,
    )
    chain_types = []
    pending, seen = [exc], set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        chain_types.append(type(current).__name__)
        for nested in (
            getattr(current, "reason", None),
            getattr(current, "__cause__", None),
            getattr(current, "__context__", None),
        ):
            if isinstance(nested, BaseException):
                pending.append(nested)
    failure = transport_failure(exc)
    # not_sent only when the bytes provably never left: a connect-phase failure
    # (TCP/TLS never established). A mid-request or mid-response transport
    # error stays unknown — the provider may have accepted the generation.
    transport_cause = next(
        (item for item in exception_chain(exc) if isinstance(item, httpx.TransportError)),
        None,
    )
    pre_send = isinstance(transport_cause, (httpx.ConnectError, httpx.ConnectTimeout))
    record["outcome"] = "not_sent" if pre_send else "unknown"
    record["error"] = {"types": list(dict.fromkeys(chain_types))[:8]}
    if failure is not None:
        record["error"]["transport"] = {
            key: value
            for key, value in (
                ("phase", failure.phase),
                ("hostname", failure.hostname),
                ("route", failure.route),
                ("attempts", failure.attempts),
            )
            if value not in ("", None)
        }
    if correlation:
        record.update(correlation)
    return record


def response_record(
    response: Any,
    request: dict[str, Any],
    *,
    sent_at: str | None = None,
    ended_at: str | None = None,
    duration_seconds: float | None = None,
    correlation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    secret_values = _observe_secret_values(request)
    record: dict[str, Any] = _observation_base(
        request, sent_at=sent_at, ended_at=ended_at, duration_seconds=duration_seconds,
    )
    record["status"] = response.status
    record["outcome"] = "responded"
    if correlation:
        record.update(correlation)
    request_id = upstream_request_id(response.headers)
    if request_id:
        record["upstream_request_id"] = _scrub(request_id, secret_values)
    body = response.body
    if len(body) > MAX_BODY_BYTES:
        record.update(kind="unavailable", omitted="response exceeds capture limit")
        return record
    content_type = next((str(v) for k, v in response.headers.items() if k.lower() == "content-type"), "")
    if "text/event-stream" in content_type or body.lstrip().startswith((b"data:", b"event:")):
        events: deque[Any] = deque(maxlen=MAX_EVENTS)
        count = 0
        invalid = 0
        # SSE permits multiple data lines per event and CRLF line endings.
        data: list[bytes] = []
        for line in [*body.splitlines(), b""]:
            if line.startswith(b"data:"):
                data.append(line[5:].lstrip(b" "))
            elif not line and data:
                payload = b"\n".join(data)
                data.clear()
                if payload.strip() == b"[DONE]":
                    continue
                try:
                    parsed = [json.loads(payload)]
                except (ValueError, UnicodeError, RecursionError):
                    # Some compatible providers omit blank event separators,
                    # which the generation parser also accepts line by line.
                    parsed = []
                    for item in payload.splitlines():
                        if item.strip() == b"[DONE]":
                            continue
                        try:
                            parsed.append(json.loads(item))
                        except (ValueError, UnicodeError, RecursionError):
                            invalid += 1
                for event in parsed:
                    count += 1
                    events.append(_scrub(event, secret_values))
        record.update(kind="sse", events=list(events), omitted_events=max(0, count - MAX_EVENTS), invalid_events=invalid)
    else:
        try:
            record.update(kind="json", body=_scrub(json.loads(body), secret_values))
        except (ValueError, UnicodeError, RecursionError):
            record.update(kind="unavailable", omitted="response is not valid JSON or SSE")
    if len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > MAX_RECORD_BYTES:
        record.pop("body", None)
        record.pop("events", None)
        record.update(kind="unavailable", omitted="decoded response exceeds capture limit")
    return record


def _checked_path(storage: Any, task_id: str) -> Path:
    storage._assert_source_data_trust_binding()
    path = storage._source_data_path(task_id, SUFFIX)
    root = storage.source_data_root.resolve(strict=True)
    relative = path.relative_to(storage.source_data_root)
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise OSError("provider_response_path_invalid")
    if not path.parent.resolve(strict=False).is_relative_to(root):
        raise OSError("provider_response_path_invalid")
    return path


def read_provider_responses(storage: Any, task_id: str) -> dict[str, Any]:
    path = _checked_path(storage, task_id)
    try:
        expected = path.lstat()
    except FileNotFoundError:
        return {"version": 1, "records": [], "omitted_records": 0}
    if not stat.S_ISREG(expected.st_mode) or expected.st_size > MAX_FILE_BYTES:
        raise OSError("provider_response_file_invalid")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as source:
        actual = os.fstat(source.fileno())
        if not stat.S_ISREG(actual.st_mode) or (expected.st_dev, expected.st_ino) != (actual.st_dev, actual.st_ino):
            raise OSError("provider_response_file_changed")
        raw = source.read(MAX_FILE_BYTES + 1)
    _checked_path(storage, task_id)
    if len(raw) > MAX_FILE_BYTES:
        raise OSError("provider_response_file_invalid")
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("version") != 1 or not isinstance(result.get("records"), list):
        raise ValueError("provider_response_file_invalid")
    return result


def append_provider_response(storage: Any, task_id: str, record: dict[str, Any]) -> None:
    with storage._task_write_lock(task_id):
        # An in-flight reply must not resurrect a deleted task.
        if not storage.metadata_path(task_id).is_file():
            return
        path = _checked_path(storage, task_id)
        result = read_provider_responses(storage, task_id)
        result["records"].append(record)
        while True:
            encoded = json.dumps(result, ensure_ascii=False, indent=2)
            if len(result["records"]) <= MAX_RECORDS and len(encoded.encode("utf-8")) <= MAX_FILE_BYTES:
                break
            result["records"].pop(0)
            result["omitted_records"] = int(result.get("omitted_records", 0)) + 1
        atomic_write_text(path, encoded, mode=0o600)


class RecordingTransport:
    """Keep transport behavior intact and capture the task's upstream replies."""

    _REQUEST_METHODS = frozenset({
        "request", "request_bounded", "request_same_origin_redirects",
        "request_same_origin_redirects_bounded",
    })

    def __init__(self, transport: Any, storage: Any, task_id: str) -> None:
        self._transport = transport
        self._storage = storage
        self._task_id = task_id
        self.post_attempted = False

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._transport, name)
        if name not in self._REQUEST_METHODS or not callable(method):
            return method

        def request(**kwargs: Any) -> Any:
            if str(kwargs.get("method") or "").upper() == "POST":
                self.post_attempted = True
            started_monotonic = time.monotonic()
            sent_at = utc_now()
            correlation = current_execution_request_context()
            try:
                response = method(**kwargs)
            except Exception as exc:
                ended_at = utc_now()
                try:
                    append_provider_response(self._storage, self._task_id, request_error_record(
                        exc, kwargs,
                        sent_at=sent_at,
                        ended_at=ended_at,
                        duration_seconds=time.monotonic() - started_monotonic,
                        correlation=correlation,
                    ))
                except Exception as capture_exc:
                    # Diagnostics must never fail or replay a paid generation request.
                    logging.getLogger(__name__).warning("Provider error capture unavailable (%s)", type(capture_exc).__name__)
                raise
            ended_at = utc_now()
            try:
                append_provider_response(self._storage, self._task_id, response_record(
                    response, kwargs,
                    sent_at=sent_at,
                    ended_at=ended_at,
                    duration_seconds=time.monotonic() - started_monotonic,
                    correlation=correlation,
                ))
            except Exception as exc:
                # Diagnostics must never fail or replay a paid generation request.
                logging.getLogger(__name__).warning("Provider reply capture unavailable (%s)", type(exc).__name__)
            return response

        return request
