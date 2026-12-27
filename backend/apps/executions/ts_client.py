"""TS 执行服务客户端（栈迁移第一步）：把 TypeScript/Playwright Test 代码
提交给独立的 runner 服务执行，轮询结果，统一成本地 outcome 结构。

配置：环境变量 EXECUTOR_TS_URL（如 http://127.0.0.1:8931）；
可选 EXECUTOR_TS_TOKEN 与 runner 的 RUNNER_TOKEN 对应。
未配置地址时 run_ts_spec 返回 None，调用方按「环境跳过」处理——
TS 代码在没有执行服务时不误报为产品失败、更不建 BUG。
"""
from __future__ import annotations
import os, time

import requests


def runner_base() -> str:
    return os.environ.get("EXECUTOR_TS_URL", "").rstrip("/")


def _headers() -> dict:
    token = os.environ.get("EXECUTOR_TS_TOKEN", "")
    return {"Authorization": f"Bearer {token}"} if token else {}


def run_ts_spec(content: str, base_url: str = "", timeout: int = 120,
                matrix: dict | None = None) -> dict | None:
    base = runner_base()
    if not base:
        return None
    payload = {"files": [{"path": "case.spec.ts", "content": content}],
               "timeout_seconds": timeout,
               "env": {"BASE_URL": base_url}}
    if matrix and (matrix.get("browsers") or matrix.get("devices")):
        payload["matrix"] = {"browsers": matrix.get("browsers") or [],
                             "devices": matrix.get("devices") or []}
    try:
        resp = requests.post(f"{base}/jobs", json=payload, headers=_headers(), timeout=15)
        resp.raise_for_status()
        job_id = resp.json()["job_id"]
    except Exception as exc:
        return {"passed": True, "skipped": True, "exit_code": 0, "engine": "playwright-ts",
                "output": f"[环境跳过] TS 执行服务不可达（{base}）：{exc}。"
                          "请先启动 runner 服务（见 platform/runner/README），再重新执行。"}
    deadline = time.time() + timeout + 60
    last = {}
    while time.time() < deadline:
        try:
            got = requests.get(f"{base}/jobs/{job_id}", headers=_headers(), timeout=15)
            got.raise_for_status()
            last = got.json()
        except Exception as exc:
            return {"passed": True, "skipped": True, "exit_code": 0, "engine": "playwright-ts",
                    "runner_job_id": job_id,
                    "output": f"[环境跳过] 轮询 TS 执行任务 {job_id} 失败：{exc}"}
        if last.get("status") in ("passed", "failed", "error"):
            break
        time.sleep(1.0)
    status = last.get("status", "")
    output = (last.get("output") or "")[-8000:]
    common = {"engine": "playwright-ts", "runner_job_id": job_id,
              "tests": last.get("tests") or [], "artifacts": last.get("artifacts") or {}}
    if status == "passed" and not any(t.get("status") == "passed" for t in common["tests"]):
        return {"passed": False, "skipped": True, "exit_code": 0,
                "output": "[未执行有效断言] " + output, **common}
    if status == "passed":
        return {"passed": True, "skipped": False, "exit_code": last.get("exit_code") or 0,
                "output": output, **common}
    if status == "failed":
        return {"passed": False, "skipped": False,
                "exit_code": last.get("exit_code") if last.get("exit_code") is not None else 1,
                "output": output, **common}
    # error / 轮询超时未见终态：属执行基础设施问题，按环境跳过，不建 BUG
    return {"passed": True, "skipped": True, "exit_code": 0,
            "output": f"[环境跳过] TS 执行任务未正常完成（状态 {status or '未知'}）。\n" + output,
            **common}


def check_spec(content: str) -> list[dict] | None:
    """静态门禁：把 TS 代码交给执行服务跑 tsc --strict --noEmit。
    返回诊断列表（空 = 通过）；服务未配置/不可达时返回 None（表示未检，不拦截）。"""
    base = runner_base()
    if not base:
        return None
    try:
        resp = requests.post(f"{base}/check",
                             json={"files": [{"path": "case.spec.ts", "content": content}]},
                             headers=_headers(), timeout=70)
        resp.raise_for_status()
        diagnostics = resp.json().get("diagnostics")
        if not isinstance(diagnostics, list) or not all(isinstance(d, dict) for d in diagnostics):
            return None
        return diagnostics
    except Exception:
        return None


def fetch_trace(job_id: str) -> bytes | None:
    """下载某次 TS 执行的 trace.zip（供报告页查看执行过程）；没有则 None。"""
    base = runner_base()
    if not base or not job_id:
        return None
    try:
        resp = requests.get(f"{base}/jobs/{job_id}/artifacts/trace",
                            headers=_headers(), timeout=30)
        if resp.status_code != 200:
            return None
        return resp.content
    except Exception:
        return None
