"""大模型客户端（OpenAI 兼容接口，如 magpie 代理）。

配置走环境变量 / .env：MAGPIE_API_BASE、MAGPIE_API_KEY、MAGPIE_MODEL（可空，自动发现）。
所有调用失败一律返回 None，由调用方回退规则实现，绝不抛错阻断主流程。
"""
from __future__ import annotations
import json, os
import requests

_model_cache: str | None = None

def _base() -> str:
    return os.environ.get("MAGPIE_API_BASE", "").rstrip("/")

def _key() -> str:
    return os.environ.get("MAGPIE_API_KEY", "")

def configured() -> bool:
    return bool(_base() and _key())

def _headers() -> dict:
    return {"Authorization": f"Bearer {_key()}", "Content-Type": "application/json"}

def resolve_model(timeout: int = 5) -> str | None:
    global _model_cache
    env_model = os.environ.get("MAGPIE_MODEL", "")
    if env_model:
        return env_model
    if _model_cache:
        return _model_cache
    if not configured():
        return None
    try:
        resp = requests.get(f"{_base()}/models", headers=_headers(), timeout=timeout)
        resp.raise_for_status()
        data = resp.json().get("data", [])
        if data:
            _model_cache = data[0].get("id")
            return _model_cache
    except (requests.RequestException, ValueError):
        return None
    return None

def status() -> dict:
    """连通状态，供环境自检展示。"""
    if not configured():
        return {"configured": False, "ok": False, "model": "", "note": "未配置 MAGPIE_API_BASE / MAGPIE_API_KEY"}
    model = resolve_model()
    return {"configured": True, "ok": bool(model), "model": model or "",
            "note": "已连通" if model else "代理不可达或无可用模型"}

def chat_text(system: str, messages: list[dict], timeout: int = 120) -> str | None:
    """多轮对话补全，返回纯文本；失败返回 None。messages 不含 system，函数统一拼装。"""
    model = resolve_model()
    if not model:
        return None
    try:
        resp = requests.post(f"{_base()}/chat/completions", headers=_headers(), timeout=timeout, json={
            "model": model,
            "messages": [{"role": "system", "content": system}] + list(messages),
            "temperature": 0.2,
        })
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"] or ""
        return content.strip() or None
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None


def chat_json(system: str, user: str, timeout: int = 60) -> dict | list | None:
    """请求模型返回 JSON；解析失败或调用失败返回 None。"""
    model = resolve_model()
    if not model:
        return None
    try:
        resp = requests.post(f"{_base()}/chat/completions", headers=_headers(), timeout=timeout, json={
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.2,
        })
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"] or ""
        content = content.strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.startswith("json"):
                content = content[4:]
        return json.loads(content)
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None
