import hashlib
import hmac
import json
import logging
import re
import time
import urllib.parse
import urllib.request
import uuid
from typing import Any

logger = logging.getLogger(__name__)
_VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def extract_by_path(data: Any, path: str, default: Any = None) -> Any:
    """按点分路径（如 'data.order.id'）从嵌套 dict/list 中提取值。"""
    cur = data
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
    return cur


class ChainContext:
    """
    链式造数与变量上下文：
    在多步骤 request_chain 执行中保存前置步骤提取的真实业务 ID/Token，
    并自动替换后续步骤 URL / Headers / Body 中的 {{var}} 占位符。
    """

    def __init__(self, initial: dict[str, Any] | None = None):
        self.vars: dict[str, Any] = dict(initial or {})

    def extract_from_response(self, response_json: Any, extractors: dict[str, str]) -> dict[str, Any]:
        extracted: dict[str, Any] = {}
        for var_name, json_path in (extractors or {}).items():
            val = extract_by_path(response_json, json_path)
            if val is not None:
                self.vars[var_name] = val
                extracted[var_name] = val
        return extracted

    def render(self, obj: Any) -> Any:
        if isinstance(obj, str):
            def _repl(match: re.Match) -> str:
                key = match.group(1)
                return str(self.vars[key]) if key in self.vars else match.group(0)
            return _VAR_PATTERN.sub(_repl, obj)
        if isinstance(obj, dict):
            return {k: self.render(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.render(v) for v in obj]
        return obj


class RequestSigner:
    """
    动态请求签名器：解决金融/开放平台接口在 Fuzz 与场景执行时因缺少动态签名被网关拦截的问题。
    支持策略：hmac_sha256 / md5_sorted_params。
    """

    def __init__(self, strategy: str, app_key: str, app_secret: str):
        self.strategy = (strategy or "").strip().lower()
        self.app_key = app_key
        self.app_secret = app_secret

    def sign_headers(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> dict[str, str]:
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex[:12]
        if self.strategy == "hmac_sha256":
            body_str = json.dumps(body, separators=(",", ":"), ensure_ascii=False) if isinstance(body, (dict, list)) else str(body or "")
            raw = f"{method.upper()}\n{path}\n{ts}\n{nonce}\n{body_str}"
            sig = hmac.new(self.app_secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
            return {"X-App-Key": self.app_key, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": sig}

        if self.strategy == "md5_sorted_params":
            merged = dict(params or {})
            merged.update({"app_key": self.app_key, "timestamp": ts, "nonce": nonce})
            sorted_qs = urllib.parse.urlencode(sorted((k, str(v)) for k, v in merged.items()))
            sig = hashlib.md5(f"{sorted_qs}&secret={self.app_secret}".encode("utf-8")).hexdigest().upper()
            return {"X-App-Key": self.app_key, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": sig}

        return {}


class RoleAuthPool:
    """
    多角色鉴权上下文池：按角色（admin / merchant / buyer / guest）维护与缓存 Token，
    支持动态登录接口取 Token，用于多角色权限隔离与越权测试。
    """

    def __init__(self, ttl_seconds: int = 1800):
        self.ttl_seconds = ttl_seconds
        self._cache: dict[str, tuple[float, dict[str, str]]] = {}

    def set_static_role(self, role: str, headers: dict[str, str]) -> None:
        self._cache[role] = (time.time() + self.ttl_seconds, dict(headers))

    def get_role_headers(self, role: str, login_cfg: dict[str, Any] | None = None) -> dict[str, str]:
        now = time.time()
        cached = self._cache.get(role)
        if cached and cached[0] > now:
            return dict(cached[1])

        if not login_cfg or not login_cfg.get("url"):
            return {}

        req = urllib.request.Request(
            login_cfg["url"],
            data=json.dumps(login_cfg.get("body", {}), ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method=login_cfg.get("method", "POST"),
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        token = extract_by_path(data, login_cfg.get("token_path", "token"))
        if not token:
            raise ValueError(f"角色 {role} 登录响应中未找到 token ({login_cfg.get('token_path', 'token')})")
        header_name = login_cfg.get("header_name", "Authorization")
        prefix = login_cfg.get("prefix", "Bearer ")
        headers = {header_name: f"{prefix}{token}"}
        self._cache[role] = (now + self.ttl_seconds, headers)
        return dict(headers)
