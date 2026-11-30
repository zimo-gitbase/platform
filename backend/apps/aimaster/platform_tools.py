"""平台原生落库工具集：让 AI Master 的每一步测试工程产出真实写入平台业务表并打通追溯链。"""
from __future__ import annotations

from typing import Any

from django.db import transaction


def _next_code(qs, prefix: str) -> str:
    n = qs.count() + 1
    code = f"{prefix}-{n:03d}"
    while qs.filter(code=code).exists():
        n += 1
        code = f"{prefix}-{n:03d}"
    return code


def list_project_requirements(project_id: int, limit: int = 50) -> dict[str, Any]:
    """查询项目已有需求列表与最新版本内容（阶段 1 需求分析前置检查）。"""
    from apps.requirements_mgmt.models import Requirement

    qs = Requirement.objects.filter(project_id=project_id).order_by("code")[: max(1, min(int(limit or 50), 200))]
    items: list[dict[str, Any]] = []
    for r in qs:
        ver = r.versions.filter(version_no=r.current_version).first()
        items.append({
            "id": r.id,
            "code": r.code,
            "title": r.title,
            "status": r.status,
            "version": r.current_version,
            "content": (ver.content[:300] if ver else ""),
            "acceptance_criteria": (ver.acceptance_criteria[:200] if ver else ""),
        })
    return {"ok": True, "count": len(items), "requirements": items}


@transaction.atomic
def create_requirements_batch(
    project_id: int,
    requirements: list[dict[str, Any]],
    doc_title: str = "AI Master 自动生成需求规格说明书",
) -> dict[str, Any]:
    """批量落库需求规格说明书（RequirementDocument）及按模块拆分的结构化需求（Requirement + RequirementVersion）。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement, RequirementDocument, RequirementVersion

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    if not requirements:
        return {"ok": False, "error": "requirements 列表不能为空"}

    doc = RequirementDocument.objects.create(
        project=project,
        title=(doc_title or "AI Master 需求规格说明书")[:300],
        version_label="v1-ai",
    )
    created: list[dict[str, Any]] = []
    for item in requirements[:100]:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        module = str(item.get("module") or "").strip()
        full_title = f"[{module}] {title}" if module and not title.startswith("[") else title
        content = str(item.get("content") or title).strip()
        ac = str(item.get("acceptance_criteria") or "").strip()
        code = _next_code(Requirement.objects.filter(project=project), "REQ")
        req = Requirement.objects.create(
            project=project,
            code=code,
            title=full_title[:300],
            current_version=1,
            status="active",
        )
        RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content=content,
            acceptance_criteria=ac,
            change_note=f"由 AI Master 拆解自《{doc.title}》",
            source="import",
        )
        created.append({"id": req.id, "code": req.code, "title": req.title, "module": module})

    return {
        "ok": True,
        "document_id": doc.id,
        "document_title": doc.title,
        "count": len(created),
        "requirements": created,
        "route": f"/requirements/{project_id}",
    }


@transaction.atomic
def create_testcases_batch(project_id: int, cases: list[dict[str, Any]]) -> dict[str, Any]:
    """批量落库测试用例（TestCase + TestCaseVersion）并自动建立 RequirementCaseLink 双向追溯。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase, TestCaseVersion
    from apps.traceability.models import RequirementCaseLink

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    if not cases:
        return {"ok": False, "error": "cases 列表不能为空"}

    valid_kinds = {"api", "ui", "app", "other"}
    valid_prios = {"P0", "P1", "P2", "P3"}
    created: list[dict[str, Any]] = []
    linked_count = 0

    for item in cases[:100]:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        kind = str(item.get("kind") or "api").lower()
        if kind not in valid_kinds:
            kind = "other"
        prio = str(item.get("priority") or "P1").upper()
        if prio not in valid_prios:
            prio = "P2"
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        module = str(item.get("module") or "").strip()
        if module and module not in tags:
            tags = [module, *tags]
        steps = item.get("steps") if isinstance(item.get("steps"), list) else []
        preconditions = str(item.get("preconditions") or "").strip()
        test_data = item.get("test_data") if isinstance(item.get("test_data"), dict) else {}

        code = _next_code(TestCase.objects.filter(project=project), "TC")
        tc = TestCase.objects.create(
            project=project,
            code=code,
            title=title[:300],
            kind=kind,
            current_version=1,
            status="active",
            priority=prio,
            origin="llm",
            tags=tags,
        )
        TestCaseVersion.objects.create(
            testcase=tc,
            version_no=1,
            preconditions=preconditions,
            steps=steps,
            test_data=test_data,
            change_note="由 AI Master 模块子智能体自动编写",
            source="ai_generated",
        )

        req_code = str(item.get("requirement_code") or "").strip()
        if req_code:
            req = Requirement.objects.filter(project=project, code=req_code).first()
            if req:
                RequirementCaseLink.objects.get_or_create(
                    requirement=req,
                    requirement_version=req.current_version,
                    testcase=tc,
                    testcase_version=tc.current_version,
                    defaults={"link_type": "verify"},
                )
                linked_count += 1

        created.append({"id": tc.id, "code": tc.code, "title": tc.title, "kind": tc.kind, "requirement_code": req_code})

    return {
        "ok": True,
        "count": len(created),
        "linked_requirements": linked_count,
        "testcases": created,
        "route": f"/testcases/{project_id}",
    }


