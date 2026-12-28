"""Bind a formal replay to the published review, the selected code and the actual capture.

The JUnit result and a self-consistent .flow.json are not enough: they must be
from the approved script, for this case, this target and these exact assertions.
Generic (non-lab) tests still use their ordinary language-specific runner.
"""
from dataclasses import dataclass
import json

from apps.flow_lab import journeys, oracle, probe
from apps.flow_lab.exploration import checks
from apps.requirements_mgmt.models import BehaviorReview

MODES = ("flow", "journey")


def _same(left, right):
    # Python considers True == 1; these are different business values.
    return json.dumps(left, ensure_ascii=False, sort_keys=True, allow_nan=False) == json.dumps(
        right, ensure_ascii=False, sort_keys=True, allow_nan=False)


def incomplete(reason):
    return {"passed": False, "skipped": True, "exit_code": None,
            "output": "[冻结重放不完整，未判定业务结果] " + reason}


@dataclass(frozen=True)
class Binding:
    mode: str
    check: dict | None = None
    error: str = ""


def binding(case, case_version, content, *, journey_study=None, plan_item=None):
    """Load the independent published source even if someone edited away the script marker."""
    data = case_version.test_data if case_version and isinstance(case_version.test_data, dict) else {}
    saved = data.get("reviewed_check")
    supplied_mode = saved.get("mode", "") if isinstance(saved, dict) else ""
    point = (BehaviorReview.objects.filter(testcase=case, project_id=case.project_id,
                                            published_at__isnull=False, study__isnull=False)
             .select_related("study", "requirement_version__requirement").first())
    adapter = point.study.adapter if point else ""
    source_mode = "flow" if adapter == "orders" else "journey" if adapter in journeys.ADAPTERS else ""
    mode = source_mode or ("journey" if journey_study else "") or (
        supplied_mode if supplied_mode in MODES else "") or (
        "journey" if content.startswith(checks.MARKER) else "flow" if content.startswith(oracle.MARKER) else "")
    if not mode:
        return None
    try:
        if (not source_mode or not case_version or case_version.testcase_id != case.pk
                or point.study.project_id != case.project_id or not _same(data.get("behavior_review_id"), point.pk)
                or (journey_study and not _same(point.study_id, journey_study))):
            raise ValueError("用例版本没有对应的已发布业务复核")
        # Single-path publication records the last approved draft revision; batch
        # publication records the post-publication revision (legacy conventions).
        revision = point.revision - 1 if mode == "journey" else point.revision
        if not _same(data.get("review_revision"), revision):
            raise ValueError("冻结用例的复核版本不一致")
        req = point.requirement_version
        if not req or req.requirement.project_id != case.project_id:
            raise ValueError("已发布的需求版本或项目关联不完整")
        if plan_item is not None:
            required = {"id": req.requirement_id, "code": req.requirement.code, "version": req.version_no}
            refs = plan_item.get("requirement_refs")
            if (plan_item.get("code") != case.code or not _same(plan_item.get("testcase_version"), case_version.version_no)
                    or not isinstance(refs, list) or not any(_same(r, required) for r in refs)):
                raise ValueError("计划的冻结用例或来源需求版本不一致")
        if mode == "journey":
            expected = journeys.make(point, journeys.trace_for(point))
        else:
            if point.study.fingerprint != probe.version() or point.study.pk != data.get("flow_study"):
                raise ValueError("冻结订单执行器或来源版本不一致")
            trace = next((t for t in point.study.traces
                          if f"flow-{point.study_id}-{t['key']}" == point.scenario_key), None)
            if not trace:
                raise ValueError("缺少复核时的原始路径")
            expected = oracle.make_check(trace, point.study.draft[trace["key"]])
        if not _same(saved, expected) or data.get("decision_ref") != expected["decision_ref"]:
            raise ValueError("用例中的预期与已发布的业务复核不一致")
        return Binding(mode, expected)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        return Binding(mode, error=str(exc))


def matches_cell(check, cell, target):
    """Pure result identity check; suitable for both isolated test files and a batch."""
    from .services import _validated_flow
    if not _validated_flow(cell):
        return False
    if check["mode"] == "journey":
        if target not in checks.TARGETS or cell.get("build") != target:
            return False
        compared = check.keys()
    else:
        if target not in {"order://" + b for b in probe.shop.BUILDS} or cell.get("build") != target[8:]:
            return False
        compared = ("scenario", "version", "decision_ref", "rules")
        if not _same(check["actions"], [
                {k: s.get(k) for k in ("action", "role", "outage")} for s in cell["steps"]]):
            return False
    return all(k in cell and _same(cell[k], check[k]) for k in compared)


def run_bound(case, bound, content, language, target, run):
    """Never submit an edited script to the runner and then trust the result."""
    if bound is None:
        return run()
    if bound.error:
        return incomplete(bound.error)
    check = bound.check
    renderer = journeys.render if bound.mode == "journey" else oracle.render
    if language != "py" or renderer(case.code, check) != content:
        return incomplete("脚本或执行语言与已复核的工件不一致，请重新复核")
    if (target not in (checks.TARGETS if bound.mode == "journey" else
                       {"order://" + b for b in probe.shop.BUILDS})):
        return incomplete("运行目标不是该复核允许的隔离版本")
    outcome = run()
    if outcome.get("skipped"):
        return incomplete(str(outcome.get("output") or "执行未完成"))
    name = case.code.lower().replace("-", "_")
    flows = outcome.get("flows")
    try:
        if not isinstance(flows, dict) or set(flows) != {name} or not matches_cell(check, flows[name], target):
            raise ValueError("实际记录的用例、目标、路径、证据或断言与冻结复核不一致")
        cell = flows[name]
        failed = bool(cell["differences"])
        if (outcome.get("passed") is not (not failed) or type(outcome.get("exit_code")) is not int or
                outcome["exit_code"] != int(failed)):
            raise ValueError("执行状态与实际断言结果不一致")
        if check.get("adapter") == journeys.tickets.ADAPTER:
            from apps.flow_lab.crossmodule.evidence import summarize
            # This is a display projection, not another source of business truth.
            cell = {**cell, "steps": [{**s, "consistency": summarize(s)} for s in cell["steps"]]}
            outcome = {**outcome, "flows": {name: cell}}
        return outcome
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        return incomplete(str(exc))
