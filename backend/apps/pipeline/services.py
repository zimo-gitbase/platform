"""一键全流程编排 + AI 测试主管。

八阶段固定顺序串行执行，每阶段失败不中断后续阶段；终局按规则裁决
pass / conditional / fail，收尾自动生成一份主管简报（LLM 优先、规则回退）。
各阶段只调用既有域服务，不重写任何引擎逻辑。
"""
from __future__ import annotations

import json
import threading

import requests
from django.db import connection
from django.utils import timezone

from apps.core import llm
from apps.requirements_mgmt.casegen import generate_cases_for_requirement
from apps.codegen.services import generate_for_testcase
from apps.executions.plans import create_plan, run_plan
from apps.projects.fuzz import run_fuzz, serialize as fuzz_serialize
from apps.perf.services import run_perf_check, serialize as perf_serialize
from apps.secscan.services import run_security_scan, serialize as sec_serialize
from apps.chaos.services import run_chaos, serialize as chaos_serialize

from .models import PipelineRun, SupervisorBrief

STAGE_DEFS = [
    ("env_check", "环境自检"),
    ("prepare_cases", "需求与用例准备"),
    ("generate_code", "代码生成"),
    ("execute_plan", "执行测试计划"),
    ("fuzz", "接口 Fuzz"),
    ("security", "安全扫描"),
    ("perf", "性能检查"),
    ("chaos", "故障演练"),
]
STAGE_NAMES = dict(STAGE_DEFS)

VERDICT_LABEL = {"pass": "通过", "conditional": "有条件通过", "fail": "不通过"}


