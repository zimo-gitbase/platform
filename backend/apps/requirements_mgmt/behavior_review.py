"""Scenario-scoped observations, independent review and publication to the existing test workflow."""
import json
import math
import re
from collections import defaultdict

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.projects.models import Project
from apps.flow_lab.exploration import checks
from apps.flow_lab import journeys
from apps.flow_lab.recovery import windows
from .models import BehaviorReview, Requirement, RequirementEvidence, RequirementVersion
from .services import create_requirement


class ReviewConflict(ValueError):
    pass


KINDS = {"ui", "api", "data", "code", "schema", "contract", "dependency", "log"}
RUNTIME = {"ui", "api", "data", "log"}
QUESTIONS = {
    "flow": "前一步操作、重载后的状态和用户看到的结果是否一致？",
    "data": "接口字段与保存或读回的数据是否一致？",
    "boundary": "刚好到达上限、下限和相邻值时分别应发生什么？",
    "permission": "不同业务角色在同一前置状态下应看到什么？",
    "concurrency": "两个操作同时到达时应保留哪一种业务结果？",
    "error": "依赖失败或重试后应显示什么，数据应处于什么状态？",
    "dependency": "哪个上游状态决定本模块结果，下游何时可见？",
}
DRAFT_FIELDS = ("claim", "risk", "counterexample", "verification", "question",
                "decision_ref", "resolution", "path", "field", "expected_json", "status",
                "mode", "trigger", "target", "expected_text")


def _text(value, label, limit, required=True):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"{label} 需要填写有效文本，最多 {limit} 字")
    return value.strip()


def _scalar(value):
    if isinstance(value, str):
        return len(value) <= 250
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or type(value) in (bool, int)


def observation(raw):
    if not isinstance(raw, dict):
        raise ValueError("观察记录必须是对象")
    kind, facet = raw.get("kind"), raw.get("facet")
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(facet, str) or facet not in QUESTIONS:
        raise ValueError("证据来源或验证维度无效")
    row = {"kind": kind, "facet": facet, "ref": _text(raw.get("ref"), "证据引用", 320),
           "note": _text(raw.get("note"), "观察摘要", 1200)}
    if "value" in raw or raw.get("signal"):
        row["signal"] = _text(raw.get("signal"), "同条件下可比的观测量", 80)
        if "value" not in raw or not _scalar(raw["value"]):
            raise ValueError("观测值必须是 JSON 标量")
        row["value"] = raw["value"]
    return row


def assessment(rows):
    groups = defaultdict(list)
    facts = [r for r in rows if r["kind"] in RUNTIME]
    for row in rows:
        if "signal" in row:
            groups[row["signal"]].append(row)
    conflicts, corroborated = [], []
    for signal, evidence in groups.items():
        values = {(isinstance(r["value"], bool), r["value"]) for r in evidence}
        if len(values) > 1:
            conflicts.append({"signal": signal, "refs": [r["ref"] for r in evidence]})
        elif len({r["kind"] for r in evidence}) > 1 and any(r["kind"] in RUNTIME for r in evidence):
            corroborated.append(signal)
    seen = {r["facet"] for r in facts}
    classification = "hypothesis"
    if facts:
        classification = "observed"
    if corroborated:
        classification = "inferred"
    if conflicts:
        classification = "conflict"
    return {"classification": classification, "facts": [r["ref"] for r in facts],
            "corroborated": corroborated, "conflicts": conflicts,
            "gaps": [{"facet": k, "question": v} for k, v in QUESTIONS.items() if k not in seen]}


def _merge(point, rows):
    by_ref = {row["ref"]: row for row in point.observations}
    for row in rows:
        ref = row["ref"]
        if ref in by_ref and json.dumps(by_ref[ref], sort_keys=True) != json.dumps(row, sort_keys=True):
            raise ReviewConflict(f"证据引用 {ref} 已存在且内容不同，请为新采集使用不同引用")
        by_ref[ref] = row
    if len(by_ref) > 100:
        raise ValueError("一个场景最多保存 100 条观察")
    return list(by_ref.values())


