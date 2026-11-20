"""AI 真干活：需求→用例、失败归因（已在 executions.attribution）、缺陷分诊（含补丁建议）、覆盖计划。

原则：
- 大模型只做「结构化判断」，结果必须落库并可复核；失败一律回退规则版，不阻断主流程。
- 不臆造：提示词要求引用证据；补丁只做建议，绝不自动写盘。
"""
from __future__ import annotations

import json
import os
import re
from datetime import timedelta

from django.utils import timezone

from . import llm

def _chat_json(system: str, user: str, timeout: int = 120):
    """带一次重试：大模型偶发超时/空返回时，不让整条链路直接掉到规则版。"""
    for _ in range(2):
        result = llm.chat_json(system, user, timeout=timeout)
        if result:
            return result
    return None


CASE_SYSTEM = """你是资深测试工程师。把一条产品需求拆成可执行的测试用例。
要求：
1) 覆盖正向、异常、边界、权限四类（能覆盖几类就几类，不硬凑）；
2) 标题必须三段式：‘<被测对象> · <场景/条件> · <可观察预期>’，用「 · 」分隔；
3) 每条用例必须有可观察的期望结果，步骤具体到操作与数据；
4) 不臆造需求里没有的业务规则；不确定的写成「待确认」；
   如果知识库列出「被退回的用例」，不要重复同样的写法与错误；
5) 【平台与适配】里标为“未适配”的平台：步骤写清该平台的上手路径（安装/权限/后台），
   预期写“待平台适配后执行”，不要假装已经执行；
5.1) 如果【项目知识库】给出了相关数据表，为写操作补充 data_checks（每项指明表与断言）；
   只能使用知识库里出现的表名，没有表就不要编造；
6) 只输出 JSON，不要 markdown：
{"cases":[{"title":"同步码 · 输入超长码 · 拒绝绑定并提示长度限制","kind":"api|ui|app","priority":"P0|P1|P2",
 "preconditions":"...","steps":[{"action":"...","expected":"..."}],"tags":["正向"],
 "data_checks":[{"table":"public.tracks","assert":"同步后新增一行","expect_rows_min":1,
   "sql":"select count(*) from public.tracks where owner_token = 'X'"}]}]}
   注意：sql 只允许单条 SELECT；不确定就省略 sql（只做设计，不执行）。"""

TRIAGE_SYSTEM = """你是资深测试架构师，负责缺陷分诊。根据缺陷、证据、关联用例与需求，输出严格 JSON：
{"severity":"critical|major|minor|trivial",
 "priority":"P0|P1|P2|P3",
 "category":"product|data|environment|contract|security|performance",
 "root_cause":"一句话根因判断，必须引用证据",
 "impact":"影响面",
 "reproduce":"最短复现路径（命令或步骤）",
 "fix_plan":["步骤1","步骤2"],
 "patch":"可选：unified diff；没有足够信息就留空字符串"}
不要臆造证据里没有的文件或字段。"""

PLAN_SYSTEM = """你是测试负责人。给出覆盖缺口的补测计划，输出严格 JSON：
{"plan":[{"code":"REQ-xxx","why":"为什么先测它","cases":[{"title":"...","kind":"api|ui|app","priority":"P0|P1|P2"}]}]}
最多 10 条需求，每条给 1-3 条用例；只依据给到的需求标题与编号，不臆造细节。"""


# ---------------------------------------------------------------- 需求 → 用例
def _requirement_text(requirement) -> str:
    try:
        version = requirement.versions.get(version_no=requirement.current_version)
        return (version.content or "").strip()
    except Exception:
        return ""


