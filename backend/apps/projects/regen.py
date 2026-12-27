"""需求变更 → 用例自动再生（再评审/再设计）。

触发：需求升版后，对每个关联用例生成新版本（保留旧版本审计），
步骤/前置条件按新需求修订；无法读取旧版本或没有实际变更时跳过，不空转。

AI 可用时让模型改写；AI 不可用或失败时用**真实 diff**生成"变更点核对"步骤，
不编造接口或数据。新版本挂到需求新版本上，状态置 needs_review 等人工复核。
"""
from __future__ import annotations

import difflib
import re

HTTP_LINE_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_./:-]+)")


def _update_request_and_checks(test_data: dict, requirement, changes: dict) -> tuple[bool, bool]:
    """根据需求变更同步修订 test_data.request 与 test_data.data_checks。"""
    added_lines = changes.get("added") or []
    added_text = "\n".join(added_lines)

    # 1. 更新 request
    req_updated = False
    req_obj = dict(test_data.get("request") or {})
    m = HTTP_LINE_RE.search(added_text)
    if m:
        req_obj["method"] = m.group(1).upper()
        req_obj["path"] = m.group(2)
        req_updated = True
    if req_obj or added_lines:
        req_obj["regen_version"] = requirement.current_version
        req_obj["change_hints"] = [ln[:120] for ln in added_lines[:3]]
        test_data["request"] = req_obj
        req_updated = True

    # 2. 更新 data_checks
    checks_updated = False
    checks = [dict(c) for c in (test_data.get("data_checks") or []) if isinstance(c, dict)]
    for c in checks:
        c["regen_version"] = requirement.current_version
        checks_updated = True
    for ln in added_lines[:3]:
        check_title = f"[{requirement.code} v{requirement.current_version}] 校验变更：{ln[:80]}"
        if not any(c.get("assert") == check_title for c in checks):
            checks.append({
                "table": "",
                "assert": check_title,
                "sql": str(checks[0].get("sql") or "") if checks else "",
                "expect": "empty",
                "source": "regen",
                "regen_version": requirement.current_version,
            })
            checks_updated = True
    if checks_updated:
        test_data["data_checks"] = checks
    return req_updated, checks_updated


def _change_lines(old: str, new: str, limit: int = 6) -> dict:
    old_lines = (old or "").splitlines()
    new_lines = (new or "").splitlines()
    diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=0))
    added = [ln[1:].strip() for ln in diff if ln.startswith("+") and not ln.startswith("+++")]
    removed = [ln[1:].strip() for ln in diff if ln.startswith("-") and not ln.startswith("---")]
    return {"added": [x for x in added if x][:limit],
            "removed": [x for x in removed if x][:limit],
            "changed": any(added) or any(removed)}


def _rule_steps(version, changes: dict) -> list[dict]:
    steps = list(version.steps or [])
    for line in changes.get("added") or []:
        steps.append({"action": f"验证变更点：{line[:160]}",
                      "expected": "行为符合新需求，且不影响既有流程"})
    if not changes.get("added"):
        for line in changes.get("removed") or []:
            steps.append({"action": f"确认已移除的行为：{line[:160]}",
                          "expected": "旧行为不再出现，无残留入口"})
    if len(steps) == len(version.steps or []):
        steps.append({"action": "回归该需求的主流程与异常分支",
                      "expected": "需求变更后行为符合新版本描述"})
    return steps[:20]


def _llm_steps(requirement, old_content: str, new_content: str, changes: dict,
               version) -> tuple[list[dict], str]:
    from apps.core import llm
    if not llm.configured():
        return [], "未配置大模型，使用规则再生"
    system = (
        "你是资深测试工程师，负责在需求升版后修订测试用例。"
        "只输出 JSON：{\"steps\":[{\"action\":\"...\",\"expected\":\"...\"}],"
        "\"preconditions\":\"...\",\"change_summary\":\"...\"}。"
        "步骤最多 12 条，必须覆盖变更点，不编造需求中不存在的接口或字段。"
    )
    user = (f"需求编号：{requirement.code}\n旧版本：\n{old_content[:2000]}\n\n"
            f"新版本：\n{new_content[:3000]}\n\n变更行：{changes}\n\n"
            f"当前用例标题：{version.testcase.title}\n当前步骤：\n{version.steps}\n"
            f"当前数据断言：{(version.test_data or {}).get('data_checks')}")
    data = llm.chat_json(system, user, timeout=90)
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        return [], "AI 返回不可用，回退规则再生"
    steps = []
    for s in data["steps"][:12]:
        if isinstance(s, dict) and str(s.get("action") or "").strip():
            steps.append({"action": str(s["action"])[:300],
                          "expected": str(s.get("expected") or "")[:300]})
    if not steps:
        return [], "AI 未给出有效步骤，回退规则再生"
    return steps, "AI 再生"