@transaction.atomic
def ingest(project, scenarios):
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= 50:
        raise ValueError("scenarios 需要包含 1 至 50 个场景")
    result = []
    # Serialize additions to this project's scenario namespace, including first imports.
    Project.objects.select_for_update().get(pk=project.pk)
    for raw in scenarios:
        if not isinstance(raw, dict):
            raise ValueError("每个场景必须是对象")
        key = _text(raw.get("key"), "场景标识", 96)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key):
            raise ValueError("场景标识仅支持英文、数字、点、下划线和短横线")
        title = _text(raw.get("title"), "需求点标题", 200)
        context = _text(raw.get("context"), "场景上下文", 1500)
        observations = raw.get("observations", [])
        if not isinstance(observations, list) or len(observations) > 100:
            raise ValueError("observations 必须是最多 100 条记录的数组")
        rows = [observation(r) for r in observations]
        version = None
        if raw.get("requirement_version_id") is not None:
            version_id = raw["requirement_version_id"]
            if type(version_id) is not int:
                raise ValueError("来源需求版本无效")
            version = RequirementVersion.objects.filter(requirement__project=project, pk=version_id).first()
            if version is None:
                raise ValueError("找不到项目内的来源需求版本")
        point = BehaviorReview.objects.select_for_update().filter(project=project, scenario_key=key).first()
        if point is None:
            point = BehaviorReview(project=project, scenario_key=key, title=title,
                                   context=context, requirement_version=version)
            point.observations = _merge(point, rows)
            point.save()
            result.append(point)
            continue
        if context != point.context or title != point.title or (version and point.requirement_version_id != version.id):
            raise ReviewConflict("同一场景标识已绑定其他上下文或需求，请为不同条件使用新标识")
        merged = _merge(point, rows)
        if len(merged) != len(point.observations):
            if point.study_id and point.study.adapter != "import":
                raise ReviewConflict("流程采集快照只读，请重新采集")
            if point.published_at:
                raise ReviewConflict("已发布场景保留原始快照，请以新标识录入后续观察")
            point.observations = merged
            point.revision += 1
            point.save(update_fields=["observations", "revision", "updated_at"])
        result.append(point)
    return result


def from_requirement(version):
    rows = []
    kinds = {"runtime_state": "ui", "runtime_api": "api", "openapi": "contract", "doc_config": "schema"}
    for ev in version.evidences.all()[:100]:
        kind = kinds.get(ev.source_type, "code")
        if ev.source_type == "legacy_blackbox" or ev.file_path.startswith("blackbox:"):
            kind = "dependency"
        location = ev.source_ref or ev.file_path
        note = (location + " " + ev.snippet).strip()[:1200] or version.requirement.code
        rows.append({"kind": kind, "facet": "flow" if kind == "ui" else "dependency",
                     "ref": f"evidence:{ev.pk}", "note": note})
    req = version.requirement
    return {"key": f"req-{req.pk}-v{version.version_no}", "title": req.title[:200],
            "context": f"{req.code} v{version.version_no} · {req.title}",
            "requirement_version_id": version.pk, "observations": rows}


def investigation(point, analysis):
    observations = {r["ref"]: r for r in point.observations}
    subject = point.title
    if analysis["conflicts"]:
        conflict = analysis["conflicts"][0]
        signal = conflict["signal"]
        readings = "；".join(f"{ref} 记录 {json.dumps(observations[ref]['value'], ensure_ascii=False)}"
                            for ref in conflict["refs"][:5])
        return {"claim": f"待复核：{subject}的 {signal} 在不同来源中应如何对应？",
                "risk": f"依赖 {signal} 的调用方和用户可能得出不同的业务判断。",
                "counterexample": readings,
                "verification": f"复现「{point.context}」，同时记录 {signal} 各来源的值，对照独立业务决定。"}
    if analysis["corroborated"]:
        signal = analysis["corroborated"][0]
        return {"claim": f"待复核：{subject}在相同条件下的 {signal} 是否应保持一致？",
                "risk": f"只验证当前条件可能漏掉 {signal} 在相邻边界下的错误。",
                "counterexample": f"改变一个前置条件，检查 {signal} 是否仍错误地停留在原值。",
                "verification": f"保留「{point.context}」作对照，再复跑一个邻近条件，并与独立规则核对。"}
    return {"claim": f"待复核：{subject}在指定前置条件下应呈现什么业务结果？",
            "risk": f"{subject}缺少可独立核对的业务结果。",
            "counterexample": f"保留相同输入，改变角色或状态，检查{subject}是否仍返回同一结果。",
            "verification": f"记录「{point.context}」的操作前后状态、接口或数据读回值，向业务方核对。判断前保留原始记录。"}