def _fallback_cases(requirement) -> list[dict]:
    """规则版：四类用例骨架，保证 LLM 不可用时也有产出。"""
    base = requirement.title.split(" ", 1)[-1]
    steps = [{"action": f"按需求验证：{base}", "expected": "行为与需求描述一致"}]
    return [
        {"title": f"{base} · 正常流程", "kind": "api", "priority": "P0",
         "preconditions": "", "steps": steps, "tags": ["正向", "规则版"]},
        {"title": f"{base} · 异常输入", "kind": "api", "priority": "P1",
         "preconditions": "", "steps": [{"action": "构造非法/缺失参数调用", "expected": "返回明确错误码与提示，不 5xx"}],
         "tags": ["异常", "规则版"]},
        {"title": f"{base} · 边界值", "kind": "api", "priority": "P1",
         "preconditions": "", "steps": [{"action": "取长度/数值/时间的边界值调用", "expected": "边界内成功、越界被拒"}],
         "tags": ["边界", "规则版"]},
        {"title": f"{base} · 权限校验", "kind": "api", "priority": "P2",
         "preconditions": "准备无权限账号", "steps": [{"action": "用无权限账号访问", "expected": "403 或等价拒绝，且不泄露数据"}],
         "tags": ["权限", "规则版"]},
    ]


def generate_cases_for_requirement(requirement, *, create: bool = True, limit: int = 8, user=None) -> dict:
    text = _requirement_text(requirement)
    from apps.projects import knowledge as _kb
    kb_text, kb_refs = _kb.retrieve(requirement.project, f"{requirement.title}\n{text}")
    from apps.projects.platforms import platform_plan, infer_test_type
    plan = platform_plan(requirement.project, requirement)
    platform_block = (f"【平台与适配】项目平台：{('、'.join(plan['project_platforms']) or '未识别')}；"
                      f"本条需求涉及：{('、'.join(plan['platforms']) or '未识别')}；"
                      f"可执行：{('、'.join(plan['supported']) or '无')}；"
                      f"未适配：{('、'.join(plan['unsupported']) or '无')}（按需求标注，不要假装执行）")
    kb_version = ""
    try:
        snap = _kb.latest(requirement.project)
        kb_version = str(snap.version) if snap else ""
    except Exception:
        pass
    head = f"{platform_block}\n\n"
    user_prompt = (f"{kb_text}\n\n" if kb_text else "") + head + (
        f"需求编号：{requirement.code}\n标题：{requirement.title}\n内容：\n{text[:6000]}")
    data = _chat_json(CASE_SYSTEM, user_prompt)
    source = "llm"
    cases = []
    known_tables = set()
    try:
        snap_sec = (_kb.latest(requirement.project).sections or {})
        known_tables = {t.get("name") for t in (snap_sec.get("data_model") or [])}
    except Exception:
        pass
    if isinstance(data, dict) and isinstance(data.get("cases"), list):
        cases = [c for c in data["cases"] if isinstance(c, dict) and c.get("title")][:limit]
        for c in cases:
            checks = []
            for chk in (c.get("data_checks") or [])[:5]:
                if not isinstance(chk, dict):
                    continue
                table = str(chk.get("table") or "")
                assertion = str(chk.get("assert") or chk.get("assertion") or "").strip()
                if table not in known_tables or not assertion:
                    continue
                item = {"table": table, "assert": assertion[:300]}
                sql = str(chk.get("sql") or "").strip()
                if sql:
                    try:
                        from apps.executions.dbcheck import validate_sql
                        item["sql"] = validate_sql(sql)[:1000]
                        item["expect_rows_min"] = int(chk.get("expect_rows_min") or 1)
                    except Exception:
                        pass
                checks.append(item)
            c["data_checks"] = checks
    if not cases:
        cases = _fallback_cases(requirement)
        source = "rule"

    created = []
    if create:
        from apps.testcases.services import create_testcase
        for c in cases:
            kind = c.get("kind") if c.get("kind") in ("api", "ui", "app") else "api"
            steps = c.get("steps") or []
            if not isinstance(steps, list):
                steps = []
            tags = list(c.get("tags") or [])
            for p in plan["platforms"]:
                tag = f"platform:{p}"
                if tag not in tags:
                    tags.append(tag)
            test_type = infer_test_type((c.get("title") or "") + " " + text[:500])
            tags.append(f"类型:{test_type}")
            if plan["unsupported"]:
                tags.append("平台未适配")
            case = create_testcase(requirement.project, (c.get("title") or "AI 用例")[:120],
                                   kind=kind, user=user, steps=steps,
                                   preconditions=(c.get("preconditions") or "")[:500],
                                   requirement=requirement, origin=("llm" if source == "llm" else "rule"),
                                   tags=tags,
                                   status="needs_review" if plan["unsupported"] else "active")
            extra = {"knowledge_refs": kb_refs, "knowledge_version": kb_version,
                     "platforms": plan["platforms"], "platform_basis": plan["basis"],
                     "unsupported_platforms": plan["unsupported"], "test_type": test_type}
            checks = c.get("data_checks") or []
            if checks:
                extra["data_checks"] = checks
            if kb_refs or checks or plan["platforms"]:
                version = case.versions.order_by("-version_no").first()
                if version:
                    version.test_data = extra
                    version.save(update_fields=["test_data"])
            created.append({"id": case.id, "code": case.code, "title": case.title,
                            "kind": kind, "priority": c.get("priority", ""),
                            "tags": c.get("tags") or [], "knowledge_refs": kb_refs,
                            "data_checks": c.get("data_checks") or []})
    return {"requirement": {"id": requirement.id, "code": requirement.code},
            "cases": created if create else cases,
            "source": source, "model": llm.resolve_model() if llm.configured() else "",
            "knowledge_refs": kb_refs, "knowledge_version": kb_version,
            "platforms": plan["platforms"], "unsupported_platforms": plan["unsupported"],
            "count": len(created) if create else len(cases)}