@transaction.atomic
def create_code_artifacts_batch(project_id: int, artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    """批量落库自动化测试脚本（TestCodeArtifact + CodeVersion）并绑定到对应 TestCase。"""
    from apps.codegen.models import CodeVersion, TestCodeArtifact
    from apps.testcases.models import TestCase

    if not artifacts:
        return {"ok": False, "error": "artifacts 列表不能为空"}

    saved: list[dict[str, Any]] = []
    for item in artifacts[:100]:
        tc_code = str(item.get("testcase_code") or "").strip()
        tc_id = item.get("testcase_id")
        tc = (
            TestCase.objects.filter(project_id=project_id, code=tc_code).first()
            if tc_code
            else TestCase.objects.filter(project_id=project_id, id=tc_id).first()
        )
        if not tc:
            continue
        kind = str(item.get("kind") or tc.kind or "api").lower()
        if kind not in ("api", "ui", "app"):
            kind = "api"
        lang = str(item.get("language") or ("ts" if kind == "ui" else "py")).lower()
        if lang not in ("py", "ts"):
            lang = "py"
        ext = "spec.ts" if lang == "ts" else "py"
        file_path = str(item.get("file_path") or f"tests/test_{tc.code.lower().replace('-', '_')}.{ext}")[:300]
        content = str(item.get("content") or "").strip()
        if not content:
            continue

        art = TestCodeArtifact.objects.filter(testcase=tc, kind=kind).first()
        if art:
            next_v = art.current_version + 1
            art.current_version = next_v
            art.language = lang
            art.file_path = file_path
            art.status = "fresh"
            art.save(update_fields=["current_version", "language", "file_path", "status", "updated_at"])
        else:
            next_v = 1
            art = TestCodeArtifact.objects.create(
                testcase=tc,
                kind=kind,
                language=lang,
                file_path=file_path,
                current_version=1,
                status="fresh",
            )
        CodeVersion.objects.create(
            artifact=art,
            version_no=next_v,
            content=content,
            based_on_testcase_version=tc.current_version,
            source="ai_generated",
            change_note="由 AI Master 自动生成测试脚本",
        )
        saved.append({"artifact_id": art.id, "testcase_code": tc.code, "kind": kind, "language": lang, "version": next_v, "file_path": file_path})

    return {"ok": True, "count": len(saved), "artifacts": saved, "route": f"/code/{project_id}"}


def create_test_plan(
    project_id: int,
    name: str,
    testcase_codes: list[str] | None = None,
    testcase_ids: list[int] | None = None,
) -> dict[str, Any]:
    """创建并冻结测试计划（TestPlan），默认纳管指定用例或项目全部启用用例。"""
    from apps.executions.plans import create_plan
    from apps.projects.models import Project
    from apps.testcases.models import TestCase

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}

    qs = TestCase.objects.filter(project=project)
    if testcase_codes:
        qs = qs.filter(code__in=testcase_codes)
    elif testcase_ids:
        qs = qs.filter(id__in=testcase_ids)
    else:
        qs = qs.exclude(status="disabled")

    ids = list(qs.values_list("id", flat=True))
    if not ids:
        return {"ok": False, "error": "未找到可纳入计划的测试用例"}

    plan = create_plan(project, name=(name or "AI Master 测试计划")[:200], testcase_ids=ids)
    return {
        "ok": True,
        "plan_id": plan.id,
        "name": plan.name,
        "case_count": len(plan.snapshot.get("cases") or []),
        "route": f"/plans/{project_id}",
    }


