"""隔离执行：在临时目录以子进程跑 pytest，限时、只读外部网络由环境决定。"""
from __future__ import annotations
import subprocess, sys, tempfile, os
from xml.etree import ElementTree
from pathlib import Path
import json

from apps.flow_lab.oracle import MARKER
from apps.flow_lab.exploration import checks
from apps.flow_lab import journeys

PATH_MARKERS = (MARKER, checks.MARKER)


def _flow_setup():
    root = Path(__file__).resolve().parents[2]
    return f"""
import sys
sys.path.insert(0, {str(root)!r})
from apps.flow_lab.probe import chromium, Unavailable

@pytest.fixture(scope='session')
def order_browser():
    try:
        with chromium() as browser:
            yield browser
    except Unavailable as error:
        pytest.skip(str(error))
"""


def _validated_flow(data):
    """Require complete observations and recompute differences before counting a result."""
    from apps.flow_lab import oracle, probe
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k]
            for k in ("scenario", "version", "decision_ref", "build")):
        return False
    journey = data.get("mode") == "journey"
    if journey:
        adapter = data.get("adapter")
        if (not isinstance(adapter,str) or adapter not in journeys.ADAPTERS or data["build"] not in checks.TARGETS
                or data["version"] != journeys.version(adapter)):
            return False
    elif (data.get("mode") not in (None, "flow") or data.get("adapter") not in (None, "orders")
          or data["build"] not in probe.shop.BUILDS or data["version"] != probe.version()):
        return False
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps or len(steps) > 20:
        return False
    for step in steps:
        if (not isinstance(step, dict) or not all(isinstance(step.get(k), dict) for k in ("api","ui","db","before"))
                or not isinstance(step.get("requests"),list) or not step["requests"]
                or not all(isinstance(r, dict) for r in step["requests"])):
            return False
    try:
        if journey:
            if adapter == journeys.recovery.ADAPTER:
                from apps.flow_lab.recovery.driver import valid_evidence
                if not valid_evidence(data["scenario"], steps, checks.TARGETS[data["build"]]):
                    return False
            if adapter == journeys.tickets.ADAPTER:
                from apps.flow_lab.crossmodule.evidence import validate_run
                validate_run(steps, data["scenario"], checks.TARGETS[data["build"]])
            if adapter == journeys.driver.ADAPTER and not journeys.valid_form(data):
                return False
            if (data.get("actions") != [s.get("action") for s in steps]
                    or any(s.get("role") != data.get("role") for s in steps)
                    or any(not isinstance(s.get(k,{}),dict) for s in steps for k in ("reload","log"))):
                return False
            checks.validate(data, data.get("rules"))
        else:
            oracle.validate(data, data.get("rules"))
        diffs = oracle.compare(steps, data["rules"])
    except (ValueError, TypeError, KeyError, IndexError):
        return False
    # Plain Python equality would accept True in place of the amount 1 in
    # an otherwise plausible difference. Preserve JSON types in reported facts.
    return (json.dumps(data.get("differences"), sort_keys=True) == json.dumps(diffs, sort_keys=True)
            and data.get("summary") == "\n".join(oracle.describe(d) for d in diffs))


def _flow_outcome(directory, cases, code, output):
    evidence, reasons = {}, []
    for test in cases:
        for tag in ("skipped", "error"):
            entry = test.find(tag)
            if entry is not None:
                message = (entry.get("message") or "").strip()
                if message and message not in reasons:
                    reasons.append(message[:240])
        name = test.get("name", "").removeprefix("test_")
        if not name.replace("_","").isalnum():
            continue
        path = Path(directory) / (name + ".flow.json")
        if not path.is_file() or path.stat().st_size > 131072:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        failed = test.find("failure") is not None
        if (test.find("skipped") is None and test.find("error") is None and _validated_flow(data)
                and bool(data["differences"]) == failed):
            evidence[name] = data
    complete = len(evidence) == len(cases) and bool(cases) and code in (0,1)
    summaries = [ev["summary"] for ev in evidence.values() if ev["differences"]]
    complete = complete and code == int(bool(summaries))
    if not complete:
        detail = "；".join(reasons[:3])
        output = "[隔离流程未完整执行，请检查执行环境和版本] " + (detail + "\n" if detail else "") + output
    elif summaries:
        output = "AssertionError: " + "\n".join(summaries)
    return {"passed":complete and code == 0 and not summaries, "skipped":not complete,
            "output":output, "exit_code":code, "flows":evidence}