# ---------------------------------------------------------------- 缺陷分诊
def _extract_file_hint(text: str) -> tuple[str, int] | None:
    """从证据里找「本地文件:行号」，用于给补丁提供上下文；找不到就不给补丁。"""
    for m in re.finditer(r"(/Users/[\w./\-\u4e00-\u9fa5]+?\.(?:py|js|ts|java|go|php|rb|cs|rs))(?::(\d+))?", text or ""):
        path, line = m.group(1), int(m.group(2) or 1)
        if os.path.isfile(path):
            return path, line
    return None


def _read_context(path: str, line: int, radius: int = 40) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            rows = fh.readlines()
    except OSError:
        return ""
    lo = max(0, line - radius - 1)
    hi = min(len(rows), line + radius)
    body = "".join(f"{i + 1:>5}  {rows[i]}" for i in range(lo, hi))
    return body[:12000]


def triage_defect(defect, *, use_llm: bool = True) -> dict:
    evidence = (defect.fix_suggestion or {})
    parts = [f"缺陷：{defect.code} {defect.title}", f"当前级别：{defect.severity} 状态：{defect.status}"]
    if evidence.get("summary"):
        parts.append("已有建议：" + str(evidence.get("summary")))
    for link in defect.case_links.select_related("testcase")[:5]:
        parts.append(f"触发用例：{link.testcase.code}《{link.testcase.title}》")
    for link in defect.requirement_links.select_related("requirement")[:5]:
        parts.append(f"关联需求：{link.requirement.code} {link.requirement.title}")
    from apps.projects import knowledge as _kb
    kb_text, kb_refs = _kb.retrieve(defect.project, " ".join(parts))
    if kb_text:
        parts.append(kb_text)
    hint = _extract_file_hint(json.dumps(evidence, ensure_ascii=False))
    context = ""
    if hint:
        context = f"\n\n可疑文件：{hint[0]}:{hint[1]}\n{_read_context(hint[0], hint[1])}"

    result = None
    if use_llm:
        result = _chat_json(TRIAGE_SYSTEM, "\n".join(parts) + context, timeout=120)
    source = "llm"
    if not isinstance(result, dict) or not result.get("severity"):
        source = "rule"
        result = {
            "severity": defect.severity,
            "priority": {"critical": "P0", "major": "P1", "minor": "P2", "trivial": "P3"}.get(defect.severity, "P2"),
            "category": "security" if (defect.title or "").startswith("[安全]") else "product",
            "root_cause": (evidence.get("summary") or "见证据")[:200],
            "impact": "待人工评估",
            "reproduce": "见触发用例与执行证据",
            "fix_plan": (evidence.get("steps") or [])[:5],
            "patch": "",
        }
    result["source"] = source
    result["knowledge_refs"] = kb_refs
    result["model"] = llm.resolve_model() if (use_llm and llm.configured()) else ""
    result["generated_at"] = timezone.now().isoformat()
    if hint:
        result["file_hint"] = f"{hint[0]}:{hint[1]}"
    defect.ai_triage = result
    defect.ai_triage_at = timezone.now()
    defect.save(update_fields=["ai_triage", "ai_triage_at", "updated_at"])
    return result