def execute_test_plan(project_id: int, plan_id: int, base_url: str = "") -> dict[str, Any]:
    """执行指定测试计划（写入 ExecutionRun / ExecutionResult，失败自动归因与提单）。"""
    from apps.executions.models import TestPlan
    from apps.executions.plans import run_plan
    from apps.pipeline.models import PipelineRun

    plan = TestPlan.objects.filter(id=plan_id, project_id=project_id).first()
    if not plan:
        return {"ok": False, "error": f"测试计划 #{plan_id} 不存在"}
    target_url = (base_url or "").strip()
    if not target_url:
        latest = PipelineRun.objects.filter(project_id=project_id).order_by("-created_at").first()
        if latest and isinstance(latest.config, dict):
            target_url = str(latest.config.get("base_url") or "")
    summary = run_plan(plan, base_url=target_url)
    return {"ok": True, "plan_id": plan.id, "base_url": target_url, **summary, "route": f"/plans/{project_id}"}


@transaction.atomic
def create_linked_defect(
    project_id: int,
    title: str,
    severity: str = "major",
    description: str = "",
    reproduce_steps: list[str] | None = None,
    testcase_code: str = "",
    requirement_code: str = "",
    source: str = "execution",
) -> dict[str, Any]:
    """去重提单并自动建立 CaseDefectLink 与 RequirementDefectLink 追溯链。"""
    from apps.defects.models import Defect, DefectVersion
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.traceability.models import CaseDefectLink, RequirementDefectLink

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    clean_title = (title or "").strip()[:300]
    if not clean_title:
        return {"ok": False, "error": "缺陷标题不能为空"}

    # 去重：若该项目已有同名未关闭缺陷，则复用不重复建单
    existing = Defect.objects.filter(project=project, title=clean_title).exclude(status="closed").first()
    created_flag = False
    if existing:
        defect = existing
    else:
        code = _next_code(Defect.objects.filter(project=project), "BUG")
        defect = Defect.objects.create(
            project=project,
            code=code,
            title=clean_title,
            severity=severity or "major",
            source=source or "execution",
            status="new",
        )
        DefectVersion.objects.create(
            defect=defect,
            version_no=1,
            description=description or clean_title,
            reproduce_steps=reproduce_steps or [],
            status_snapshot="new",
            change_note="由 AI Master 自动提交",
        )
        created_flag = True

    linked_case = ""
    linked_reqs: list[str] = []
    tc = TestCase.objects.filter(project=project, code=testcase_code.strip()).first() if testcase_code else None
    if tc:
        CaseDefectLink.objects.get_or_create(
            testcase=tc,
            testcase_version=tc.current_version,
            defect=defect,
        )
        linked_case = tc.code
        for rlink in tc.requirement_links.select_related("requirement").all():
            RequirementDefectLink.objects.get_or_create(
                requirement=rlink.requirement,
                requirement_version=rlink.requirement_version,
                defect=defect,
                defaults={"via_testcase": tc},
            )
            linked_reqs.append(rlink.requirement.code)

    if requirement_code and requirement_code.strip() not in linked_reqs:
        req = Requirement.objects.filter(project=project, code=requirement_code.strip()).first()
        if req:
            RequirementDefectLink.objects.get_or_create(
                requirement=req,
                requirement_version=req.current_version,
                defect=defect,
                defaults={"via_testcase": tc},
            )
            linked_reqs.append(req.code)

    return {
        "ok": True,
        "created": created_flag,
        "id": defect.id,
        "code": defect.code,
        "title": defect.title,
        "linked_case": linked_case,
        "linked_requirements": linked_reqs,
        "route": f"/defects/{project_id}",
    }


@transaction.atomic
def publish_test_report(
    project_id: int,
    verdict: str,
    summary: str,
    reasons: list[str] | None = None,
    evidence: list[Any] | None = None,
    brief_content: str = "",
) -> dict[str, Any]:
    """将本轮测试结论、发布决策与主管简报真实写入 ReleaseDecision 与 SupervisorBrief。"""
    from apps.pipeline.models import SupervisorBrief
    from apps.projects.models import Project, ReleaseDecision

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    v = (verdict or "review").lower()
    if v not in ("go", "review", "block"):
        v = "review"

    decision = ReleaseDecision.objects.create(
        project=project,
        verdict=v,
        reasons=reasons or [],
        evidence=evidence or [],
        summary=(summary or "").strip(),
        source="llm",
    )
    brief = SupervisorBrief.objects.create(
        project=project,
        content=(brief_content or summary or f"本轮测试结论：{v}").strip(),
        model="ai-master",
        source="manual",
    )
    return {
        "ok": True,
        "decision_id": decision.id,
        "verdict": decision.verdict,
        "brief_id": brief.id,
        "route": f"/report/{project_id}",
    }


