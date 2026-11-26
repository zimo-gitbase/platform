import json
import logging
import os
from typing import Any

from apps.core.resource_isolation import _get_redis_client

logger = logging.getLogger(__name__)


def compact_messages(messages: list[dict[str, Any]], max_chars: int = 16000, keep_recent: int = 4) -> list[dict[str, Any]]:
    """
    上下文窗口压缩（Context Compaction）：
    保留 system 消息与最近 keep_recent 条消息，对早期长工具输出做截断摘要，确保总长度不超过 max_chars。
    """
    total = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
    if total <= max_chars or len(messages) <= keep_recent + 1:
        return list(messages)

    system_msgs = [m for m in messages if m.get("role") == "system"]
    non_system = [m for m in messages if m.get("role") != "system"]
    head = non_system[:-keep_recent] if len(non_system) > keep_recent else []
    tail = non_system[-keep_recent:]

    summary_lines: list[str] = []
    for m in head:
        role = m.get("role", "unknown")
        content = str(m.get("content") or "")[:120].replace("\n", " ")
        summary_lines.append(f"- [{role}] {content}")

    summary_text = "早期交互摘要：\n" + "\n".join(summary_lines[-10:])
    budget_for_summary = max(200, max_chars - sum(len(json.dumps(m, ensure_ascii=False)) for m in system_msgs + tail) - 100)
    if len(summary_text) > budget_for_summary:
        summary_text = summary_text[:budget_for_summary] + "..."

    compacted = list(system_msgs)
    if head:
        compacted.append({"role": "system", "content": summary_text})
    compacted.extend(tail)
    return compacted


def save_session_state(session_id: str, state: dict[str, Any], ttl_seconds: int = 86400) -> bool:
    """持久化 AI Master 会话状态到 Redis（不可用时静默跳过）。"""
    client = _get_redis_client()
    if client is None:
        return False
    try:
        client.set(f"platform:aimaster:session:{session_id}", json.dumps(state, ensure_ascii=False), ex=ttl_seconds)
        return True
    except Exception as exc:
        logger.warning("持久化会话 %s 失败: %s", session_id, exc)
        return False


def load_session_state(session_id: str) -> dict[str, Any] | None:
    """从 Redis 恢复 AI Master 会话状态。"""
    client = _get_redis_client()
    if client is None:
        return None
    try:
        raw = client.get(f"platform:aimaster:session:{session_id}")
        return json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("读取会话 %s 失败: %s", session_id, exc)
        return None