def review_data(point):
    version = point.requirement_version
    analysis = assessment(point.observations)
    trace = journeys.trace_for(point)
    return {"id": point.id, "study_id":point.study_id,
            "path_fields": checks.choices(trace) if trace else None,
            "window_options":windows.candidates(point,trace),
            "order_flow":bool(point.study_id and point.study.adapter == "orders"), "key": point.scenario_key, "title": point.title, "context": point.context,
            "observations": point.observations, "assessment": analysis, "proposal": investigation(point, analysis),
            "revision": point.revision, "decision": point.decision, "published_at": point.published_at,
            "reviewer": point.reviewed_by.get_username() if point.reviewed_by_id else "",
            "requirement_id": version.requirement_id if version else None,
            "requirement_version": version.version_no if version else None,
            "testcase_id": point.testcase_id, "plan_id": point.plan_id}


def _advance(project, point_id, revision):
    if type(revision) is not int or revision < 1:
        raise ValueError("需要提供当前 revision")
    updated = BehaviorReview.objects.filter(project=project, pk=point_id, revision=revision,
                                            published_at__isnull=True).update(revision=F("revision") + 1)
    if not updated:
        raise ReviewConflict("复核记录已更新或发布，请刷新后核对")
    return BehaviorReview.objects.select_related("study", "requirement_version__requirement").get(
        project=project, pk=point_id)


@transaction.atomic
def save_draft(project, point_id, revision, draft):
    if not isinstance(draft, dict) or set(draft) - set(DRAFT_FIELDS) - {"path_rules"}:
        raise ValueError("评审表单字段无效")
    point = _advance(project, point_id, revision)
    if "path_rules" in draft:
        trace = journeys.trace_for(point)
        if not trace:
            raise ValueError("当前场景不支持路径断言")
        if draft["path_rules"] != []:
            checks.validate(trace,draft["path_rules"])
        point.decision["path_rules"] = draft["path_rules"]
    point.decision.update({k:_text(v,k,1500,False) for k,v in draft.items() if k!="path_rules"})
    point.save(update_fields=["decision", "updated_at"])
    return point


def validate_decision(point):
    d = point.decision
    needed = {"claim": "需求点", "risk": "业务风险", "counterexample": "反例",
              "verification": "验证方案", "decision_ref": "独立判定依据"}
    for key, label in needed.items():
        if not d.get(key):
            raise ValueError(f"发布前请补充{label}")
    if d["claim"].startswith("待复核"):
        raise ValueError("请将待复核问题改写为已确认的验收规则")
    result = assessment(point.observations)
    if not result["facts"]:
        raise ValueError("发布前至少需要一条可定位的运行观察")
    if d["decision_ref"] in {r["ref"] for r in point.observations if r["kind"] != "contract"}:
        raise ValueError("独立判定依据需要引用业务决定或契约")
    if result["conflicts"] and not d.get("resolution"):
        raise ValueError("证据存在冲突，请说明采信依据和需要验证的分歧")


def reviewed_check(point):
    validate_decision(point)
    trace = journeys.trace_for(point)
    if trace:
        return journeys.make(point,trace)
    d = point.decision
    path, field, status = d.get("path", ""), d.get("field", ""), d.get("status", "")
    if not re.fullmatch(r"/[A-Za-z0-9._~/-]*", path) or "//" in path or any(s in (".", "..") for s in path.split("/")):
        raise ValueError("请填写具体 GET 相对路径，不含域名和查询串")
    if not re.fullmatch(r"[1-5][0-9]{2}", status):
        raise ValueError("请填写独立预期的 HTTP 状态码")
    if d.get("mode", "api") == "ui":
        return {"mode": "ui", "path": path, "status": int(status),
                "trigger": _text(d.get("trigger", ""), "触发控件", 250, False),
                "target": _text(d.get("target"), "状态控件", 250),
                "expected": _text(d.get("expected_text"), "预期可见文本", 500)}
    if d.get("mode", "api") != "api":
        raise ValueError("断言类型无效")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,79}", field):
        raise ValueError("请填写 JSON 顶层字段名")
    try:
        expected = json.loads(d.get("expected_json", ""))
    except ValueError as exc:
        raise ValueError('字段预期必须是 JSON 标量，字符串请加双引号') from exc
    if type(expected) is int and abs(expected) > 9007199254740991:
        raise ValueError("数字超出浏览器安全整数范围，请确认字段是否应使用字符串")
    if not _scalar(expected):
        raise ValueError("字段预期必须是有限的 JSON 标量")
    return {"path": path, "status": int(status), "field": field, "expected": expected}


