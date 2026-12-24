"""平台原生落库工具集：让 AI Master 的每一步测试工程产出真实写入平台业务表并打通追溯链。"""
from __future__ import annotations

import ast
import hashlib
import os
import re
from pathlib import Path
from typing import Any

from django.db import transaction

MIN_DOCUMENT_CHARS = 400
MIN_MODULE_SECTION_CHARS = 200
MIN_REQUIREMENT_CONTENT_CHARS = 150
MIN_ACCEPTANCE_CRITERIA_CHARS = 30
MAX_REQUIREMENTS_PER_BATCH = 300


def _next_code(qs, prefix: str) -> str:
    n = qs.count() + 1
    code = f"{prefix}-{n:03d}"
    while qs.filter(code=code).exists():
        n += 1
        code = f"{prefix}-{n:03d}"
    return code


def _norm_text(value: str) -> str:
    return re.sub(r"\s+", "", value or "").lower()


def _module_sections(document_content: str) -> dict[str, str]:
    """按 `## 模块名` 切出模块章节正文，供规格书质量校验。"""
    headings = [
        (m.group(1).strip(), m.start())
        for m in re.finditer(r"^##\s+(.+)$", document_content or "", re.MULTILINE)
    ]
    sections: dict[str, str] = {}
    for i, (heading, start) in enumerate(headings):
        end = headings[i + 1][1] if i + 1 < len(headings) else len(document_content)
        sections[heading] = (document_content[start:end] or "").strip()
    return sections


def _check_ears_format(acceptance_criteria: str) -> bool:
    """检查验收标准是否符合 EARS 或 BDD 格式。"""
    if not acceptance_criteria:
        return False

    # EARS 句式模式（英文）
    ears_patterns = [
        r'THE\s+\w+\s+SHALL\s+\w+',  # Ubiquitous
        r'WHEN\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # Event-driven
        r'WHILE\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # State-driven
        r'WHERE\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # Optional
        r'IF\s+.+\s+THEN\s+THE\s+\w+\s+SHALL\s+\w+',  # Unwanted
    ]

    for pattern in ears_patterns:
        if re.search(pattern, acceptance_criteria, re.IGNORECASE):
            return True

    # BDD 格式
    if re.search(r'(Given|When|Then)\s+.+', acceptance_criteria, re.IGNORECASE | re.MULTILINE):
        return True

    # 中文 EARS 句式
    chinese_patterns = [
        r'系统应当|系统必须|系统应该',
        r'当.*时.*系统.*应当|当.*时.*系统.*必须',
        r'在.*状态下.*系统.*应当|在.*期间.*系统.*必须',
    ]

    for pattern in chinese_patterns:
        if re.search(pattern, acceptance_criteria):
            return True

    return False


