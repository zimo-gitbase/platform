"""缺陷服务：免审批（Steven 2026-11-13 决策）。

失败自动建 BUG：指纹去重（同项目+同用例+同标题只建一单），自动挂钩用例与需求（含直连快照）。
"""
from __future__ import annotations
import hashlib
from django.db import transaction
from .models import Defect, DefectVersion

def _next_code(project) -> str:
    count = Defect.objects.filter(project=project).count() + 1
    while Defect.objects.filter(project=project, code=f"BUG-{count:03d}").exists():
        count += 1
    return f"BUG-{count:03d}"

def fingerprint(project_id: int, testcase_id: int, title: str) -> str:
    return hashlib.sha256(f"{project_id}:{testcase_id}:{title}".encode("utf-8")).hexdigest()[:32]

@transaction.atomic
def create_defect_from_failure(*, project, testcase, execution_result, title: str,
                               description: str = "", user=None):
    fp = fingerprint(project.id, testcase.id, title)
    existing = Defect.objects.filter(project=project, title=title).exclude(
        status__in=["closed", "verified"]).first()
    if existing is not None:
        defect, created = existing, False
    else:
        defect = Defect.objects.create(project=project, code=_next_code(project), title=title,
                                       module=getattr(testcase, "module", "") or "", module_node_id=getattr(testcase,"module_node_id",None),
                                       reporter=user, assignee=testcase.maintainer or user,
                                       iteration_found=getattr(testcase, "iteration", None),
                                       current_version=1, source="execution")
        DefectVersion.objects.create(defect=defect, version_no=1,
                                     description=description or title,
                                     reproduce_steps=[f"执行用例 {testcase.code} v{testcase.current_version}",
                                                      "查看执行证据", "实际结果与预期不符"],
                                     status_snapshot="new", created_by=user)
        created = True
    from apps.traceability.models import CaseDefectLink, RequirementDefectLink
    CaseDefectLink.objects.get_or_create(testcase=testcase, defect=defect,
                                         defaults={"testcase_version": testcase.current_version,
                                                   "execution_result": execution_result})
    for link in testcase.requirement_links.select_related("requirement").all():
        RequirementDefectLink.objects.get_or_create(
            requirement=link.requirement, defect=defect,
            defaults={"requirement_version": link.requirement_version, "via_testcase": testcase})
    return defect, created, fp
