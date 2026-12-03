"""HTTP client for the platform backend.

The CLI is a thin client over the platform's real REST API (``/api/...``).
It never reimplements business logic: every command maps to an endpoint listed
in ``backend/config/urls.py``.
"""

from __future__ import annotations

import json
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any


class PlatformError(RuntimeError):
    """A failed API call with an actionable message."""

    def __init__(self, message: str, *, status: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


def normalize_path(path: str) -> str:
    path = (path or "").strip()
    if not path:
        raise PlatformError("API 路径不能为空")
    if not path.startswith("/"):
        path = "/" + path
    if path != "/api" and not path.startswith("/api/"):
        path = "/api" + path
    return path


def _join_query(path: str, params: dict[str, Any] | None) -> str:
    if not params:
        return path
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    if not clean:
        return path
    sep = "&" if "?" in path else "?"
    return path + sep + urllib.parse.urlencode(clean, doseq=True)


def _multipart(fields: dict[str, Any] | None, files: dict[str, str] | None) -> tuple[bytes, str]:
    boundary = "----cli-anything-platform-" + uuid.uuid4().hex
    parts: list[bytes] = []
    for key, value in (fields or {}).items():
        if value is None:
            continue
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        parts.append(str(value).encode("utf-8"))
        parts.append(b"\r\n")
    for key, raw_path in (files or {}).items():
        path = Path(raw_path).expanduser()
        if not path.is_file():
            raise PlatformError(f"文件不存在：{path}")
        filename = path.name
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(
            f'Content-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'.encode()
        )
        parts.append(f"Content-Type: {ctype}\r\n\r\n".encode())
        parts.append(path.read_bytes())
        parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class PlatformClient:
    def __init__(self, base_url: str, token: str = "", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.token = (token or "").strip()
        self.timeout = timeout

    # -- internals -----------------------------------------------------
    def _url(self, path: str, params: dict[str, Any] | None = None) -> str:
        return self.base_url + _join_query(normalize_path(path), params)

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json, text/plain, */*",
                   "User-Agent": "cli-anything-platform/1.0"}
        if content_type:
            headers["Content-Type"] = content_type
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        return headers

    def _decode(self, raw: bytes, content_type: str) -> Any:
        text = raw.decode("utf-8", errors="replace")
        if not text.strip():
            return {}
        if "json" in content_type or text.lstrip().startswith(("{", "[")):
            try:
                return json.loads(text)
            except ValueError:
                return text
        return text

    def _send(self, request: urllib.request.Request, raw: bool) -> Any:
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                if raw:
                    return body
                return self._decode(body, response.headers.get("Content-Type", ""))
        except urllib.error.HTTPError as exc:
            body = exc.read()
            content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
            payload = self._decode(body, content_type)
            message = None
            if isinstance(payload, dict):
                message = payload.get("error") or payload.get("detail") or payload.get("message")
            if not message:
                message = f"HTTP {exc.code} {exc.reason}"
            if exc.code == 401:
                message += "（登录已失效：请运行 auth login，或设置 PLATFORM_TOKEN）"
            raise PlatformError(str(message), status=exc.code, payload=payload) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise PlatformError(
                f"无法连接 platform 后端 {self.base_url}（{reason}）。"
                "请先启动后端（项目根执行 sh start-dev.sh），或用 --base-url 指定地址。"
            ) from exc

    # -- public --------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        *,
        data: Any = None,
        params: dict[str, Any] | None = None,
        files: dict[str, str] | None = None,
        raw: bool = False,
    ) -> Any:
        method = method.upper()
        url = self._url(path, params)
        body: bytes | None = None
        content_type: str | None = None

        if files:
            body, content_type = _multipart(data if isinstance(data, dict) else None, files)
        elif data is not None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"

        request = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers=self._headers(content_type),
        )
        return self._send(request, raw)

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, data: Any = None, **kwargs: Any) -> Any:
        return self.request("POST", path, data=data if data is not None else {}, **kwargs)

    def delete(self, path: str, data: Any = None, **kwargs: Any) -> Any:
        return self.request("DELETE", path, data=data, **kwargs)

    def download(self, path: str, **kwargs: Any) -> bytes:
        kwargs.pop("raw", None)
        return self.request("GET", path, raw=True, **kwargs)
