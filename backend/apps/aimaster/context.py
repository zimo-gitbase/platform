import json
import logging
import os
import pathlib
import threading
import time
from typing import Any

from apps.core.resource_isolation import _get_redis_client

logger = logging.getLogger(__name__)

_HISTORY_DIR = pathlib.Path(__file__).resolve().parents[2] / ".aimaster_sessions"
_HISTORY_LOCK = threading.Lock()


def save_project_chat_history(project_id: int, payload: dict[str, Any]) -> bool:
    """持久化项目级 AI Master 对话历史到服务端文件（支持最新会话 + 多会话归档）。"""
    try:
        with _HISTORY_LOCK:
            _HISTORY_DIR.mkdir(parents=True, exist_ok=True)
            data = {**payload, "project_id": int(project_id), "updated_at": time.time()}
            target = _HISTORY_DIR / f"project_{int(project_id)}.json"
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)

            sid = str(payload.get("session_id") or "").strip()
            if sid:
                sess_file = _HISTORY_DIR / f"project_{int(project_id)}_sess_{sid}.json"
                stmp = sess_file.with_suffix(".tmp")
                stmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                stmp.replace(sess_file)
        return True
    except Exception as exc:
        logger.warning("保存项目 #%s 对话历史失败: %s", project_id, exc)
        return False


def load_project_chat_history(project_id: int, session_id: str = "") -> dict[str, Any] | None:
    """读取项目级 AI Master 对话历史（可按 session_id 读取指定历史会话）。"""
    try:
        if session_id:
            target = _HISTORY_DIR / f"project_{int(project_id)}_sess_{session_id}.json"
        else:
            target = _HISTORY_DIR / f"project_{int(project_id)}.json"
        if not target.exists():
            return None
        return json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("读取项目 #%s 对话历史失败: %s", project_id, exc)
        return None


def list_project_sessions(project_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """列出项目的历史会话摘要列表（按更新时间倒序）。"""
    items: list[dict[str, Any]] = []
    try:
        if not _HISTORY_DIR.exists():
            return []
        prefix = f"project_{int(project_id)}_sess_"
        for p in _HISTORY_DIR.glob(f"{prefix}*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                items.append({
                    "session_id": str(data.get("session_id") or ""),
                    "title": str(data.get("goal") or "未命名对话")[:60],
                    "updated_at": float(data.get("updated_at") or p.stat().st_mtime),
                    "event_count": len(data.get("events") or []),
                })
            except Exception:
                continue
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items[: max(1, min(int(limit), 50))]
    except Exception:
        return []


def clear_project_chat_history(project_id: int) -> bool:
    """清空项目当前活跃对话指针（历史归档保留供切换回看）。"""
    try:
        with _HISTORY_LOCK:
            target = _HISTORY_DIR / f"project_{int(project_id)}.json"
            if target.exists():
                target.unlink()
        return True
    except Exception as exc:
        logger.warning("清空项目 #%s 对话历史失败: %s", project_id, exc)
        return False


