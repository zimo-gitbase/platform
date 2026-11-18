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
                    preconditions: str = "", requirement=None, iteration=None) -> TestCase:
    case = TestCase.objects.create(project=project, code=_next_code(project), title=title, kind=kind,
                                   maintainer=user, iteration=iteration, current_version=1, status="active")
    TestCaseVersion.objects.create(testcase=case, version_no=1, preconditions=preconditions,
                                   steps=steps or [], source="manual", created_by=user)
    if requirement is not None:
        from apps.traceability.models import RequirementCaseLink
        RequirementCaseLink.objects.create(requirement=requirement,
                                           requirement_version=requirement.current_version,
                                           testcase=case, testcase_version=1, created_by=user)
    return case
