import base64
import difflib
import json
import mimetypes
import os
import pathlib
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from typing import Any

import requests

from apps.aimaster.bg_tasks import get_bg_task_logs, list_bg_tasks, start_bg_task, stop_bg_task
from apps.aimaster.container_sandbox import run_in_container_sandbox
from apps.aimaster.context import load_project_memories, save_project_memory
from apps.aimaster.platform_tools import (
    analyze_codebase,
    generate_requirements_from_target,
    get_requirement_generation,
    create_clarification_cards,
    create_code_artifacts_batch,
    create_linked_defect,
    create_requirements_batch,
    create_test_plan,
    create_testcases_batch,
    debug_and_heal_artifact,
    detect_requirement_drift,
    execute_test_plan,
    list_project_requirements,
    publish_test_report,
    review_requirement_spec,
    validate_ears_syntax,
)
from apps.aimaster.subagent import run_subagents_parallel
from apps.chaos.steady_state import SteadyStateHypothesis, run_steady_state_experiment
from apps.executions.device_cloud import list_cloud_devices
from apps.executions.tia import select_impacted_testcases


def read_local_file(path: str, max_chars: int = 4000) -> dict[str, Any]:
    """半开放沙箱只读工具：读取本地文件内容。"""
    if not os.path.exists(path):
        return {"ok": False, "error": f"文件不存在: {path}"}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read(max_chars)
    return {"ok": True, "path": path, "content": content}


def run_local_cmd(command: str, cwd: str = ".") -> dict[str, Any]:
    """受控本地命令执行（高危命令会被 sandbox.py 拦截请求授权）。"""
    proc = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=30)
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-3000:],
        "stderr": proc.stderr[-1500:],
    }


