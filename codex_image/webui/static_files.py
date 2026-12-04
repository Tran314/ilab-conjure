from __future__ import annotations

import gzip
import hashlib
import os
from functools import lru_cache
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, QueryParams
from starlette.responses import FileResponse, Response
from starlette.staticfiles import NotModifiedResponse, StaticFiles
from starlette.types import Scope


_VERSIONED_ASSETS = frozenset({"app.js", "batch.js", "history.js", "pwa.js", "styles.css"})
_TEXT_ASSETS = _VERSIONED_ASSETS | {"index.html", "batch.html", "history.html"}
_TEXT_TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html"}
_IMMUTABLE = "public, max-age=31536000, immutable"


@lru_cache(maxsize=len(_TEXT_ASSETS))
def _representations(path: Path, modified_ns: int, size: int) -> tuple[str, str, bytes]:
    content = path.read_bytes()
    compressed = gzip.compress(content, compresslevel=5, mtime=0)
    return hashlib.sha256(content).hexdigest(), hashlib.sha256(compressed).hexdigest(), compressed


def _encoding_quality(headers: Headers) -> tuple[float, float]:
    preferences: dict[str, float] = {}
    for line in headers.getlist("accept-encoding"):
        for item in line.lower().split(","):
            name, *params = item.split(";")
            quality = 1.0
            for param in params:
                key, _, value = param.partition("=")
                if key.strip() == "q":
                    try:
                        quality = float(value)
                    except ValueError:
                        quality = 0.0
                    break
            name = name.strip()
            if not 0.0 <= quality <= 1.0:
                quality = 0.0
            preferences[name] = max(preferences.get(name, 0.0), quality)
    wildcard = preferences.get("*")
    return (
        preferences.get("gzip", wildcard if wildcard is not None else 0.0),
        preferences.get("identity", 0.0 if wildcard == 0 else 1.0),
    )


class WebUIStaticFiles(StaticFiles):
    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        path = Path(full_path)
        if status_code == 200 and path.name in _TEXT_ASSETS:
            return FileResponse(path, stat_result=stat_result, media_type=_TEXT_TYPES[path.suffix])
        return super().file_response(full_path, stat_result, scope, status_code)

    async def _text_response(self, identity: FileResponse, path: Path, scope: Scope) -> Response:
        request_headers = Headers(scope=scope)
        gzip_quality, identity_quality = _encoding_quality(request_headers)
        if not gzip_quality and not identity_quality:
            return Response(status_code=406, headers={"Vary": "Accept-Encoding"})

        stat_result = identity.stat_result
        assert stat_result is not None  # StaticFiles already resolved and stat'ed this file.
        digest, gzip_digest, gzip_content = await run_in_threadpool(
            _representations, path, stat_result.st_mtime_ns, stat_result.st_size
        )
        response_headers = identity.headers
        response_headers["Vary"] = "Accept-Encoding"
        response_headers["ETag"] = f'"{digest}"'
        query = QueryParams(scope["query_string"])
        if path.name in _VERSIONED_ASSETS and query.getlist("v") == [digest]:
            response_headers["Cache-Control"] = _IMMUTABLE

        # Byte ranges refer to the identity bytes. If identity was excluded,
        # send the complete negotiated representation instead of a partial one.
        if gzip_quality and gzip_quality >= identity_quality and (
            "range" not in request_headers or not identity_quality
        ):
            headers = {
                "Vary": "Accept-Encoding",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(gzip_content)),
                "Last-Modified": response_headers["Last-Modified"],
                "Cache-Control": response_headers.get("Cache-Control", "no-store"),
                "ETag": f'"{gzip_digest}"',
            }
            content = b"" if scope["method"] == "HEAD" else gzip_content
            response = Response(content, headers=headers, media_type=identity.media_type)
        else:
            response = identity

        if self.is_not_modified(response.headers, request_headers):
            return NotModifiedResponse(response.headers)
        return response

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if isinstance(response, FileResponse):
            file_path = Path(response.path)
            if response.status_code == 200 and file_path.name in _TEXT_ASSETS:
                response = await self._text_response(response, file_path, scope)
            elif file_path.suffix.lower() == ".svg":
                # Windows MIME registrations can map SVG files to a non-image type.
                response.headers["Content-Type"] = "image/svg+xml"
        if "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response
