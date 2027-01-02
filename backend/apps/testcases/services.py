from __future__ import annotations
from django.db import transaction
from .models import TestCase, TestCaseVersion

def _next_code(project) -> str:
    count = TestCase.objects.filter(project=project).count() + 1
    while TestCase.objects.filter(project=project, code=f"TC-{count:03d}").exists():
        count += 1
    return f"TC-{count:03d}"

@transaction.atomic
def create_testcase(project, title: str, kind: str = "api", user=None, steps=None,
                    preconditions: str = "", requirement=None, iteration=None,
                    priority: str | None = None, tags: list | None = None,
                    subject: str = "", origin: str = "manual", status: str = "active",
                    module: str = "") -> TestCase:
    from apps.core.module_views import normalize_module
    from .standard import normalize_case
    norm = normalize_case(title, kind, steps=steps, preconditions=preconditions,
                          priority=priority, subject=subject)
    resolved_module = normalize_module(module) or (getattr(requirement, "module", "") if requirement is not None else "")
    from apps.projects.module_catalog import node_for_path
    case = TestCase.objects.create(project=project, code=_next_code(project),
                                   title=norm["title"], kind=kind,
                                   module=resolved_module, module_node=node_for_path(project.pk,resolved_module),
                                   maintainer=user, iteration=iteration, current_version=1,
                                   status=status if status in ("draft", "active", "needs_review", "disabled") else "active",
                                   priority=norm["priority"], tags=tags or [],
                                   origin=origin if origin in ("manual", "discovery", "rule", "llm") else "manual")
    TestCaseVersion.objects.create(testcase=case, version_no=1,
                                   preconditions=norm["preconditions"],
                                   steps=norm["steps"], source="manual", created_by=user)
    if requirement is not None:
        from apps.traceability.models import RequirementCaseLink
        RequirementCaseLink.objects.create(requirement=requirement,
                                           requirement_version=requirement.current_version,
                                           testcase=case, testcase_version=1, created_by=user)
    return case