# ---------------------------------------------------------------- 覆盖计划
def coverage_plan(project, *, limit: int = 10, create_cases: bool = False, user=None) -> dict:
    from apps.requirements_mgmt.models import Requirement
    from apps.traceability.models import RequirementCaseLink

    covered = set(RequirementCaseLink.objects.filter(requirement__project=project)
                  .values_list("requirement_id", flat=True))
    by_id = {r.id: r for r in Requirement.objects.filter(project=project)}
    from apps.projects.risk import rank as _risk_rank
    risk_rows = _risk_rank(project, limit=10000)
    risk_by_id = {row["requirement"]["id"]: row for row in risk_rows}
    uncovered = [by_id[row["requirement"]["id"]] for row in risk_rows
                 if row["requirement"]["id"] not in covered and row["requirement"]["id"] in by_id]
    uncovered += [r for r in by_id.values() if r.id not in covered and r.id not in risk_by_id]
    total = len(by_id)
    sample = [{"code": r.code, "title": r.title,
               "risk": risk_by_id.get(r.id, {}).get("score", 0),
               "why": "；".join(risk_by_id.get(r.id, {}).get("reasons", [])[:3])}
              for r in uncovered[:200]]
    data = _chat_json(PLAN_SYSTEM,
                         f"项目：{project.name}\n需求总数：{total}，未覆盖：{len(uncovered)}\n"
                         f"未覆盖需求（编号+标题+风险分+原因）：\n" + json.dumps(sample, ensure_ascii=False),
                         timeout=120)
    plan = []
    source = "llm"
    if isinstance(data, dict) and isinstance(data.get("plan"), list):
        plan = [p for p in data["plan"] if isinstance(p, dict) and p.get("code")][:limit]
    if not plan:
        source = "rule"
        for r in uncovered[:limit]:
            reasons = risk_by_id.get(r.id, {}).get("reasons") or ["未覆盖"]
            plan.append({"code": r.code, "why": "；".join(reasons[:3]), "cases": [
                {"title": f"{r.title} · 冒烟", "kind": "api", "priority": "P1"}]})

    created = []
    if create_cases and plan:
        from apps.testcases.services import create_testcase
        by_code = {r.code: r for r in Requirement.objects.filter(project=project)}
        for item in plan:
            req = by_code.get(item.get("code"))
            if not req:
                continue
            for c in (item.get("cases") or [])[:3]:
                case = create_testcase(project, (c.get("title") or "补测用例")[:120],
                                       kind=c.get("kind") if c.get("kind") in ("api", "ui", "app") else "api",
                                       user=user, requirement=req,
                                       steps=[{"action": "按需求补测", "expected": "符合需求描述"}])
                created.append({"id": case.id, "code": case.code, "title": case.title})
    return {"total_requirements": total, "uncovered": len(uncovered),
            "coverage_rate": round((total - len(uncovered)) / total, 4) if total else 0,
            "plan": plan, "created": created, "source": source,
            "model": llm.resolve_model() if llm.configured() else ""}