def _requirement_spec_issues(
    document_content: str, requirements: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """阶段 1 质量门槛：规格书必须按模块写全，需求必须是可验收的功能点而非模块摘要。"""
    issues: list[dict[str, Any]] = []
    document = str(document_content or "").strip()
    if len(document) < MIN_DOCUMENT_CHARS:
        issues.append({
            "field": "document_content",
            "message": (
                f"规格书全文只有 {len(document)} 字，至少 {MIN_DOCUMENT_CHARS} 字；"
                "必须按模块写目标、功能点、业务规则、异常和验收标准"
            ),
        })
    if len(requirements) > MAX_REQUIREMENTS_PER_BATCH:
        issues.append({
            "field": "requirements",
            "message": f"单次最多 {MAX_REQUIREMENTS_PER_BATCH} 条，请分批写入并保持同一份规格书",
        })

    sections = _module_sections(document)
    checked_modules: set[str] = set()
    seen: set[tuple[str, str]] = set()

    for index, item in enumerate(requirements):
        if not isinstance(item, dict):
            issues.append({"index": index, "field": "requirements", "message": "需求项必须是对象"})
            continue
        module = str(item.get("module") or "").strip()
        title = str(item.get("title") or "").strip()
        content = str(item.get("content") or "").strip()
        acceptance = str(item.get("acceptance_criteria") or "").strip()

        # 基本字段校验
        if not module:
            issues.append({"index": index, "field": "module", "message": "module 必填：需求必须归属一个模块"})
        if not title:
            issues.append({"index": index, "field": "title", "message": "title 必填"})
        if len(content) < MIN_REQUIREMENT_CONTENT_CHARS:
            issues.append({
                "index": index,
                "field": "content",
                "message": (
                    f"需求正文只有 {len(content)} 字，至少 {MIN_REQUIREMENT_CONTENT_CHARS} 字；"
                    "写清触发条件、输入、处理规则、输出与异常/边界"
                ),
            })
        if len(acceptance) < MIN_ACCEPTANCE_CRITERIA_CHARS:
            issues.append({
                "index": index,
                "field": "acceptance_criteria",
                "message": (
                    f"验收标准只有 {len(acceptance)} 字，至少 {MIN_ACCEPTANCE_CRITERIA_CHARS} 字；"
                    "必须是可转成测试断言的可观察结果"
                ),
            })
        elif acceptance:
            # EARS 句式验证（可选但推荐）
            ears_valid = _check_ears_format(acceptance)
            if not ears_valid:
                # 只是警告，不阻止提交
                issues.append({
                    "index": index,
                    "field": "acceptance_criteria",
                    "message": (
                        "建议使用 EARS 句式（WHEN...THE SYSTEM SHALL...）或 BDD 格式（Given/When/Then）"
                    ),
                    "severity": "warning",  # 标记为警告级别
                })

        # 证据链校验
        evidences = item.get("evidences", [])
        if not evidences:
            issues.append({
                "index": index,
                "field": "evidences",
                "message": "每条需求必须至少一条 path:line 证据；找不到证据请写进 open_questions，不得编造",
            })
        elif not isinstance(evidences, list):
            issues.append({
                "index": index,
                "field": "evidences",
                "message": "evidences 必须是数组（每项含 file_path/line_number/snippet）",
            })
        else:
            for evi_index, evidence in enumerate(evidences):
                if not isinstance(evidence, dict):
                    issues.append({
                        "index": index,
                        "field": "evidences",
                        "message": f"evidences[{evi_index}] 必须是对象",
                    })
                    continue
                if not evidence.get("file_path"):
                    issues.append({
                        "index": index,
                        "field": "evidences",
                        "message": f"evidences[{evi_index}] 缺少 file_path",
                    })
                line_no = evidence.get("line_number")
                if line_no is not None and not isinstance(line_no, int):
                    issues.append({
                        "index": index,
                        "field": "evidences",
                        "message": f"evidences[{evi_index}].line_number 必须是整数或留空",
                    })

        # 置信度校验
        confidence = item.get("confidence", "medium")
        if confidence not in ["high", "medium", "low"]:
            issues.append({
                "index": index,
                "field": "confidence",
                "message": "confidence 必须是 high/medium/low",
            })

        key = (module, title)
        if key in seen:
            issues.append({
                "index": index,
                "field": "title",
                "message": f"模块「{module}」下重复需求「{title}」",
            })
        seen.add(key)

        if module and module not in checked_modules:
            checked_modules.add(module)
            section = next(
                (body for heading, body in sections.items()
                 if _norm_text(module) in _norm_text(heading)),
                "",
            )
            if not section:
                issues.append({
                    "index": index,
                    "field": "document_content",
                    "message": f"规格书缺少模块章节「## {module}」",
                })
            elif len(section) < MIN_MODULE_SECTION_CHARS:
                issues.append({
                    "index": index,
                    "field": "document_content",
                    "message": (
                        f"模块章节「{module}」只有 {len(section)} 字，"
                        f"至少 {MIN_MODULE_SECTION_CHARS} 字"
                    ),
                })

    return issues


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
    document_content: str = "",
) -> dict[str, Any]:
    """落库模块化需求规格书全文与逐功能点需求；内容过浅会整体拒绝，要求重写后重试。"""
    from apps.core.module_views import normalize_module
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement, RequirementDocument, RequirementVersion, RequirementEvidence

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}
    if not requirements:
        return {"ok": False, "error": "requirements 列表不能为空"}

    issues = _requirement_spec_issues(document_content, requirements)
    # 仅 severity=warning 的建议性条目不阻断落库；其余均为硬性门槛
    blocking = [i for i in issues if i.get("severity") != "warning"]
    warnings = [i for i in issues if i.get("severity") == "warning"]
    if blocking:
        return {
            "ok": False,
            "error": "需求规格书未通过质量门槛，未写入任何数据；请补全后重试",
            "issues": blocking,
            "warnings": warnings,
        }

    doc = RequirementDocument.objects.create(
        project=project,
        title=(doc_title or "AI Master 需求规格说明书")[:300],
        content=document_content,
        version_label="v1-ai",
    )
    created: list[dict[str, Any]] = []
    for item in requirements:
        module = normalize_module(item.get("module"))
        title = str(item.get("title") or "").strip()
        full_title = f"[{module}] {title}" if module and not title.startswith("[") else title
        content = str(item.get("content") or "").strip()
        feature_points = item.get("feature_points")
        if isinstance(feature_points, list) and feature_points:
            bullets = "\n".join(f"- {str(p).strip()}" for p in feature_points if str(p).strip())
            if bullets:
                content = f"{content}\n\n功能点：\n{bullets}"

        # 处理证据链、置信度、非目标、待确认问题
        evidences = item.get("evidences", [])
        confidence = item.get("confidence", "medium")
        non_goals = str(item.get("non_goals") or "").strip()
        open_questions = str(item.get("open_questions") or "").strip()

        # 拼接到 content
        if non_goals:
            content = f"{content}\n\n非目标：\n{non_goals}"
        if open_questions:
            content = f"{content}\n\n待确认问题：\n{open_questions}"

        ac = str(item.get("acceptance_criteria") or "").strip()
        code = _next_code(Requirement.objects.filter(project=project), "REQ")
        req = Requirement.objects.create(
            project=project,
            code=code,
            title=full_title[:300],
            module=module,
            current_version=1,
            status="active",
        )
        version = RequirementVersion.objects.create(
            requirement=req,
            version_no=1,
            content=content,
            acceptance_criteria=ac,
            change_note=f"由 AI Master 拆解自《{doc.title}》",
            source="import",
        )

        # 存储证据链
        evidence_count = 0
        for evidence in evidences:
            if isinstance(evidence, dict) and evidence.get("file_path"):
                file_path = str(evidence.get("file_path", ""))[:500]
                RequirementEvidence.objects.create(
                    requirement_version=version,
                    file_path=file_path,
                    line_number=evidence.get("line_number"),
                    snippet=str(evidence.get("snippet", ""))[:1000],
                    confidence=confidence,
                    content_hash=_file_content_hash(file_path, evidence.get("line_number")),
                )
                evidence_count += 1

        created.append({
            "id": req.id,
            "code": req.code,
            "title": req.title,
            "module": module,
            "evidence_count": evidence_count,
        })

    return {
        "ok": True,
        "document_id": doc.id,
        "document_title": doc.title,
        "count": len(created),
        "requirements": created,
        "warnings": warnings,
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
        from apps.core.module_views import normalize_module
        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        module = normalize_module(item.get("module"))
        if module and module not in tags:
            tags = [module, *tags]
        steps = item.get("steps") if isinstance(item.get("steps"), list) else []
        preconditions = str(item.get("preconditions") or "").strip()
        test_data = item.get("test_data") if isinstance(item.get("test_data"), dict) else {}

        req_code = str(item.get("requirement_code") or "").strip()
        req = Requirement.objects.filter(project=project, code=req_code).first() if req_code else None
        resolved_module = module or (req.module if req else "")

        code = _next_code(TestCase.objects.filter(project=project), "TC")
        tc = TestCase.objects.create(
            project=project,
            code=code,
            title=title[:300],
            kind=kind,
            module=resolved_module,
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

        if req:
            RequirementCaseLink.objects.get_or_create(
                requirement=req,
                requirement_version=req.current_version,
                testcase=tc,
                testcase_version=tc.current_version,
                defaults={"link_type": "verify"},
            )
            linked_count += 1

        created.append({"id": tc.id, "code": tc.code, "title": tc.title, "kind": tc.kind, "module": resolved_module, "requirement_code": req_code})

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


# ==================== 阶段 0：代码库静态分析 ====================


def _scan_routes(base_dir: str) -> dict[str, list[str]]:
    """扫描路由：解析 Django urls.py、views.py 中的路由定义。"""
    routes: dict[str, list[str]] = {}
    backend_dir = Path(base_dir) / "backend"
    if not backend_dir.exists():
        return routes

    for apps_dir in backend_dir.glob("apps/*/"):
        if not apps_dir.is_dir():
            continue

        # 扫描 views.py
        views_file = apps_dir / "views.py"
        if views_file.exists():
            try:
                content = views_file.read_text(encoding="utf-8")
                # 简单正则提取 @api_view、class XXXView、def xxx(request)
                decorator_lists = re.findall(r'@api_view\(\[([^\]]*)\]\)', content)
                class_views = re.findall(r'class\s+(\w+View)\(', content)
                func_views = re.findall(r'def\s+(\w+)\(request', content)

                found = []
                for methods_str in decorator_lists:
                    for method in re.findall(r'["\'](GET|POST|PUT|DELETE|PATCH)["\']', methods_str):
                        found.append(f"{method} (function-based)")
                for cls in class_views:
                    found.append(f"{cls}")
                for func in func_views:
                    found.append(f"{func}")

                if found:
                    routes[str(views_file.relative_to(base_dir))] = found
            except Exception:
                pass

    return routes


def _scan_models(base_dir: str) -> dict[str, list[str]]:
    """扫描数据模型：解析 Django models.py 中的 Model 类。"""
    models: dict[str, list[str]] = {}
    backend_dir = Path(base_dir) / "backend"
    if not backend_dir.exists():
        return models

    for models_file in backend_dir.glob("apps/*/models.py"):
        try:
            content = models_file.read_text(encoding="utf-8")
            tree = ast.parse(content)
            found = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    # 检查是否继承 models.Model
                    for base in node.bases:
                        if isinstance(base, ast.Attribute) and base.attr == "Model":
                            found.append(node.name)
                        elif isinstance(base, ast.Name) and "Model" in base.id:
                            found.append(node.name)
            if found:
                models[str(models_file.relative_to(base_dir))] = found
        except Exception:
            pass

    return models


def _scan_services(base_dir: str) -> dict[str, list[str]]:
    """扫描服务层：查找 services.py、utils.py 中的函数定义。"""
    services: dict[str, list[str]] = {}
    backend_dir = Path(base_dir) / "backend"
    if not backend_dir.exists():
        return services

    service_files = list(backend_dir.glob("apps/*/services.py")) + list(backend_dir.glob("apps/*/utils.py"))
    for service_file in service_files:
        try:
            content = service_file.read_text(encoding="utf-8")
            tree = ast.parse(content)
            found = []
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                    found.append(node.name)
            if found:
                services[str(service_file.relative_to(base_dir))] = found
        except Exception:
            pass

    return services


def _scan_ui_components(base_dir: str) -> dict[str, list[str]]:
    """扫描 UI 组件：查找 frontend/src/components/ 和 frontend/src/views/ 中的 Vue 组件。"""
    components: dict[str, list[str]] = {}
    frontend_dir = Path(base_dir) / "frontend"
    if not frontend_dir.exists():
        return components

    vue_files = list(frontend_dir.glob("src/components/**/*.vue")) + list(frontend_dir.glob("src/views/**/*.vue"))
    for vue_file in vue_files:
        try:
            content = vue_file.read_text(encoding="utf-8")
            # 简单提取 <template> 中的主要元素
            template_match = re.search(r"<template>(.*?)</template>", content, re.DOTALL)
            if template_match:
                template = template_match.group(1)
                # 提取 el-xxx 组件
                ui_elements = re.findall(r'<(el-\w+)', template)
                if ui_elements:
                    components[str(vue_file.relative_to(base_dir))] = list(set(ui_elements))
        except Exception:
            pass

    return components


def _scan_configs(base_dir: str) -> dict[str, list[str]]:
    """扫描配置文件：settings.py、.env 等。"""
    configs: dict[str, list[str]] = {}
    backend_dir = Path(base_dir) / "backend"
    if not backend_dir.exists():
        return configs

    for config_file in backend_dir.glob("**/settings.py"):
        try:
            content = config_file.read_text(encoding="utf-8")
            # 提取 INSTALLED_APPS
            apps_match = re.search(r"INSTALLED_APPS\s*=\s*\[(.*?)\]", content, re.DOTALL)
            if apps_match:
                apps = re.findall(r'["\']([^"\']+)["\']', apps_match.group(1))
                configs[str(config_file.relative_to(base_dir))] = apps
        except Exception:
            pass

    return configs


def _scan_tests(base_dir: str) -> dict[str, list[str]]:
    """扫描测试文件：tests/ 目录下的 test_*.py。"""
    tests: dict[str, list[str]] = {}
    backend_dir = Path(base_dir) / "backend"
    if not backend_dir.exists():
        return tests

    for test_file in backend_dir.glob("**/test_*.py"):
        try:
            content = test_file.read_text(encoding="utf-8")
            tree = ast.parse(content)
            found = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name.endswith("Test"):
                    found.append(node.name)
                elif isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                    found.append(node.name)
            if found:
                tests[str(test_file.relative_to(base_dir))] = found
        except Exception:
            pass

    return tests


def _generate_summary(scan_type: str, inventory: dict[str, list[str]]) -> str:
    """生成扫描结果摘要。"""
    total_items = sum(len(items) for items in inventory.values())
    file_count = len(inventory)

    if scan_type == "route":
        return f"发现 {total_items} 条路由，分布在 {file_count} 个文件"
    elif scan_type == "model":
        return f"发现 {total_items} 个数据模型，分布在 {file_count} 个文件"
    elif scan_type == "service":
        return f"发现 {total_items} 个服务函数，分布在 {file_count} 个文件"
    elif scan_type == "ui":
        return f"发现 {total_items} 个 UI 组件使用，分布在 {file_count} 个文件"
    elif scan_type == "config":
        return f"发现 {total_items} 项配置，分布在 {file_count} 个文件"
    elif scan_type == "test":
        return f"发现 {total_items} 个测试，分布在 {file_count} 个文件"
    else:
        return f"扫描完成：{total_items} 项，{file_count} 个文件"


def analyze_codebase(project_id: int, scan_types: list[str] | None = None) -> dict[str, Any]:
    """【阶段0】静态盘点代码库，生成 inventory，供 LLM 按模块提取需求。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import CodebaseScanResult

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}

    # 统一的项目代码根目录（PROJECT_BASE_DIR 或 settings.BASE_DIR.parent）
    base_dir = _project_base_dir()

    scan_types = scan_types or ["route", "model", "service", "ui", "config", "test"]
    results = []

    for scan_type in scan_types:
        if scan_type == "route":
            inventory = _scan_routes(base_dir)
        elif scan_type == "model":
            inventory = _scan_models(base_dir)
        elif scan_type == "service":
            inventory = _scan_services(base_dir)
        elif scan_type == "ui":
            inventory = _scan_ui_components(base_dir)
        elif scan_type == "config":
            inventory = _scan_configs(base_dir)
        elif scan_type == "test":
            inventory = _scan_tests(base_dir)
        else:
            continue

        summary = _generate_summary(scan_type, inventory)
        scan_result = CodebaseScanResult.objects.create(
            project=project,
            scan_type=scan_type,
            inventory=inventory,
            summary=summary,
        )
        results.append({
            "scan_type": scan_type,
            "inventory": inventory,
            "summary": summary,
        })

    return {"ok": True, "scans": results}
"""
review_requirement_spec 工具实现：独立复核需求规格
"""
import os
import re
from pathlib import Path
from typing import Any

from django.db import transaction


def review_requirement_spec(project_id: int, requirement_ids: list[int] | None = None) -> dict[str, Any]:
    """【阶段1.5】独立复核需求规格：用 fresh-context reviewer 子代理对照代码审查。

    检测7类问题：
    1. omission: 遗漏行为（代码有但需求没写）
    2. contradiction: 矛盾（需求之间或需求与代码矛盾）
    3. misclassification: 误分类（功能性需求写成UI描述）
    4. ui_description: UI描述冒充需求
    5. scenario_gap: 场景缺口（缺失边界/异常场景）
    6. no_evidence: 无证据（证据链无效）
    7. untestable: 不可测试（验收标准不可观察）
    """
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement, RequirementReviewIssue, RequirementEvidence

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}

    # 获取待复核的需求
    if requirement_ids:
        requirements = Requirement.objects.filter(id__in=requirement_ids, project=project)
    else:
        # 复核所有未关闭的需求
        requirements = Requirement.objects.filter(project=project, status="active")

    if not requirements.exists():
        return {"ok": True, "issues": [], "message": "没有待复核的需求"}

    # 获取项目代码库路径（统一入口）
    base_dir = _project_base_dir()

    all_issues = []

    for requirement in requirements:
        # 获取当前版本
        current_version = requirement.versions.filter(version_no=requirement.current_version).first()
        if not current_version:
            continue

        # 复核是一次全量重扫：先清掉该需求旧的 open 问题，避免重复运行堆积/过时残留（保留已解决历史）
        RequirementReviewIssue.objects.filter(requirement=requirement, status="open").delete()

        # 1. 检查证据链有效性
        evidences = RequirementEvidence.objects.filter(requirement_version=current_version)
        if not evidences.exists():
            issue = RequirementReviewIssue.objects.create(
                requirement=requirement,
                category="no_evidence",
                description="需求缺少证据链，无法追溯到源代码",
                code_location="",
                fix_suggestion="补充至少一条 path:line 证据",
            )
            all_issues.append(_issue_to_dict(issue))
        else:
            from apps.requirements_mgmt.repo_sources import resolve_evidence_file
            non_file_types = {"runtime_state", "runtime_api", "openapi", "legacy_blackbox"}
            # 验证证据链有效性（运行时/黑盒证据跳过本地文件检查，避免误报）
            for evidence in evidences:
                ev_type = getattr(evidence, "source_type", "code_ast")
                if ev_type in non_file_types or str(evidence.file_path or "").startswith(("blackbox:", "runtime:", "openapi:")):
                    continue
                file_path = resolve_evidence_file(project, evidence.file_path, getattr(evidence, "repo_role", ""))
                if file_path is None:
                    issue = RequirementReviewIssue.objects.create(
                        requirement=requirement,
                        category="no_evidence",
                        description=f"证据文件不存在：{evidence.file_path}",
                        code_location=evidence.file_path,
                        fix_suggestion="更新证据链为有效的文件路径",
                    )
                    all_issues.append(_issue_to_dict(issue))
                elif evidence.line_number:
                    # 验证行号是否有效
                    try:
                        content = file_path.read_text(encoding="utf-8", errors="replace")
                        lines = content.splitlines()
                        if evidence.line_number > len(lines):
                            issue = RequirementReviewIssue.objects.create(
                                requirement=requirement,
                                category="no_evidence",
                                description=f"证据行号无效：{evidence.file_path}:{evidence.line_number}（文件只有{len(lines)}行）",
                                code_location=f"{evidence.file_path}:{evidence.line_number}",
                                fix_suggestion="更新证据链为正确的行号",
                            )
                            all_issues.append(_issue_to_dict(issue))
                    except Exception:
                        pass

        # 2. 检查验收标准是否可测试
        acceptance_criteria = current_version.acceptance_criteria or ""
        if acceptance_criteria:
            # 检查是否包含可观察的行为描述
            observable_keywords = [
                "SHALL", "返回", "显示", "保存", "发送", "跳转", "提示", "校验",
                "WHEN", "IF", "THEN", "Given", "When", "Then"
            ]
            if not any(keyword in acceptance_criteria for keyword in observable_keywords):
                issue = RequirementReviewIssue.objects.create(
                    requirement=requirement,
                    category="untestable",
                    description="验收标准缺少可观察的行为描述（如：返回、显示、保存、提示等）",
                    code_location="",
                    fix_suggestion="使用 EARS 句式或 BDD 格式描述可验证的系统行为",
                )
                all_issues.append(_issue_to_dict(issue))

        # 3. 检查是否为UI描述冒充需求
        content = current_version.content or ""
        ui_keywords = ["按钮", "输入框", "下拉框", "表格", "卡片", "弹窗", "菜单", "标签页", "图标"]
        ui_keyword_count = sum(1 for kw in ui_keywords if kw in content)

        # 如果UI关键词过多，且缺少业务行为描述
        behavior_keywords = ["触发", "处理", "校验", "计算", "通知", "记录", "更新", "创建", "删除"]
        behavior_count = sum(1 for kw in behavior_keywords if kw in content)

        if ui_keyword_count >= 3 and behavior_count < ui_keyword_count:
            issue = RequirementReviewIssue.objects.create(
                requirement=requirement,
                category="ui_description",
                description=f"需求内容侧重 UI 描述（{ui_keyword_count}处），缺少业务行为说明（{behavior_count}处）",
                code_location="",
                fix_suggestion="补充业务规则、处理逻辑、数据流转等功能性需求内容",
            )
            all_issues.append(_issue_to_dict(issue))

        # 4. 检查场景覆盖度
        scenario_keywords = {
            "正常": ["成功", "正常", "有效"],
            "异常": ["失败", "异常", "错误", "无效", "不存在"],
            "边界": ["空值", "为空", "null", "超长", "最大", "最小", "边界"],
            "权限": ["权限", "admin", "owner", "登录", "授权"],
        }

        scenario_coverage = {}
        for category, keywords in scenario_keywords.items():
            scenario_coverage[category] = any(kw in content or kw in acceptance_criteria for kw in keywords)

        # 如果只有正常场景，缺少异常或边界处理
        if scenario_coverage["正常"] and not (scenario_coverage["异常"] or scenario_coverage["边界"]):
            issue = RequirementReviewIssue.objects.create(
                requirement=requirement,
                category="scenario_gap",
                description="需求只描述正常场景，缺少异常处理和边界条件",
                code_location="",
                fix_suggestion="补充异常场景（如：数据无效、网络超时、资源不存在）和边界条件（如：空值、超长输入）",
            )
            all_issues.append(_issue_to_dict(issue))

    return {
        "ok": True,
        "issues": all_issues,
        "total_requirements": requirements.count(),
        "issues_found": len(all_issues),
    }


def _issue_to_dict(issue) -> dict[str, Any]:
    """将 RequirementReviewIssue 转换为字典。"""
    return {
        "id": issue.id,
        "requirement_id": issue.requirement_id,
        "requirement_code": issue.requirement.code,
        "category": issue.category,
        "description": issue.description,
        "code_location": issue.code_location,
        "fix_suggestion": issue.fix_suggestion,
        "status": issue.status,
        "created_at": issue.created_at.isoformat(),
    }


def validate_ears_syntax(acceptance_criteria: str) -> dict[str, Any]:
    """验证验收标准是否符合 EARS 句式。

    5种EARS句式：
    1. Ubiquitous: THE <system> SHALL <action>
    2. Event-driven: WHEN <trigger> THE <system> SHALL <action>
    3. State-driven: WHILE <state> THE <system> SHALL <action>
    4. Optional: WHERE <feature> THE <system> SHALL <action>
    5. Unwanted: IF <condition> THEN THE <system> SHALL <action>
    """
    if not acceptance_criteria:
        return {"valid": False, "message": "验收标准为空"}

    # EARS 句式模式
    ears_patterns = [
        r'THE\s+\w+\s+SHALL\s+\w+',  # Ubiquitous
        r'WHEN\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # Event-driven
        r'WHILE\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # State-driven
        r'WHERE\s+.+\s+THE\s+\w+\s+SHALL\s+\w+',  # Optional
        r'IF\s+.+\s+THEN\s+THE\s+\w+\s+SHALL\s+\w+',  # Unwanted
    ]

    # 检查是否匹配任意一种句式
    for pattern in ears_patterns:
        if re.search(pattern, acceptance_criteria, re.IGNORECASE):
            return {"valid": True, "pattern": "EARS"}

    # 检查是否为 BDD Given/When/Then 格式
    bdd_pattern = r'(Given|When|Then)\s+.+'
    if re.search(bdd_pattern, acceptance_criteria, re.IGNORECASE | re.MULTILINE):
        return {"valid": True, "pattern": "BDD"}

    # 检查中文 EARS 句式
    chinese_ears_patterns = [
        r'系统应当|系统必须|系统应该',  # Ubiquitous
        r'当.*时.*系统.*应当|当.*时.*系统.*必须',  # Event-driven
        r'在.*状态下.*系统.*应当|在.*期间.*系统.*必须',  # State-driven
    ]

    for pattern in chinese_ears_patterns:
        if re.search(pattern, acceptance_criteria):
            return {"valid": True, "pattern": "EARS_Chinese"}

    return {
        "valid": False,
        "message": "验收标准不符合 EARS 或 BDD 格式",
        "suggestion": "建议使用 EARS 句式（如：WHEN...THE SYSTEM SHALL...）或 BDD 格式（如：Given...When...Then...）"
    }


def _project_base_dir() -> str:
    """解析项目代码根目录：优先 PROJECT_BASE_DIR，否则取 Django BASE_DIR 的父目录（平台根）。

    统一入口，避免 analyze_codebase / 证据哈希 / 漂移检测各用一套根目录导致 worktree 下读错文件树。
    """
    override = os.environ.get("PROJECT_BASE_DIR")
    if override:
        return override
    from django.conf import settings
    return str(Path(settings.BASE_DIR).parent)


def _file_content_hash(file_path: str, line_number: int | None = None) -> str:
    """计算证据指向代码内容的 sha256：有行号时哈希该行，否则哈希整个文件。"""
    if not file_path:
        return ""
    base = Path(_project_base_dir())
    target = (base / file_path).resolve()
    try:
        if not target.exists() or not target.is_file():
            return ""
        text = target.read_text(encoding="utf-8", errors="replace")
        if line_number:
            lines = text.splitlines()
            if 1 <= int(line_number) <= len(lines):
                payload = lines[int(line_number) - 1].strip()
            else:
                payload = text
        else:
            payload = text
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except Exception:
        return ""


def detect_requirement_drift(project_id: int, requirement_ids: list[int] | None = None) -> dict[str, Any]:
    """【阶段1.6】漂移检测：对照证据链的 content_hash 检查代码是否已变更，发现需求过时风险。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import (
        Requirement,
        RequirementDriftAlert,
        RequirementEvidence,
    )

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}

    if requirement_ids:
        requirements = Requirement.objects.filter(id__in=requirement_ids, project=project)
    else:
        requirements = Requirement.objects.filter(project=project, status="active")

    if not requirements.exists():
        return {"ok": True, "alerts": [], "message": "没有可检测的需求"}

    base = Path(_project_base_dir())
    alerts: list[dict[str, Any]] = []
    checked = 0

    for requirement in requirements:
        version = requirement.versions.filter(version_no=requirement.current_version).first()
        if not version:
            continue
        from apps.requirements_mgmt.repo_sources import resolve_evidence_file
        non_file_types = {"runtime_state", "runtime_api", "openapi", "legacy_blackbox"}
        for evidence in RequirementEvidence.objects.filter(requirement_version=version):
            if not evidence.content_hash:
                continue  # 老证据没有基线哈希，跳过
            ev_type = getattr(evidence, "source_type", "code_ast")
            if ev_type in non_file_types or str(evidence.file_path or "").startswith(("blackbox:", "runtime:", "openapi:")):
                continue
            checked += 1
            target = resolve_evidence_file(project, evidence.file_path, getattr(evidence, "repo_role", ""))
            drift_type = ""
            new_hash = ""
            description = ""

            if target is None or not target.exists() or not target.is_file():
                drift_type = "file_missing"
                description = f"证据文件已删除：{evidence.file_path}，需求可能已过时"
            else:
                try:
                    file_text = target.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    file_text = ""
                if evidence.line_number:
                    lines = file_text.splitlines()
                    if 1 <= int(evidence.line_number) <= len(lines):
                        payload = lines[int(evidence.line_number) - 1].strip()
                    else:
                        payload = file_text
                else:
                    payload = file_text
                new_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest() if file_text else ""
                if new_hash and new_hash != evidence.content_hash:
                    # 判断是否只是行号偏移：片段仍在文件中其它行
                    snippet = (evidence.snippet or "").strip()
                    if snippet and snippet in file_text:
                        drift_type = "line_shifted"
                        description = f"证据代码行号已偏移（{evidence.file_path}:{evidence.line_number}），内容仍在文件中"
                    else:
                        drift_type = "content_changed"
                        description = f"证据代码内容已变更：{evidence.file_path}:{evidence.line_number or '-'}"

            if not drift_type:
                continue

            # 去重：同一证据同类型已存在 open 告警则跳过
            if RequirementDriftAlert.objects.filter(
                requirement=requirement, evidence=evidence, drift_type=drift_type, status="open"
            ).exists():
                continue

            alert = RequirementDriftAlert.objects.create(
                requirement=requirement,
                evidence=evidence,
                drift_type=drift_type,
                description=description,
                file_path=evidence.file_path,
                old_hash=evidence.content_hash,
                new_hash=new_hash,
            )
            alerts.append({
                "id": alert.id,
                "requirement_id": requirement.id,
                "requirement_code": requirement.code,
                "drift_type": drift_type,
                "description": description,
                "file_path": evidence.file_path,
            })

    return {
        "ok": True,
        "checked_evidences": checked,
        "alerts": alerts,
        "alerts_count": len(alerts),
    }


def create_clarification_cards(project_id: int, requirement_ids: list[int] | None = None) -> dict[str, Any]:
    """【阶段1.7】把需求正文中的「待确认问题」拆成人工澄清卡片，供人工补业务背景。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement, RequirementClarification

    project = Project.objects.filter(id=project_id).first()
    if not project:
        return {"ok": False, "error": f"项目 #{project_id} 不存在"}

    if requirement_ids:
        requirements = Requirement.objects.filter(id__in=requirement_ids, project=project)
    else:
        requirements = Requirement.objects.filter(project=project, status="active")

    created: list[dict[str, Any]] = []
    for requirement in requirements:
        version = requirement.versions.filter(version_no=requirement.current_version).first()
        if not version:
            continue
        content = version.content or ""
        # 提取「待确认问题：」之后的段落
        match = re.search(r"待确认问题[:：]\s*\n?(.+)", content, re.DOTALL)
        if not match:
            continue
        block = match.group(1).strip()
        # 按行/分号拆成多条问题
        raw_items = re.split(r"[\n;；]+", block)
        questions = [q.strip(" -•\t") for q in raw_items if q.strip(" -•\t")]
        for question in questions:
            question = question[:500]
            if RequirementClarification.objects.filter(
                requirement=requirement, question=question, status="pending"
            ).exists():
                continue
            card = RequirementClarification.objects.create(
                requirement=requirement,
                question=question,
                status="pending",
            )
            created.append({
                "id": card.id,
                "requirement_id": requirement.id,
                "requirement_code": requirement.code,
                "question": question,
            })

    return {"ok": True, "cards": created, "count": len(created)}