def debug_and_heal_artifact(
    project_id: int,
    artifact_id: int | None = None,
    testcase_code: str = "",
    base_url: str = "",
    max_heal_rounds: int = 2,
) -> dict[str, Any]:
    """单条测试脚本试跑 + 报错自动自愈（DebugRun → 失败时调强推理模型修正 CodeVersion → 重跑直到绿灯）。"""
    import requests as _requests
    from apps.codegen.models import CodeVersion, DebugRun, TestCodeArtifact
    from apps.core.llm_config import get_global_llm_config
    from apps.executions.services import run_artifact_code
    from apps.pipeline.models import PipelineRun

    art = None
    if artifact_id:
        art = TestCodeArtifact.objects.filter(id=artifact_id, testcase__project_id=project_id).first()
    elif testcase_code:
        art = TestCodeArtifact.objects.filter(testcase__project_id=project_id, testcase__code=testcase_code.strip()).first()
    if not art:
        return {"ok": False, "error": "未找到对应的测试脚本产物（请提供 artifact_id 或 testcase_code）"}

    target_url = (base_url or "").strip()
    if not target_url:
        latest = PipelineRun.objects.filter(project_id=project_id).order_by("-created_at").first()
        if latest and isinstance(latest.config, dict):
            target_url = str(latest.config.get("base_url") or "")

    rounds = max(0, min(int(max_heal_rounds or 0), 3))
    healed = False
    last_output = ""
    passed = False
    attempts = 0

    for attempt in range(rounds + 1):
        attempts = attempt + 1
        cur_ver = art.versions.get(version_no=art.current_version)
        outcome = run_artifact_code(art, cur_ver.content, base_url=target_url)
        passed = bool(outcome.get("passed"))
        last_output = str(outcome.get("output") or "")
        DebugRun.objects.create(
            artifact=art,
            code_version=art.current_version,
            environment="aimaster-heal",
            stdout=last_output[:4000] if passed else "",
            stderr="" if passed else last_output[:4000],
            exit_code=0 if passed else 1,
            status="passed" if passed else "failed",
        )
        if passed or attempt >= rounds:
            break

        cfg = get_global_llm_config()
        if not cfg.get("api_key"):
            break
        heal_model = cfg.get("strong_model") or cfg["model"]
        try:
            resp = _requests.post(
                f"{cfg['api_base'].rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"},
                json={
                    "model": heal_model,
                    "temperature": 0.1,
                    "messages": [
                        {
                            "role": "system",
                            "content": "你是资深自动化测试修复专家。请根据报错日志直接修复测试脚本，仅输出修复后的完整纯代码，不要包含 markdown 代码围栏。",
                        },
                        {
                            "role": "user",
                            "content": f"语言：{art.language}\n原脚本：\n{cur_ver.content}\n\n报错输出：\n{last_output[:2000]}",
                        },
                    ],
                },
                timeout=45,
            )
            data = resp.json()
            fixed_code = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            fixed_code = fixed_code.removeprefix("```python").removeprefix("```ts").removeprefix("```").removesuffix("```").strip()
            if fixed_code and fixed_code != cur_ver.content:
                next_v = art.current_version + 1
                art.current_version = next_v
                art.status = "fresh"
                art.save(update_fields=["current_version", "status", "updated_at"])
                CodeVersion.objects.create(
                    artifact=art,
                    version_no=next_v,
                    content=fixed_code,
                    based_on_testcase_version=art.testcase.current_version,
                    source="regenerated",
                    change_note=f"AI Master 第 {attempt + 1} 轮报错自愈修复",
                )
                healed = True
        except Exception:
            break

    return {
        "ok": True,
        "passed": passed,
        "healed": healed,
        "attempts": attempts,
        "artifact_id": art.id,
        "version": art.current_version,
        "output": last_output[:2000],
        "route": f"/code/{art.id}",
    }