def run_code_content(content: str, base_url: str = "", timeout: int = 60) -> dict:
    with tempfile.TemporaryDirectory(prefix="platform-run-") as tmp:
        with open(os.path.join(tmp, "conftest.py"), "w", encoding="utf-8") as f:
            f.write("import pytest\n\n\n@pytest.fixture\ndef base_url() -> str:\n    return " + repr(base_url) + "\n")
            if content.startswith(PATH_MARKERS):
                f.write(_flow_setup())
        test_path = os.path.join(tmp, "test_generated.py")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(content)
        try:
            report = os.path.join(tmp, "results.xml")
            proc = subprocess.run([sys.executable, "-m", "pytest", "-q", f"--junitxml={report}", test_path],
                                  capture_output=True, text=True, timeout=timeout, cwd=tmp)
            output = ((proc.stdout or "") + (proc.stderr or ""))[-8000:]
            cases = ElementTree.parse(report).findall(".//testcase") if os.path.isfile(report) else []
            if content.startswith(PATH_MARKERS):
                return _flow_outcome(tmp, cases, proc.returncode, output)
            skipped_only = bool(cases) and all(case.find("skipped") is not None for case in cases)
            if (proc.returncode in (0, 5) and skipped_only) or (proc.returncode == 5 and not cases):
                return {"passed": True, "skipped": True, "exit_code": proc.returncode,
                        "output": "[未执行有效断言] " + output}
            if proc.returncode == 0 and not cases:
                return {"passed": False, "skipped": True, "exit_code": 0, "output": "[未取得执行记录] " + output}
            return {"passed": proc.returncode == 0, "skipped": False,
                    "exit_code": proc.returncode, "output": output}
        except subprocess.TimeoutExpired:
            return {"passed": False, "skipped": content.startswith(PATH_MARKERS), "exit_code": -1, "output": f"执行超时 {timeout}s"}
        except (OSError, ElementTree.ParseError, ValueError, TypeError, KeyError) as exc:
            return {"passed": False, "skipped": True, "exit_code": -1,
                    "output": f"[未取得执行记录] pytest 启动失败或结果文件不可用：{exc}"}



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


def run_artifact_code(artifact, content: str, base_url: str = "", matrix: dict | None = None,
                      language: str | None = None) -> dict:
    """执行分流（栈迁移第一步）：代码语言为 TS 的工件走 TS 执行服务
    （Playwright Test），其余维持 pytest 路径不变。
    未配置 EXECUTOR_TS_URL 时 TS 工件按环境跳过处理，不误建 BUG。
    matrix（兼容矩阵）仅对 TS 工件生效：{browsers: [...], devices: [...]}，
    runner 会按 Playwright projects 在多引擎/设备视口下各跑一遍。"""
    if (language or getattr(artifact, "language", "py")) == "ts":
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
    if outcome.get("flows"):
        evidence["flows"] = outcome["flows"]
    if outcome.get("engine"):
        evidence["engine"] = outcome["engine"]
    if outcome.get("runner_job_id"):
        evidence["runner_job_id"] = outcome["runner_job_id"]
    if outcome.get("tests"):
        evidence["tests"] = outcome["tests"]
    if outcome.get("artifacts"):
        evidence["artifacts"] = outcome["artifacts"]
    return evidence