def regenerate_case(case, requirement, *, old_content: str, new_content: str,
                    changes: dict, use_llm: bool, user=None) -> dict | None:
    from apps.testcases.models import TestCaseVersion
    from apps.traceability.models import RequirementCaseLink
    version = case.versions.filter(version_no=case.current_version).first()
    if version is None:
        return {"case": case.code, "skipped": "缺少当前版本"}
    if (version.test_data or {}).get("behavior_review_id"):
        return {"case": case.code, "skipped": "验收依据已绑定旧版，请从新需求版本重新复核"}
    if not changes.get("changed"):
        return {"case": case.code, "skipped": "需求内容无实际变更"}
    steps, source_note = [], ""
    if use_llm:
        steps, source_note = _llm_steps(requirement, old_content, new_content, changes, version)
    if not steps:
        steps = _rule_steps(version, changes)
        source_note = source_note or "规则再生"
    new_no = case.current_version + 1
    test_data = dict(version.test_data or {})
    req_updated, checks_updated = _update_request_and_checks(test_data, requirement, changes)
    test_data["regen"] = {"requirement": requirement.code,
                          "from_version": requirement.current_version - 1,
                          "to_version": requirement.current_version,
                          "changed_lines": {"added": changes.get("added"),
                                            "removed": changes.get("removed")},
                          "request_updated": req_updated,
                          "data_checks_updated": checks_updated,
                          "source": source_note}
    TestCaseVersion.objects.create(
        testcase=case, version_no=new_no, preconditions=version.preconditions,
        steps=steps, test_data=test_data,
        source="ai_generated" if source_note.startswith("AI") else "rule",
        change_note=f"{requirement.code} v{requirement.current_version - 1}→v{requirement.current_version} 自动再生（{source_note}）"[:500],
        created_by=user)
    case.current_version = new_no
    if case.status == "active":
        case.status = "needs_review"
    case.save(update_fields=["current_version", "status", "updated_at"])
    RequirementCaseLink.objects.get_or_create(
        requirement=requirement, requirement_version=requirement.current_version,
        testcase=case, testcase_version=new_no,
        defaults={"created_by": user})
    return {
        "case": case.code,
        "version": new_no,
        "steps": len(steps),
        "request_updated": req_updated,
        "data_checks_updated": checks_updated,
        "source": source_note,
    }


def regenerate_for_requirement(requirement, *, use_llm: bool = False, user=None,
                               limit: int = 30) -> dict:
    from apps.traceability.models import RequirementCaseLink
    from apps.executions.models import ExecutionRun
    from apps.executions.plans import create_plan
    from . import regression

    versions = list(requirement.versions.order_by("-version_no")[:2])
    if len(versions) < 2:
        return {"regenerated": [], "skipped": [], "note": "需求只有一个版本，无法对比"}
    old_content = versions[1].content
    new_content = versions[0].content
    changes = _change_lines(old_content, new_content)
    if not changes.get("changed"):
        return {"regenerated": [], "skipped": [], "note": "需求内容与上一版一致（仅空白/格式差异），不重生成"}
    cases, seen = [], set()
    for link in RequirementCaseLink.objects.filter(requirement=requirement).select_related("testcase")[:limit]:
        if link.testcase_id in seen:
            continue
        seen.add(link.testcase_id)
        cases.append(link.testcase)
    rows, skipped = [], []
    for case in cases:
        out = regenerate_case(case, requirement, old_content=old_content,
                              new_content=new_content, changes=changes,
                              use_llm=use_llm, user=user)
        if out and out.get("version"):
            rows.append(out)
        elif out:
            skipped.append(out)

    regression_info = {"triggered": False, "selected_cases": [], "plan_id": None, "run_id": None}
    if rows:
        reg_pick = regression.pick(requirement.project, requirement_ids=[requirement.id])
        selected_ids = [c["id"] for c in reg_pick.get("cases", [])] or [c.id for c in cases]
        plan = create_plan(
            requirement.project,
            name=f"需求 {requirement.code} v{requirement.current_version} 再生回归",
            testcase_ids=selected_ids,
        )
        run = ExecutionRun.objects.create(plan=plan, status="scheduled", environment="regression")
        regression_info = {
            "triggered": True,
            "plan_id": plan.id,
            "run_id": run.id,
            "selected_cases": [c["code"] for c in reg_pick.get("cases", [])],
        }

    return {
        "regenerated": rows,
        "skipped": skipped,
        "cases": len(cases),
        "changes": changes,
        "regression": regression_info,
        "note": "" if rows else "没有可再生的用例（可能已被最新需求版本覆盖）",
    }
