import os
import subprocess
import urllib.request
from typing import Any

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


TOOL_REGISTRY = {
    "read_local_file": read_local_file,
    "run_local_cmd": run_local_cmd,
    "fetch_web_doc": fetch_web_doc,
    "run_autonomous_browser": run_autonomous_browser,
    "list_device_cloud": lambda provider="stf": list_cloud_devices(provider),
    "run_tia": lambda changed_files, all_testcases: select_impacted_testcases(changed_files, all_testcases),
    "run_steady_state_chaos": lambda probe_url, max_error_rate=0.01, max_p99_ms=500.0: run_steady_state_experiment(
        probe_url=probe_url,
        inject_fn=lambda: None,
        cleanup_fn=lambda: None,
        hypothesis=SteadyStateHypothesis(max_error_rate=max_error_rate, max_p99_ms=max_p99_ms),
    ),
}