def fetch_web_doc(url: str) -> dict[str, Any]:
    """外网文档/CVE 信息只读抓取。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Platform-AIMaster/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        text = resp.read().decode("utf-8", errors="replace")[:4000]
    return {"ok": True, "url": url, "snippet": text}


def run_autonomous_browser(start_url: str, goal: str = "", max_steps: int = 10) -> dict[str, Any]:
    """调用 runner 自主浏览器智能体，零脚本自动识别并点击页面，同时采集 CDP 异常。"""
    import json

    runner_url = (os.environ.get("EXECUTOR_TS_URL") or "http://127.0.0.1:8931").rstrip("/")
    payload = {"startUrl": start_url, "goal": goal, "maxSteps": max_steps}
    req = urllib.request.Request(
        f"{runner_url}/browser-agent",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def run_sandbox_cmd(
    command: str,
    image: str = "python:3.12-alpine",
    timeout: int = 30,
    network_disabled: bool = True,
) -> dict[str, Any]:
    """强隔离容器沙箱执行命令（Docker 不可用时自动降级并标注 isolated=False）。"""
    return run_in_container_sandbox(
        command=command,
        image=image,
        timeout=timeout,
        network_disabled=network_disabled,
    )


def discover_project_apis(project_id: int, path: str = "", openapi_text: str = "") -> dict[str, Any]:
    """扫描项目源码目录或 OpenAPI 文档，自动发现并入库接口。"""
    from apps.pipeline.models import PipelineRun
    from apps.projects.discovery import discover
    from apps.projects.models import Project

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    target_path = path.strip()
    if not target_path and not openapi_text.strip():
        latest = PipelineRun.objects.filter(project_id=project_id).order_by("-created_at").first()
        if latest and isinstance(latest.config, dict):
            target_path = str(latest.config.get("code_dir") or "").strip()
    if not target_path and not openapi_text.strip():
        return {"ok": False, "error": "未提供源码路径 path 或 openapi_text，且项目无历史 code_dir"}
    apis = discover(project, openapi_text=openapi_text, path=target_path)
    return {
        "ok": True,
        "count": len(apis),
        "apis": [{"method": a.method, "path": a.path, "summary": a.summary} for a in apis[:30]],
    }


def trigger_pipeline_run(
    project_id: int,
    base_url: str = "",
    code_dir: str = "",
    name: str = "",
) -> dict[str, Any]:
    """触发平台一键全流程流水线（自动继承最近一次运行的 base_url 与 code_dir）。"""
    from apps.pipeline.models import PipelineRun
    from apps.pipeline.services import start_pipeline
    from apps.projects.models import Project

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    latest = PipelineRun.objects.filter(project_id=project_id).order_by("-created_at").first()
    base_cfg = dict(latest.config) if (latest and isinstance(latest.config, dict)) else {}
    if base_url.strip():
        base_cfg["base_url"] = base_url.strip()
    if code_dir.strip():
        base_cfg["code_dir"] = code_dir.strip()
    run = start_pipeline(project, base_cfg, name=name or "AI Master 触发流水线")
    return {
        "ok": True,
        "run_id": run.id,
        "status": run.status,
        "verdict": run.verdict,
        "summary": run.summary or {},
    }


def get_pipeline_report(project_id: int, run_id: int | None = None) -> dict[str, Any]:
    """查询项目最近一次（或指定 run_id）流水线报告摘要、各阶段状态与 AI 主管简报。"""
    from apps.pipeline.models import PipelineRun

    qs = PipelineRun.objects.filter(project_id=project_id)
    run = qs.filter(id=run_id).first() if run_id else qs.order_by("-created_at").first()
    if not run:
        return {"ok": False, "error": f"项目 #{project_id} 暂无流水线运行记录"}
    return {
        "ok": True,
        "run_id": run.id,
        "name": run.name,
        "status": run.status,
        "verdict": run.verdict,
        "summary": run.summary or {},
        "stages": [
            {"key": s.get("key"), "name": s.get("name"), "status": s.get("status"), "note": s.get("note", "")}
            for s in (run.stages or [])
        ],
        "ai_brief": (run.ai_brief or "")[:1500],
    }


def query_project_defects(project_id: int, status: str = "", limit: int = 20) -> dict[str, Any]:
    """查询项目缺陷列表。"""
    from apps.defects.models import Defect

    qs = Defect.objects.filter(project_id=project_id).order_by("-created_at")
    if status.strip():
        qs = qs.filter(status=status.strip())
    items = [
        {
            "code": d.code,
            "title": d.title,
            "severity": d.severity,
            "status": d.status,
            "source": d.source,
        }
        for d in qs[: max(1, min(int(limit), 50))]
    ]
    return {"ok": True, "count": len(items), "defects": items}


def create_project_defect(
    project_id: int,
    title: str,
    severity: str = "major",
    description: str = "",
    reproduce_steps: list[str] | None = None,
) -> dict[str, Any]:
    """在项目中创建一条新缺陷记录。"""
    from apps.defects.models import Defect, DefectVersion
    from apps.projects.models import Project

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    next_num = Defect.objects.filter(project_id=project_id).count() + 1
    code = f"BUG-{next_num:03d}"
    while Defect.objects.filter(project_id=project_id, code=code).exists():
        next_num += 1
        code = f"BUG-{next_num:03d}"
    defect = Defect.objects.create(
        project=project,
        code=code,
        title=title[:300],
        severity=severity or "major",
        source="exploratory",
        status="new",
    )
    DefectVersion.objects.create(
        defect=defect,
        version_no=1,
        description=description or title,
        reproduce_steps=reproduce_steps or [],
        status_snapshot="new",
        change_note="由 AI Master 自动创建",
    )
    return {"ok": True, "code": defect.code, "id": defect.id, "title": defect.title}


_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".next", ".nuxt"}


def list_dir(path: str = ".", max_depth: int = 2, max_entries: int = 120) -> dict[str, Any]:
    """列出本地目录结构，快速摸清项目技术栈与文件布局。"""
    root = pathlib.Path(path or ".").expanduser().resolve()
    if not root.exists():
        return {"ok": False, "error": f"目录不存在: {path}"}
    if not root.is_dir():
        return {"ok": False, "error": f"路径不是目录: {path}"}
    depth_limit = max(1, min(int(max_depth or 2), 4))
    entry_limit = max(10, min(int(max_entries or 120), 300))
    entries: list[str] = []

    def _walk(cur: pathlib.Path, depth: int, prefix: str) -> None:
        if depth > depth_limit or len(entries) >= entry_limit:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except Exception:
            return
        for child in children:
            if len(entries) >= entry_limit:
                return
            if child.name in _SKIP_DIRS:
                continue
            rel = f"{prefix}{child.name}{'/' if child.is_dir() else ''}"
            entries.append(rel)
            if child.is_dir() and depth < depth_limit:
                _walk(child, depth + 1, f"{prefix}{child.name}/")

    _walk(root, 1, "")
    return {"ok": True, "root": str(root), "count": len(entries), "entries": entries}


def search_code(query: str, path: str = ".", max_results: int = 30) -> dict[str, Any]:
    """全库关键词/正则代码检索（优先 ripgrep，缺失时自动降级纯 Python 搜索）。"""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "query 不能为空"}
    root = pathlib.Path(path or ".").expanduser().resolve()
    if not root.exists():
        return {"ok": False, "error": f"路径不存在: {path}"}
    limit = max(1, min(int(max_results or 30), 100))

    rg_bin = shutil.which("rg")
    if rg_bin:
        try:
            proc = subprocess.run(
                [rg_bin, "-n", "--no-heading", "--max-count", "5", "-i", q, str(root)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()][:limit]
            return {"ok": True, "engine": "rg", "count": len(lines), "matches": lines}
        except Exception:
            pass

    matches: list[str] = []
    pattern = re.compile(re.escape(q), re.IGNORECASE)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fname in filenames:
            if len(matches) >= limit:
                break
            fpath = pathlib.Path(dirpath) / fname
            try:
                if fpath.stat().st_size > 512 * 1024:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    rel = os.path.relpath(fpath, root)
                    matches.append(f"{rel}:{idx}:{line.strip()[:160]}")
                    if len(matches) >= limit:
                        break
    return {"ok": True, "engine": "python", "count": len(matches), "matches": matches}


def http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    timeout: int = 15,
) -> dict[str, Any]:
    """直接向目标接口发起 HTTP 请求，返回状态码、耗时与响应体（供接口实测与 Bug 复现）。"""
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return {"ok": False, "error": "url 必须以 http:// 或 https:// 开头"}
    m = (method or "GET").upper()
    t0 = time.perf_counter()
    try:
        resp = requests.request(
            method=m,
            url=u,
            headers=headers or {},
            params=params or None,
            json=json_body,
            timeout=max(1, min(int(timeout or 15), 60)),
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        body_text = resp.text[:3000]
        return {
            "ok": 200 <= resp.status_code < 400,
            "status_code": resp.status_code,
            "elapsed_ms": elapsed_ms,
            "content_type": resp.headers.get("Content-Type", ""),
            "body": body_text,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


_FILE_SNAPSHOTS: dict[str, dict[str, Any]] = {}


def _save_file_snapshot(p: pathlib.Path) -> str:
    sid = f"snap-{uuid.uuid4().hex[:8]}"
    existed = p.exists() and p.is_file()
    _FILE_SNAPSHOTS[sid] = {
        "path": str(p),
        "existed": existed,
        "content": p.read_text(encoding="utf-8", errors="replace") if existed else "",
    }
    return sid


def write_local_file(path: str, content: str, overwrite: bool = True) -> dict[str, Any]:
    """受高危门禁保护的文件写入工具（自动保存快照支持一键回滚，并返回统一 Diff）。"""
    p = pathlib.Path(path).expanduser().resolve()
    if p.exists() and not overwrite:
        return {"ok": False, "error": f"文件已存在且 overwrite=False: {p}"}
    old_text = p.read_text(encoding="utf-8", errors="replace") if p.exists() and p.is_file() else ""
    snap_id = _save_file_snapshot(p)
    new_text = content or ""
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(new_text, encoding="utf-8")
    diff = "\n".join(list(difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), fromfile=f"a/{p.name}", tofile=f"b/{p.name}", lineterm=""))[:80])
    return {"ok": True, "path": str(p), "bytes": len(new_text.encode("utf-8")), "snapshot_id": snap_id, "diff": diff}


def edit_local_file(path: str, target: str, replacement: str) -> dict[str, Any]:
    """受高危门禁保护的文件精准替换工具（自动保存快照支持一键回滚，并返回统一 Diff）。"""
    p = pathlib.Path(path).expanduser().resolve()
    if not p.exists():
        return {"ok": False, "error": f"文件不存在: {p}"}
    raw = p.read_text(encoding="utf-8", errors="replace")
    if not target or target not in raw:
        return {"ok": False, "error": "未在文件中找到完全匹配的 target 片段"}
    snap_id = _save_file_snapshot(p)
    count = raw.count(target)
    updated = raw.replace(target, replacement or "")
    p.write_text(updated, encoding="utf-8")
    diff = "\n".join(list(difflib.unified_diff(raw.splitlines(), updated.splitlines(), fromfile=f"a/{p.name}", tofile=f"b/{p.name}", lineterm=""))[:80])
    return {"ok": True, "path": str(p), "replacements": count, "snapshot_id": snap_id, "diff": diff}


def rollback_file_edit(snapshot_id: str) -> dict[str, Any]:
    """一键回滚由 write_local_file / edit_local_file 产生的文件修改。"""
    snap = _FILE_SNAPSHOTS.get(snapshot_id)
    if not snap:
        return {"ok": False, "error": f"未找到快照: {snapshot_id}"}
    p = pathlib.Path(snap["path"])
    if snap["existed"]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(snap["content"], encoding="utf-8")
    elif p.exists():
        p.unlink()
    return {"ok": True, "snapshot_id": snapshot_id, "path": str(p), "restored": True}


def inspect_image_multimodal(
    image_path: str,
    question: str = "请分析这张界面截图的当前状态、可见元素以及是否存在 UI 异常或报错。",
    dry_run: bool = False,
) -> dict[str, Any]:
    """视觉多模态识图工具：读取本地截图并调用多模态大模型分析 UI 状态与视觉 Bug。"""
    p = pathlib.Path(image_path or "").expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"截图文件不存在: {image_path}"}
    raw_bytes = p.read_bytes()
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "image/png"
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    data_url = f"data:{mime};base64,{b64}"

    from apps.core.llm_config import get_global_llm_config

    cfg = get_global_llm_config()
    if dry_run or not cfg.get("api_key"):
        return {
            "ok": True,
            "path": str(p),
            "mime": mime,
            "bytes": len(raw_bytes),
            "vision_called": False,
            "analysis": "已读取截图并编码为多模态 data URL。",
        }
    try:
        resp = requests.post(
            f"{cfg['api_base'].rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"},
            json={
                "model": cfg["model"],
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": question},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                "temperature": 0.1,
            },
            timeout=45,
        )
        data = resp.json()
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return {
            "ok": resp.status_code < 400 and bool(text),
            "path": str(p),
            "mime": mime,
            "bytes": len(raw_bytes),
            "vision_called": True,
            "analysis": text[:3000],
        }
    except Exception as exc:
        return {"ok": False, "path": str(p), "error": f"多模态识图调用失败: {exc}"}


def save_memory(project_id: int, key: str, content: str) -> dict[str, Any]:
    """保存项目级长期记忆（跨会话生效）。"""
    return save_project_memory(project_id, key, content)


def list_memories(project_id: int) -> dict[str, Any]:
    """读取项目级长期记忆列表。"""
    mems = load_project_memories(project_id)
    return {"ok": True, "count": len(mems), "memories": mems}


def run_parallel_checks(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """并发调度多个只读子任务（目录浏览、代码检索、接口探测、文件读取、报告/缺陷查询），单任务失败隔离。"""
    allowed = {
        "read_local_file",
        "list_dir",
        "search_code",
        "http_request",
        "fetch_web_doc",
        "list_device_cloud",
        "query_project_defects",
        "get_pipeline_report",
        "list_bg_tasks",
        "list_memories",
    }
    subtasks: list[dict[str, Any]] = []
    for idx, item in enumerate(tasks or []):
        t_name = str(item.get("tool") or "")
        t_args = item.get("args") or {}
        if t_name not in allowed or t_name not in TOOL_REGISTRY:
            subtasks.append({"name": f"{t_name or 'invalid'}-{idx}", "fn": lambda _a, n=t_name: {"ok": False, "error": f"不支持并发执行的工具: {n}"}, "args": {}, "max_retries": 0})
        else:
            fn = TOOL_REGISTRY[t_name]
            subtasks.append({"name": f"{t_name}-{idx}", "fn": lambda a, f=fn: f(**a), "args": t_args, "max_retries": 1})
    return run_subagents_parallel(subtasks, max_workers=4)


TOOL_REGISTRY = {
    "read_local_file": read_local_file,
    "list_dir": list_dir,
    "search_code": search_code,
    "http_request": http_request,
    "write_local_file": write_local_file,
    "edit_local_file": edit_local_file,
    "rollback_file_edit": rollback_file_edit,
    "run_local_cmd": run_local_cmd,
    "run_sandbox_cmd": run_sandbox_cmd,
    "start_bg_task": start_bg_task,
    "list_bg_tasks": list_bg_tasks,
    "get_bg_task_logs": get_bg_task_logs,
    "stop_bg_task": stop_bg_task,
    "fetch_web_doc": fetch_web_doc,
    "run_autonomous_browser": run_autonomous_browser,
    "inspect_image_multimodal": inspect_image_multimodal,
    "list_device_cloud": lambda provider="stf": list_cloud_devices(provider),
    "run_tia": lambda changed_files, all_testcases: select_impacted_testcases(changed_files, all_testcases),
    "run_steady_state_chaos": lambda probe_url, max_error_rate=0.01, max_p99_ms=500.0: run_steady_state_experiment(
        probe_url=probe_url,
        inject_fn=lambda: None,
        cleanup_fn=lambda: None,
        hypothesis=SteadyStateHypothesis(max_error_rate=max_error_rate, max_p99_ms=max_p99_ms),
    ),
    "analyze_codebase": analyze_codebase,
    "generate_requirements_from_target": generate_requirements_from_target,
    "get_requirement_generation": get_requirement_generation,
    "review_requirement_spec": review_requirement_spec,
    "validate_ears_syntax": validate_ears_syntax,
    "detect_requirement_drift": detect_requirement_drift,
    "create_clarification_cards": create_clarification_cards,
    "list_project_requirements": list_project_requirements,
    "create_requirements_batch": create_requirements_batch,
    "create_testcases_batch": create_testcases_batch,
    "create_code_artifacts_batch": create_code_artifacts_batch,
    "debug_and_heal_artifact": debug_and_heal_artifact,
    "create_test_plan": create_test_plan,
    "execute_test_plan": execute_test_plan,
    "create_linked_defect": create_linked_defect,
    "publish_test_report": publish_test_report,
    "discover_project_apis": discover_project_apis,
    "trigger_pipeline_run": trigger_pipeline_run,
    "get_pipeline_report": get_pipeline_report,
    "query_project_defects": query_project_defects,
    "create_project_defect": create_project_defect,
    "save_memory": save_memory,
    "list_memories": list_memories,
    "run_parallel_checks": run_parallel_checks,
}