def serialize(run: PipelineRun) -> dict:
    return {
        "id": run.id, "project": run.project_id, "name": run.name,
        "status": run.status, "verdict": run.verdict,
        "config": run.config, "stages": run.stages, "summary": run.summary,
        "ai_brief": run.ai_brief, "ai_model": run.ai_model,
        "created_by": run.created_by.username if run.created_by_id else None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def serialize_brief(brief: SupervisorBrief) -> dict:
    return {
        "id": brief.id, "project": brief.project_id,
        "pipeline_run": brief.pipeline_run_id,
        "content": brief.content, "model": brief.model, "source": brief.source,
        "created_by": brief.created_by.username if brief.created_by_id else None,
        "created_at": brief.created_at.isoformat() if brief.created_at else None,
    }


# ---------------- 阶段启用与骨架 ----------------

def _stage_enabled(key: str, config: dict) -> bool:
    if key == "env_check":
        return bool(config.get("env_check", True))
    if key == "prepare_cases":
        return bool(config.get("prepare_cases", True))
    if key == "generate_code":
        return bool(config.get("auto_code", False))
    if key == "execute_plan":
        return bool(config.get("execute_plan", True))
    if key == "fuzz":
        return bool(config.get("fuzz", False)) and bool(config.get("base_url"))
    if key == "security":
        return bool(config.get("security_engines"))
    if key == "perf":
        return bool(config.get("perf_target"))
    if key == "chaos":
        return bool(config.get("chaos_target"))
    return False


def _stages_skeleton() -> list[dict]:
    return [{"key": key, "name": name, "status": "pending", "summary": {},
             "note": "", "started_at": None, "finished_at": None}
            for key, name in STAGE_DEFS]


# ---------------- 阶段间健康门禁 ----------------

def _target_alive(url: str, timeout: int = 5) -> tuple[bool, str]:
    """目标探活：服务还在响应即算活着（2xx/3xx/4xx 都算，说明进程在）；
    只有连接失败/超时/5xx 算不活。无 url 时返回活着（本阶段不依赖外部目标）。"""
    if not url:
        return True, ""
    try:
        resp = requests.get(url, timeout=timeout)
        if resp.status_code < 500:
            return True, f"HTTP {resp.status_code}"
        return False, f"HTTP {resp.status_code}"
    except requests.RequestException as exc:
        return False, str(exc)[:200]


# 门禁阶段 -> 取目标地址的 config 键
_GATED_TARGETS = {"execute_plan": "base_url", "perf": "perf_target", "chaos": "chaos_target"}


# ---------------- 各阶段实现（只调用既有域服务） ----------------

def _stage_env_check(project, config, user) -> dict:
    from apps.projects.views import collect_environment_checks
    checks = collect_environment_checks(config.get("base_url", ""))
    abnormal = [c["name"] for c in checks if not c.get("ok")]
    return {"total": len(checks), "passed": len(checks) - len(abnormal),
            "abnormal": len(abnormal), "abnormal_names": abnormal}


def _stage_prepare_cases(project, config, user) -> dict:
    from django.db.models import Count
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    reqs = list(Requirement.objects.filter(project=project))
    generated = 0
    errors = 0
    if config.get("auto_cases"):
        for req in reqs:
            if req.case_links.exists():
                continue
            try:
                created = generate_cases_for_requirement(req, user=user)
                generated += len(created)
            except Exception:
                errors += 1
    uncovered = (Requirement.objects.filter(project=project)
                 .annotate(_n=Count("case_links")).filter(_n=0).count())
    return {"requirements": len(reqs),
            "cases": TestCase.objects.filter(project=project).count(),
            "generated": generated, "errors": errors,
            "uncovered_requirements": uncovered,
            "pending_reviews": project.behavior_reviews.filter(published_at__isnull=True).count()}


def _stage_generate_code(project, config, user) -> dict:
    from apps.testcases.models import TestCase
    generated = 0
    skipped = 0
    candidates = 0
    for case in TestCase.objects.filter(project=project):
        if case.code_artifacts.exists():
            continue
        candidates += 1
        version = case.versions.filter(version_no=case.current_version).first()
        spec = (version.test_data if version else {}) or {}
        if case.status != "active" or not spec.get("reviewed_check"):
            # A generic GET / returning 200 does not verify the actual case.
            skipped += 1
            continue
        try:
            generate_for_testcase(case, user=user)
            generated += 1
        except Exception:
            skipped += 1
    return {"candidates": candidates, "generated": generated, "skipped": skipped}


def _stage_execute_plan(project, config, user) -> dict:
    from apps.executions.models import TestPlan
    from apps.testcases.models import TestCase
    if config.get("plan_id"):
        plan = TestPlan.objects.get(id=config["plan_id"], project=project)
    else:
        ids = list(TestCase.objects.filter(project=project).values_list("id", flat=True))
        plan = create_plan(project, f"全流程执行 {timezone.now():%Y-%m-%d %H:%M}", ids)
    result = run_plan(plan, base_url=config.get("base_url", ""), user=user,
                      matrix=config.get("matrix"))
    total = int(result.get("total", 0))
    passed = int(result.get("passed", 0))
    details = result.get("details", [])
    defect_codes = [d["defect"]["code"] for d in details
                    if d.get("defect") and d["defect"].get("created")]
    return {"plan_id": plan.id, "run_id": result.get("run_id"),
            "total": total, "passed": passed,
            "failed": int(result.get("failed", 0)),
            "skipped": int(result.get("skipped", 0)),
            "pass_rate": round(passed / total, 4) if total else 0,
            "flaky": sum(1 for d in details if d.get("flaky")),
            "defect_codes": defect_codes}


def _stage_fuzz(project, config, user) -> dict:
    run = run_fuzz(project, base_url=config["base_url"],
                   max_examples=config.get("fuzz_examples", 30), user=user)
    data = fuzz_serialize(run)
    return {"status": run.status,
            "tests": (data.get("summary") or {}).get("tests", 0),
            "failures": (data.get("summary") or {}).get("failures", 0),
            "defect_codes": data.get("defect_codes") or []}


def _stage_security(project, config, user) -> dict:
    engines = config.get("security_engines") or []
    result = {"engines": {}, "new_high": 0, "new_medium": 0, "defect_codes": []}
    for engine in engines:
        if engine in ("zap", "nuclei"):
            target = config.get("web_url") or config.get("base_url", "")
        else:
            target = config.get("code_dir", "")
        try:
            srun = run_security_scan(project, engine=engine, target=target, user=user)
            new_keys = set(srun.new_finding_keys or [])
            entry = {
                "status": srun.status, "new": len(new_keys),
                "new_high": sum(1 for f in (srun.findings or [])
                                if f.get("fingerprint") in new_keys and f.get("severity") == "high"),
                "new_medium": sum(1 for f in (srun.findings or [])
                                  if f.get("fingerprint") in new_keys and f.get("severity") == "medium"),
                "defect_codes": list(srun.defect_codes or []),
            }
        except Exception as exc:  # 单个引擎异常不拖垮整个安全阶段
            entry = {"status": "error", "new": 0, "new_high": 0, "new_medium": 0,
                     "defect_codes": [], "error": str(exc)[:300]}
        result["engines"][engine] = entry
        result["new_high"] += entry["new_high"]
        result["new_medium"] += entry["new_medium"]
        result["defect_codes"] += entry["defect_codes"]
    return result


def _stage_perf(project, config, user) -> dict:
    run = run_perf_check(project, kind="k6", target_url=config["perf_target"],
                         config=config.get("perf_config") or {}, user=user)
    data = perf_serialize(run)
    return {"status": run.status,
            "p95_ms": (data.get("metrics") or {}).get("p95_ms"),
            "breaches": data.get("breaches") or [],
            "defect_code": (data.get("defect") or {}).get("code")}


def _stage_chaos(project, config, user) -> dict:
    run = run_chaos(project, name="全流程故障演练", target_url=config["chaos_target"],
                    toxic_type=config.get("chaos_toxic", "latency"),
                    params=config.get("chaos_params") or {},
                    expectation=config.get("chaos_expectation") or {"mode": "completes"},
                    user=user)
    data = chaos_serialize(run)
    return {"status": run.status, "note": data.get("note", "")}


_STAGE_FUNCS = {
    "env_check": _stage_env_check,
    "prepare_cases": _stage_prepare_cases,
    "generate_code": _stage_generate_code,
    "execute_plan": _stage_execute_plan,
    "fuzz": _stage_fuzz,
    "security": _stage_security,
    "perf": _stage_perf,
    "chaos": _stage_chaos,
}


# ---------------- 裁决 ----------------

def compute_verdict(summary: dict) -> tuple[str, list[str]]:
    """规则裁决：返回 (verdict, reasons)。阻断项任一命中即 fail；
    无阻断但有次级风险为 conditional；否则 pass。"""
    fail_reasons: list[str] = []
    cond_reasons: list[str] = []
    ex = summary.get("execute_plan") or {}
    if isinstance(ex.get("failed"), int) and ex["failed"] > 0:
        fail_reasons.append(f"用例执行失败 {ex['failed']} 条")
    sec = summary.get("security") or {}
    if sec.get("new_high", 0) > 0:
        fail_reasons.append(f"安全扫描新增高危 {sec['new_high']} 条")
    perf = summary.get("perf") or {}
    if perf.get("status") == "failed":
        fail_reasons.append("性能检查未达标（status=failed）")
    failed_stages = summary.get("failed_stages") or []
    if failed_stages:
        names = "、".join(STAGE_NAMES.get(k, k) for k in failed_stages)
        fail_reasons.append(f"阶段执行失败：{names}")
    if fail_reasons:
        return "fail", fail_reasons
    # 被健康门禁隔离的阶段：不判 fail（未执行、无假失败），但如实记为次级风险
    for key, val in summary.items():
        if isinstance(val, dict) and val.get("gated"):
            cond_reasons.append(f"{STAGE_NAMES.get(key, key)}因目标探活失败被隔离，未执行")
    if ex and (ex.get("total") == 0 or ex.get("skipped", 0) > 0):
        cond_reasons.append(f"计划中有 {ex.get('skipped', 0)} 条跳过，有效执行 {ex.get('passed', 0) + ex.get('failed', 0)} 条")
    if ex.get("flaky", 0) > 0:
        cond_reasons.append(f"存在 Flaky 用例 {ex['flaky']} 条（时好时坏，需治理）")
    if sec.get("new_medium", 0) > 0:
        cond_reasons.append(f"安全扫描新增中危 {sec['new_medium']} 条")
    if perf.get("breaches"):
        cond_reasons.append("性能阈值突破：" + "；".join(str(b) for b in perf["breaches"][:3]))
    prep = summary.get("prepare_cases") or {}
    if prep.get("pending_reviews", 0):
        cond_reasons.append(f"{prep['pending_reviews']} 个行为场景尚未复核")
    if prep.get("errors", 0) or (summary.get("generate_code") or {}).get("skipped"):
        cond_reasons.append("有用例或代码未能生成，请检查准备阶段")
    if prep.get("uncovered_requirements", 0) > 0:
        cond_reasons.append(f"{prep['uncovered_requirements']} 条需求尚无用例覆盖")
    fz = summary.get("fuzz") or {}
    if fz.get("failures", 0) > 0:
        cond_reasons.append(f"接口 Fuzz 失败项 {fz['failures']} 个")
    ch = summary.get("chaos") or {}
    if ch.get("status") == "failed":
        cond_reasons.append("故障演练未达预期（系统在故障注入下未按预期工作）")
    if cond_reasons:
        return "conditional", cond_reasons
    return "pass", ["全部启用阶段完成，无执行失败、无新增高危、无次级风险"]


# ---------------- 编排主流程 ----------------

def start_pipeline(project, config: dict | None, user=None, name: str = "") -> PipelineRun:
    """建运行记录并起 daemon 线程异步执行，立即返回（页面轮询详情看进度）。"""
    config = config or {}
    run = PipelineRun.objects.create(
        project=project,
        name=name or f"一键全流程 {timezone.now():%Y-%m-%d %H:%M}",
        config=config, stages=_stages_skeleton(), created_by=user, status="running")

    try:
        from apps.core.resource_isolation import _get_redis_client
        from apps.pipeline.tasks import run_pipeline_task

        if _get_redis_client() is not None and hasattr(run_pipeline_task, "delay"):
            run_pipeline_task.delay(run.id, project.id)
            return run
    except Exception:
        pass

    def _target():
        try:
            run_pipeline(run.id)
        except Exception:
            pass
        finally:
            connection.close()

    threading.Thread(target=_target, daemon=True).start()
    return run


def run_pipeline(run_id: int) -> PipelineRun:
    """同步执行一轮全流程（线程入口，也是测试的直接调用点）。"""
    run = PipelineRun.objects.get(id=run_id)
    try:
        project = run.project
        config = run.config or {}
        user = run.created_by
        stages = run.stages if run.stages and len(run.stages) == len(STAGE_DEFS) else _stages_skeleton()
        summary = dict(run.summary or {})
        run.status = "running"
        run.started_at = timezone.now()
        run.stages = stages
        run.save(update_fields=["status", "started_at", "stages", "updated_at"])
        for stage in stages:
            key = stage["key"]
            if not _stage_enabled(key, config):
                stage["status"] = "skipped"
                run.save(update_fields=["stages", "updated_at"])
                continue
            # 健康门禁：执行/性能/演练三阶段跑之前先探活目标，挂了就隔离、不产生假失败
            if key in _GATED_TARGETS:
                target = config.get(_GATED_TARGETS[key], "")
                alive, reason = _target_alive(target)
                if not alive:
                    stage["status"] = "skipped"
                    stage["note"] = (f"健康门禁：目标 {target} 探活失败（{reason}），"
                                     "已隔离本阶段，未产生执行结果")
                    gated = {"gated": True, "target": target, "reason": reason}
                    stage["summary"] = gated
                    summary[key] = gated
                    stage["finished_at"] = timezone.now().isoformat()
                    run.stages = stages
                    run.summary = summary
                    run.save(update_fields=["stages", "summary", "updated_at"])
                    continue
            stage["status"] = "running"
            stage["started_at"] = timezone.now().isoformat()
            run.save(update_fields=["stages", "updated_at"])
            try:
                stage_summary = _STAGE_FUNCS[key](project, config, user)
                # Fuzz 跑完立刻再探活一次：Fuzz/Nuclei 可能把被测系统打挂，
                # 后续阶段的门禁靠这次结果标注，问题可追溯到 Fuzz
                if key == "fuzz":
                    alive, reason = _target_alive(config.get("base_url", ""))
                    stage_summary["target_alive_after"] = alive
                    stage_summary["target_alive_reason"] = reason
                stage["summary"] = stage_summary
                stage["status"] = "done"
                summary[key] = stage_summary
            except Exception as exc:  # 单阶段失败不中断后续阶段
                stage["status"] = "failed"
                stage["note"] = str(exc)[:500]
                summary[key] = {"error": str(exc)[:500]}
            stage["finished_at"] = timezone.now().isoformat()
            run.stages = stages
            run.summary = summary
            run.save(update_fields=["stages", "summary", "updated_at"])
        summary["failed_stages"] = [s["key"] for s in stages if s["status"] == "failed"]
        verdict, reasons = compute_verdict(summary)
        summary["verdict_reasons"] = reasons
        run.summary = summary
        run.stages = stages
        run.verdict = verdict
        run.status = "done"
        run.finished_at = timezone.now()
        run.save(update_fields=["summary", "stages", "verdict", "status", "finished_at", "updated_at"])
        try:
            from apps.core.realtime import publish_task_log
            from apps.core.notifications import send_alert
            from apps.core.ci_comment import format_gate_markdown, post_github_pr_comment

            publish_task_log(f"pipeline:{run.id}", f"全流程执行完成，裁决结果: {verdict}", stage="done", progress=100, done=True)
            notify_cfg = config.get("notify") or {}
            if notify_cfg.get("channel"):
                send_alert(
                    notify_cfg["channel"],
                    f"全流程测试完成 ({verdict})",
                    f"项目: {project.name}\n结论: {verdict}\n原因: {', '.join(reasons) or '无'}",
                    webhook_url=notify_cfg.get("webhook_url", ""),
                    secret=notify_cfg.get("secret", ""),
                    recipients=notify_cfg.get("recipients"),
                )
            ci_cfg = config.get("ci_comment") or {}
            if ci_cfg.get("repo") and ci_cfg.get("pr_number"):
                post_github_pr_comment(
                    ci_cfg["repo"],
                    int(ci_cfg["pr_number"]),
                    format_gate_markdown(verdict, summary),
                    token=ci_cfg.get("token", ""),
                )
        except Exception:
            pass
    except Exception:
        try:
            run.status = "failed"
            run.finished_at = timezone.now()
            run.save(update_fields=["status", "finished_at", "updated_at"])
        except Exception:
            pass
    finally:
        connection.close()
    # 收尾主管简报：失败不影响运行终态
    try:
        run.refresh_from_db()
        generate_brief(run.project, run=run, user=run.created_by)
    except Exception as exc:
        try:
            run.summary = {**(run.summary or {}), "brief_error": str(exc)[:300]}
            run.save(update_fields=["summary", "updated_at"])
        except Exception:
            pass
    return run


# ---------------- AI 测试主管简报 ----------------

SUPERVISOR_SYSTEM_PROMPT = """你是一名资深测试主管，正在向老板（项目负责人）汇报本轮测试结论。
必须只依据用户给出的证据（平台真实数据与本轮全流程汇总）作答，不许编造证据里没有的数字、编号或结论；证据不足处明确说「证据不足」。
引用具体对象时带上其编号（如 BUG-001、REQ-001、TC-001）。
输出固定四段、每段以标题开头、全中文、简洁有力：
【结论】能否发布，一句话给明确判断（可以发布 / 有条件发布 / 不建议发布）并点明最关键的原因。
【关键数据】用短句列出执行通过率、安全、性能等关键数字。
【主要风险】最多 5 条，按严重程度排序，每条带编号引用。
【建议下一步】最多 4 条，可执行、按优先级排序。"""


def _run_evidence_text(run: PipelineRun) -> str:
    lines = [f"【本轮全流程】{run.name}（状态 {run.status}，裁决 {run.verdict or '未定'}）"]
    summary = run.summary or {}
    if summary.get("verdict_reasons"):
        lines.append("裁决依据：" + "；".join(str(r) for r in summary["verdict_reasons"]))
    for stage in run.stages or []:
        s = stage.get("summary") or {}
        compact = json.dumps(s, ensure_ascii=False)[:400] if s else ""
        lines.append(f"- 阶段 {stage.get('name')}：{stage.get('status')} {compact} {stage.get('note', '')}".rstrip())
    return "\n".join(lines)


def _rule_brief(project, run: PipelineRun | None) -> str:
    """规则版简报：大模型不可用时的兜底，与 LLM 版同结构。"""
    from apps.defects.models import Defect
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    lines = ["（规则版：大模型未配置或不可用）"]
    open_defects = Defect.objects.filter(project=project).exclude(status__in=["closed", "verified"]).count()
    if run is not None:
        summary = run.summary or {}
        verdict = run.verdict or "pass"
        reasons = summary.get("verdict_reasons") or []
        ex = summary.get("execute_plan") or {}
        sec = summary.get("security") or {}
        perf = summary.get("perf") or {}
        conclusion = {"pass": "可以发布：本轮全流程未发现阻断问题。",
                      "conditional": "有条件发布：无阻断问题，但存在次级风险需跟踪处理。",
                      "fail": "不建议发布：存在阻断问题，先修复并回归再评估。"}[verdict]
        lines.append(f"【结论】{conclusion}")
        lines.append("【关键数据】")
        if ex:
            lines.append(f"- 用例执行：共 {ex.get('total', 0)} 条，通过 {ex.get('passed', 0)}，"
                         f"失败 {ex.get('failed', 0)}，通过率 {ex.get('pass_rate', 0)}")
        if sec:
            lines.append(f"- 安全扫描：新增高危 {sec.get('new_high', 0)} 条，新增中危 {sec.get('new_medium', 0)} 条")
        if perf:
            lines.append(f"- 性能检查：状态 {perf.get('status', '-')}，p95 {perf.get('p95_ms', '-')}ms")
        lines.append(f"- 当前未关闭缺陷：{open_defects} 个")
        lines.append("【主要风险】")
        risks = [str(r) for r in reasons] or ["未发现显著风险"]
        for i, r in enumerate(risks[:5], 1):
            lines.append(f"{i}. {r}")
        lines.append("【建议下一步】")
        steps = []
        if sec.get("new_high", 0) > 0:
            steps.append("优先修复安全新增高危并复扫确认")
        if isinstance(ex.get("failed"), int) and ex["failed"] > 0:
            steps.append("定位执行失败用例，修复后回归本轮计划")
        prep = summary.get("prepare_cases") or {}
        if prep.get("pending_reviews", 0):
            steps.append(f"复核 {prep['pending_reviews']} 个待确认行为场景")
        if prep.get("uncovered_requirements", 0) > 0:
            steps.append(f"为 {prep['uncovered_requirements']} 条未覆盖需求补充用例")
        if ex.get("flaky", 0) > 0:
            steps.append("治理 Flaky 用例，避免回归信号失真")
        steps.append("保持定时回归节奏，关注未关闭缺陷收敛")
        for i, s in enumerate(steps[:4], 1):
            lines.append(f"{i}. {s}")
    else:
        lines.append("【结论】本轮为手动简报（未绑定全流程运行），以下为项目当前总体情况。")
        lines.append("【关键数据】")
        lines.append(f"- 需求 {Requirement.objects.filter(project=project).count()} 条，"
                     f"用例 {TestCase.objects.filter(project=project).count()} 条")
        lines.append(f"- 当前未关闭缺陷：{open_defects} 个")
        latest = PipelineRun.objects.filter(project=project).first()
        if latest:
            lines.append(f"- 最近一轮全流程：{latest.name}，裁决 {latest.verdict or '未定'}")
        lines.append("【主要风险】")
        lines.append(f"1. 未关闭缺陷 {open_defects} 个，需持续收敛" if open_defects
                     else "1. 未发现显著风险")
        lines.append("【建议下一步】")
        lines.append("1. 发起一轮一键全流程，获取完整分阶段数据后再做发布判断")
    return "\n".join(lines)


def generate_brief(project, run: PipelineRun | None = None, user=None) -> SupervisorBrief:
    """生成主管简报并落库；LLM 可用时走大模型（证据包+本轮汇总），否则规则版兜底。
    run 不为空时同步回写 run.ai_brief / ai_model。"""
    evidence_parts: list[str] = []
    try:
        from apps.core.assistant import build_context
        context_text, _sources = build_context(project)
        if context_text:
            evidence_parts.append(context_text)
    except Exception:
        pass
    if run is not None:
        evidence_parts.append(_run_evidence_text(run))
    content = None
    model = ""
    if llm.configured():
        evidence = "\n\n".join(evidence_parts) or "（无可用证据）"
        text = llm.chat_text(SUPERVISOR_SYSTEM_PROMPT,
                             [{"role": "user", "content": f"【证据】\n{evidence}\n\n请按四段结构输出主管简报。"}],
                             timeout=120)
        if text:
            content = text
            model = (llm.status().get("model") or "llm")[:100]
    if not content:
        content = _rule_brief(project, run)
        model = ""
    brief = SupervisorBrief.objects.create(
        project=project, pipeline_run=run, content=content, model=model,
        source="pipeline" if run is not None else "manual", created_by=user)
    if run is not None:
        run.ai_brief = content
        run.ai_model = model
        run.save(update_fields=["ai_brief", "ai_model", "updated_at"])
    return brief
