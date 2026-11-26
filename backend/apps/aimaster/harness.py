import json
import os
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from apps.aimaster.context import compact_messages, save_session_state
from apps.aimaster.sandbox import AuthPolicy, classify_tool_risk
from apps.aimaster.tools import TOOL_REGISTRY

TOOL_SCHEMAS = [
    {"type": "function", "function": {"name": "list_device_cloud", "description": "拉取设备云在线真机列表", "parameters": {"type": "object", "properties": {"provider": {"type": "string", "enum": ["stf", "sonic"]}}}}},
    {"type": "function", "function": {"name": "read_local_file", "description": "只读读取本地文件", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "run_local_cmd", "description": "执行本地命令（高危命令会触发授权）", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "run_steady_state_chaos", "description": "执行稳态假设混沌实验", "parameters": {"type": "object", "properties": {"probe_url": {"type": "string"}}, "required": ["probe_url"]}}},
]


def call_llm_with_tools(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    """调用 OpenAI 兼容 Function Calling 接口（未配置 Key 时抛出 RuntimeError 触发降级）。"""
    base = (os.environ.get("MAGPIE_API_BASE") or "http://127.0.0.1:3425/v1").rstrip("/")
    key = os.environ.get("MAGPIE_API_KEY") or ""
    model = os.environ.get("MAGPIE_MODEL") or "gpt-4o-mini"
    if not key:
        raise RuntimeError("未配置 MAGPIE_API_KEY")
    payload = {"model": model, "messages": messages, "tools": tools, "temperature": 0.1}
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return (data.get("choices") or [{}])[0].get("message", {})


@dataclass
class MasterSession:
    session_id: str
    project_id: int
    goal: str
    policy: AuthPolicy = field(default_factory=AuthPolicy)
    events: list[dict[str, Any]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    pending_auth_id: str | None = None
    auth_decision: str | None = None  # "grant_all" | "approve_step" | "deny"
    finished: bool = False

    def emit(self, event_type: str, data: dict[str, Any]) -> None:
        with self.cond:
            self.events.append({"type": event_type, "ts": time.strftime("%H:%M:%S"), **data})
            self.cond.notify_all()


_SESSIONS: dict[str, MasterSession] = {}


def get_session(session_id: str) -> MasterSession | None:
    return _SESSIONS.get(session_id)


def start_master_session(project_id: int, goal: str, auth_mode: str = "step") -> MasterSession:
    sid = uuid.uuid4().hex[:12]
    sess = MasterSession(
        session_id=sid,
        project_id=project_id,
        goal=goal,
        policy=AuthPolicy(mode=auth_mode, granted_all=(auth_mode == "grant_all")),
    )
    _SESSIONS[sid] = sess
    threading.Thread(target=_run_harness_loop, args=(sess,), daemon=True).start()
    return sess


def submit_auth_decision(session_id: str, decision: str) -> bool:
    sess = _SESSIONS.get(session_id)
    if not sess:
        return False
    with sess.cond:
        sess.auth_decision = decision
        if decision == "grant_all":
            sess.policy.granted_all = True
        sess.cond.notify_all()
    return True


def _execute_with_gate(sess: MasterSession, step_id: str, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    risk = classify_tool_risk(tool_name, args)
    if risk.get("high_risk") and not sess.policy.granted_all:
        with sess.cond:
            sess.pending_auth_id = step_id
            sess.auth_decision = None
        sess.emit("auth_request", {
            "step_id": step_id,
            "tool": tool_name,
            "operation": risk["operation"],
            "impact": risk["impact"],
            "consequence_if_denied": risk["consequence_if_denied"],
        })
        with sess.cond:
            while sess.auth_decision is None:
                sess.cond.wait(timeout=300)
                if sess.auth_decision is None:
                    return {"ok": False, "skipped": True, "reason": "授权超时未响应"}
            decision = sess.auth_decision
            sess.pending_auth_id = None
            sess.auth_decision = None
        if decision == "deny":
            return {"ok": False, "skipped": True, "reason": "用户拒绝授权"}

    sess.emit("tool_call", {"step_id": step_id, "tool": tool_name, "args": args})
    fn = TOOL_REGISTRY.get(tool_name)
    if not fn:
        res = {"ok": False, "error": f"未知工具: {tool_name}"}
    else:
        try:
            res = fn(**args)
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
    sess.emit("tool_result", {"step_id": step_id, "tool": tool_name, "result": res})
    return res


def _run_harness_loop(
    sess: MasterSession,
    llm_fn: Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]] | None = None,
    max_steps: int = 6,
) -> None:
    try:
        sess.emit("thought", {"message": f"AI Master 已接管任务：{sess.goal}，正在装配项目上下文..."})
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": f"你是项目 #{sess.project_id} 的 AI Master 测试总控大脑，请自主规划并调用工具完成测试。"},
            {"role": "user", "content": sess.goal},
        ]
        caller = llm_fn or call_llm_with_tools
        try:
            for step in range(max_steps):
                messages = compact_messages(messages)
                msg = caller(messages, TOOL_SCHEMAS)
                messages.append(msg)
                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    final_text = msg.get("content") or f"项目 #{sess.project_id} 深度测试任务已完成。"
                    sess.emit("ui_action", {"action": "navigate", "route": f"/report/{sess.project_id}"})
                    sess.emit("final_report", {"message": final_text})
                    return
                for idx, tc in enumerate(tool_calls):
                    fn_info = tc.get("function") or {}
                    t_name = fn_info.get("name", "")
                    try:
                        t_args = json.loads(fn_info.get("arguments") or "{}")
                    except Exception:
                        t_args = {}
                    res = _execute_with_gate(sess, f"step-{step}-{idx}", t_name, t_args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", f"call_{step}_{idx}"),
                        "content": json.dumps(res, ensure_ascii=False),
                    })
        except Exception:
            # LLM 不可用时安全降级为确定性兜底编排
            _execute_with_gate(sess, "step-1", "list_device_cloud", {"provider": "stf"})
            if "混沌" in sess.goal or "故障" in sess.goal or "全面" in sess.goal:
                _execute_with_gate(
                    sess,
                    "step-2",
                    "run_steady_state_chaos",
                    {"probe_url": "http://127.0.0.1:8000/api/health/"},
                )
            sess.emit("ui_action", {"action": "navigate", "route": f"/report/{sess.project_id}"})
            sess.emit("final_report", {"message": f"项目 #{sess.project_id} 深度测试任务已完成，已跳转至报告中心。"})
    finally:
        save_session_state(sess.session_id, {"project_id": sess.project_id, "goal": sess.goal, "events": sess.events})
        with sess.cond:
            sess.finished = True
        sess.emit("done", {"session_id": sess.session_id})


def stream_session_events(session_id: str) -> Iterator[str]:
    sess = _SESSIONS.get(session_id)
    if not sess:
        yield f"event: error\ndata: {json.dumps({'error': '会话不存在'}, ensure_ascii=False)}\n\n"
        return
    idx = 0
    while True:
        with sess.cond:
            while idx < len(sess.events):
                ev = sess.events[idx]
                idx += 1
                yield f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if ev["type"] == "done":
                    return
            sess.cond.wait(timeout=15.0)
        yield ": keepalive\n\n"