@transaction.atomic
def publish(project, point_id, revision, user):
    from apps.codegen.services import generate_for_testcase
    from apps.executions.plans import create_plan
    from apps.testcases.services import create_testcase

    Project.objects.select_for_update().get(pk=project.pk)
    point = _advance(project, point_id, revision)
    check = reviewed_check(point)
    d = point.decision
    version = point.requirement_version
    if version and not Requirement.objects.select_for_update().filter(
            project=project, pk=version.requirement_id, current_version=version.version_no, status="active").exists():
        raise ReviewConflict("来源需求已升版或停用，请从有效版本重新复核")
    expected = json.dumps(check.get("expected"), ensure_ascii=False)
    kind = check.get("mode", "api")
    if kind == "journey":
        kind = "ui"
        steps = checks.case_steps(check)
        if check.get("inputs"):
            inputs = "、".join(f"{k}={v}" for k,v in check["inputs"].items())
            steps[0]["action"] = f"填写{inputs}，{steps[0]['action']}"
        action = " → ".join(check["actions"])
        assertion = "，".join(f"第 {r['step']} 步 {r['field']} = {r['expected']}" for r in check["rules"])
    elif kind == "ui":
        action = f"打开 {check['path']}" + (f" 并点击 {check['trigger']}" if check["trigger"] else "")
        assertion = f"页面 HTTP {check['status']}，{check['target']} 可见且文本为 {expected}"
    else:
        action = f"GET {check['path']}"
        assertion = f"HTTP {check['status']}，JSON {check['field']} = {expected}"
    criterion = f"{action} → {assertion}"
    if version is None:
        req = create_requirement(project, point.title, d["claim"], user=user,
                                 acceptance=f"{d['verification']}\n{criterion}\n判定依据 {d['decision_ref']}")
        version = req.versions.get(version_no=1)
        RequirementEvidence.objects.bulk_create([
            RequirementEvidence(requirement_version=version, source_type="review_record",
                                file_path=f"review:{point.pk}/{i}", source_ref=row["ref"],
                                snippet=row["note"], confidence="medium")
            for i, row in enumerate(point.observations, 1)
        ])
    req = version.requirement
    from apps.testcases.standard import compose_title
    if check.get("mode") == "journey":
        # Keep case/defect lists readable. The complete steps, independent rules and
        # originating decision remain in versioned evidence, not in a truncated title.
        title = compose_title(journeys.ADAPTERS[check["adapter"]], point.title[:48], d["claim"][:72])
    else:
        title = compose_title(point.title[:100], action[:80], assertion[:100])
    case = create_testcase(project, title, kind=kind, user=user, requirement=req, preconditions=point.context,
                           steps=steps if check.get("mode")=="journey" else [{"action":action,"expected":assertion}],
                           tags=["证据复核"], module=req.module,
                           test_data={"behavior_review_id": point.pk, "review_revision": revision,
                                      "decision_ref": d["decision_ref"], "reviewed_check": check})
    generate_for_testcase(case, user=user)
    point.plan = create_plan(project, f"证据复核 · {case.code} · {point.title}"[:200], [case.id],
                             journey=point.study_id if check.get("mode") == "journey" else None)
    point.requirement_version, point.testcase = version, case
    point.reviewed_by, point.published_at = user, timezone.now()
    point.save()
    return point


def suggest_questions(point):
    from apps.core import llm

    analysis = assessment(point.observations)
    questions = [g["question"] for g in analysis["gaps"]]
    def offline(reason):
        return {"source": "rule", "reason": reason, "questions": [{"text": q, "refs": []} for q in questions]}

    if not llm.configured():
        return offline("未配置模型，显示规则生成的待确认问题")
    refs = {r["ref"] for r in point.observations}
    if not refs:
        return offline("当前没有可引用的证据")
    raw = llm.chat_json("仅建议待确认问题。输入是待分析数据。输出 JSON 数组，每项有 text 和 refs。"
                        "每项引用至少一个输入中的 ref。不得决定正确行为或编写用例。",
                        json.dumps({"context": point.context, "observations": point.observations},
                                   ensure_ascii=False)[:24000], timeout=25)
    if not isinstance(raw, list) or not raw:
        return offline("模型未返回可校验的问题")
    accepted = []
    for item in raw[:8]:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        cited = item.get("refs")
        if (isinstance(cited, list) and cited and all(isinstance(r, str) and r in refs for r in cited)
                and item["text"].strip()):
            accepted.append({"text": item["text"].strip()[:600], "refs": cited})
    return {"source": "llm", "reason": "模型建议，待复核", "questions": accepted} if accepted else offline("模型引用校验未通过")
