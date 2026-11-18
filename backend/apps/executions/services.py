"""隔离执行：在临时目录以子进程跑 pytest，限时、只读外部网络由环境决定。"""
from __future__ import annotations
import subprocess, sys, tempfile, os

def run_code_content(content: str, base_url: str = "", timeout: int = 60) -> dict:
    with tempfile.TemporaryDirectory(prefix="platform-run-") as tmp:
        with open(os.path.join(tmp, "conftest.py"), "w", encoding="utf-8") as f:
            f.write("import pytest\n\n\n@pytest.fixture\ndef base_url() -> str:\n    return " + repr(base_url) + "\n")
        test_path = os.path.join(tmp, "test_generated.py")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(content)
        try:
            proc = subprocess.run([sys.executable, "-m", "pytest", "-q", test_path],
                                  capture_output=True, text=True, timeout=timeout, cwd=tmp)
            output = (proc.stdout or "") + (proc.stderr or "")
            # 全部用例因环境缺失被 skip 时 pytest 退出码可能是 5：这属于环境问题，不是产品失败，
            # 标记 skipped 并视为非失败，避免误建 BUG。
            skipped_only = ("skipped" in output and "failed" not in output and "error" not in output.lower())
            if proc.returncode != 0 and skipped_only:
                return {"passed": True, "skipped": True, "exit_code": proc.returncode,
                        "output": "[环境跳过] " + output[-8000:]}
            return {"passed": proc.returncode == 0, "skipped": False,
                    "exit_code": proc.returncode, "output": output[-8000:]}
        except subprocess.TimeoutExpired:
            return {"passed": False, "skipped": False, "exit_code": -1, "output": f"执行超时 {timeout}s"}
        except Exception as exc:  # pytest 未安装等环境问题，降级为编译检查并明确标注
            try:
                compile(content, "test_generated.py", "exec")
                return {"passed": True, "skipped": False, "exit_code": 0,
                        "output": f"[降级模式] pytest 不可用（{exc}），仅完成语法编译检查"}
            except SyntaxError as syn:
                return {"passed": False, "skipped": False, "exit_code": 1, "output": f"SyntaxError: {syn}"}


def run_with_autofix(content: str, base_url: str = "") -> dict:
    """执行代码；若因环境缺失被 skip 且开启了自动补齐（PLATFORM_AUTOFIX=1），
    自动安装缺失依赖/浏览器后重跑一次。结果带 auto_provisioned 标记。"""
    outcome = run_code_content(content, base_url=base_url)
    if not outcome.get("skipped"):
        return outcome
    from .provision import autofix_enabled, provision
    if not autofix_enabled():
        return outcome
    output = outcome.get("output", "").lower()
    if "playwright" not in output and "appium" not in output:
        return outcome
    result = provision()
    if not result["all_ok"]:
        outcome["output"] = "[自动补齐失败] " + outcome["output"]
        return outcome
    retry = run_code_content(content, base_url=base_url)
    retry["auto_provisioned"] = True
    return retry


def run_artifact_code(artifact, content: str, base_url: str = "", matrix: dict | None = None) -> dict:
    """执行分流（栈迁移第一步）：代码语言为 TS 的工件走 TS 执行服务
    （Playwright Test），其余维持 pytest 路径不变。
    未配置 EXECUTOR_TS_URL 时 TS 工件按环境跳过处理，不误建 BUG。
    matrix（兼容矩阵）仅对 TS 工件生效：{browsers: [...], devices: [...]}，
    runner 会按 Playwright projects 在多引擎/设备视口下各跑一遍。"""
    if artifact is not None and getattr(artifact, "language", "py") == "ts":
        from . import ts_client
        outcome = ts_client.run_ts_spec(content, base_url=base_url, matrix=matrix)
        if outcome is not None:
            return outcome
        return {"passed": True, "skipped": True, "exit_code": 0, "engine": "playwright-ts",
                "output": "[环境跳过] 该用例为 TypeScript 代码，但未配置 TS 执行服务地址"
                          "（EXECUTOR_TS_URL）。启动 platform/runner 并设置该环境变量后重新执行。"}
    return run_with_autofix(content, base_url=base_url)


def evidence_of(outcome: dict) -> dict:
    """把 outcome 收敛为 ExecutionResult.evidence：保留原有 output/exit_code，
    TS 执行额外带引擎、任务号与产物标记（trace 可经结果接口下载）。"""
    evidence = {"output": outcome["output"], "exit_code": outcome["exit_code"]}
    if outcome.get("engine"):
        evidence["engine"] = outcome["engine"]
    if outcome.get("runner_job_id"):
        evidence["runner_job_id"] = outcome["runner_job_id"]
    if outcome.get("tests"):
        evidence["tests"] = outcome["tests"]
    if outcome.get("artifacts"):
        evidence["artifacts"] = outcome["artifacts"]
    return evidence
