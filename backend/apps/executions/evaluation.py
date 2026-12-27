"""Shared, version-bound evaluation for single runs and frozen plans."""
from . import attribution, dbcheck, logcheck
from .models import ExecutionResult
from .services import evidence_of


def _logs(project, specs):
    for item in specs if isinstance(specs, list) else [specs]:
        if not isinstance(item, dict):
            raise ValueError("日志断言格式错误")
        path, patterns, expect = item.get("path"), item.get("patterns"), item.get("expect", "absent")
        if not path or not logcheck.allowed_log_path(project, path):
            raise ValueError("日志不可用或不在项目允许目录内")
        if not isinstance(patterns, list) or not patterns or expect not in ("absent", "present"):
            raise ValueError("请设置日志匹配模式和有效预期")
        results = logcheck.check_log(path, patterns)["results"]
        if any(r.get("error") for r in results):
            raise ValueError("日志正则表达式无效")
        hits = [h for r in results for h in r["hits"]]
        yield {"path": path, "matched": sum(r["count"] for r in results), "expect": expect,
               "passed": bool(hits) == (expect == "present"), "hits": hits[:5]}


def record_result(*, run, case, case_version, code_version, refs, outcome, scope, log=None, loaded_version=None):
    evidence = evidence_of(outcome)
    evidence["execution_scope"] = scope
    status = "skipped" if outcome.get("skipped") else ("passed" if outcome["passed"] else "failed")
    cause = attribution.classify(outcome) if status == "failed" else {}
    if status == "failed" and evidence.get("flows"):
        cells = list(evidence["flows"].values())
        differences = [d for c in cells for d in c["differences"]]
        if differences:
            first = differences[0]
            cause = {"category":"data" if first["field"].startswith("db.") else "product",
                     "reason":cells[0]["summary"][:280], "source":"reviewed_flow",
                     "action":"对照首个不一致步骤的操作、响应与持久化记录，按原计划复跑"}
    if status != "skipped":
        version = loaded_version or case.versions.filter(version_no=case_version).first()
        data = (version.test_data if version else {}) or {}
        logs = data.get("log_checks") or log
        if logs:
            try:
                evidence["log_checks"] = list(_logs(case.project, logs))
            except (OSError, TypeError, ValueError) as exc:
                evidence["log_check_error"] = str(exc)[:300]
        checks = data.get("data_checks") or []
        if checks:
            if not isinstance(checks, list) or any(not isinstance(c, dict) or not c.get("sql") for c in checks):
                evidence["data_check_error"] = "数据断言缺少可执行查询"
            elif not dbcheck.dsn_for(case.project):
                evidence["data_check_error"] = "未配置被测数据库，无法验证数据断言"
            else:
                evidence["data_checks"] = dbcheck.run_checks(case.project, checks)
                if any(c.get("error") for c in evidence["data_checks"]):
                    evidence["data_check_error"] = "数据断言执行出错，请检查数据源和查询"
        for key, category, label in (("log", "product", "日志"), ("data", "data", "数据")):
            failed = [c for c in evidence.get(key + "_checks", []) if not c.get("error") and not c["passed"]]
            if failed and status == "passed":
                status = "failed"
                cause = {"category": category, "confidence": 0.8, "reason": f"{len(failed)} 条{label}断言未通过",
                         "action": f"核对{label}断言证据，修复后复跑"}
                evidence["output"] = cause["reason"] + "\n" + evidence["output"]
        incomplete = evidence.get("log_check_error") or evidence.get("data_check_error")
        if incomplete and status == "passed":
            status = "skipped"
            evidence["output"] = "[验证不完整] " + incomplete + "\n" + evidence["output"]
    return ExecutionResult.objects.create(
        run=run, testcase=case, testcase_version=case_version, code_version=code_version,
        requirement_refs=refs, status=status, evidence=evidence, attribution=cause)