def save_project_memory(project_id: int, key: str, content: str) -> dict[str, Any]:
    """保存项目级长期记忆（跨会话持久生效，如常用测试账号、环境避坑规则）。"""
    k = (key or "").strip()[:80]
    val = (content or "").strip()[:1000]
    if not k or not val:
        return {"ok": False, "error": "key 和 content 均不能为空"}
    try:
        with _HISTORY_LOCK:
            _HISTORY_DIR.mkdir(parents=True, exist_ok=True)
            mem_file = _HISTORY_DIR / f"project_{int(project_id)}_memory.json"
            cur = json.loads(mem_file.read_text(encoding="utf-8")) if mem_file.exists() else {}
            cur[k] = {"content": val, "updated_at": time.time()}
            tmp = mem_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(mem_file)
        return {"ok": True, "key": k, "count": len(cur)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def load_project_memories(project_id: int) -> dict[str, str]:
    """读取项目级长期记忆字典 {key: content}。"""
    try:
        mem_file = _HISTORY_DIR / f"project_{int(project_id)}_memory.json"
        if not mem_file.exists():
            return {}
        raw = json.loads(mem_file.read_text(encoding="utf-8"))
        return {k: str(v.get("content") if isinstance(v, dict) else v) for k, v in raw.items()}
    except Exception:
        return {}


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


def build_project_context(project_id: int) -> dict[str, Any]:
    """自动汇总项目上下文（环境 URL、源码路径、接口/用例数、最近一次流水线结果、未关闭缺陷）。"""
    ctx: dict[str, Any] = {
        "project_id": project_id,
        "project_name": f"项目 #{project_id}",
        "project_key": "",
        "base_url": "",
        "code_dir": "",
        "api_count": 0,
        "requirement_count": 0,
        "testcase_count": 0,
        "plan_count": 0,
        "open_defect_count": 0,
        "latest_pipeline": None,
    }
    try:
        from apps.defects.models import Defect
        from apps.executions.models import TestPlan
        from apps.pipeline.models import PipelineRun
        from apps.projects.models import DiscoveredApi, Project
        from apps.requirements_mgmt.models import Requirement
        from apps.testcases.models import TestCase

        project = Project.objects.filter(id=project_id).first()
        if not project:
            return ctx

        ctx["project_name"] = project.name
        ctx["project_key"] = project.key
        ctx["api_count"] = DiscoveredApi.objects.filter(project_id=project_id).count()
        ctx["requirement_count"] = Requirement.objects.filter(project_id=project_id).count()
        ctx["testcase_count"] = TestCase.objects.filter(project_id=project_id).count()
        ctx["plan_count"] = TestPlan.objects.filter(project_id=project_id).count()
        ctx["open_defect_count"] = Defect.objects.filter(project_id=project_id).exclude(status="closed").count()

        latest_run = PipelineRun.objects.filter(project_id=project_id).order_by("-created_at").first()
        if latest_run:
            cfg = latest_run.config or {}
            ctx["base_url"] = str(cfg.get("base_url") or "")
            ctx["code_dir"] = str(cfg.get("code_dir") or "")
            ctx["latest_pipeline"] = {
                "run_id": latest_run.id,
                "status": latest_run.status,
                "verdict": latest_run.verdict,
                "summary": latest_run.summary or {},
                "brief_snippet": (latest_run.ai_brief or "")[:400],
            }
    except Exception as exc:
        logger.debug("装配项目 #%s 上下文时跳过数据库查询: %s", project_id, exc)
    return ctx


def format_project_context_prompt(ctx: dict[str, Any]) -> str:
    """将项目上下文格式化为注入 System Prompt 的结构化文本。"""
    lines = [
        f"当前项目：{ctx.get('project_name')} (ID={ctx.get('project_id')}, Key={ctx.get('project_key') or 'N/A'})",
        f"- 被测环境 URL：{ctx.get('base_url') or '未配置'}",
        f"- 本地源码路径：{ctx.get('code_dir') or '未配置'}",
        f"- 资产概览：需求 {ctx.get('requirement_count', 0)} 条，已发现接口 {ctx.get('api_count', 0)} 个，测试用例 {ctx.get('testcase_count', 0)} 条，测试计划 {ctx.get('plan_count', 0)} 个，未关闭缺陷 {ctx.get('open_defect_count', 0)} 个",
    ]
    lp = ctx.get("latest_pipeline")
    if lp:
        lines.append(
            f"- 最近一次流水线：Run #{lp.get('run_id')}，状态={lp.get('status')}，结论={lp.get('verdict') or '无'}"
        )
        if lp.get("brief_snippet"):
            lines.append(f"- 最近主管简报摘要：{lp['brief_snippet']}")
    else:
        lines.append("- 最近一次流水线：暂无运行记录")
    memories = load_project_memories(int(ctx.get("project_id") or 0))
    if memories:
        lines.append("- 项目长期记忆：")
        for k, v in list(memories.items())[:10]:
            lines.append(f"  - [{k}] {v}")
    return "\n".join(lines)
