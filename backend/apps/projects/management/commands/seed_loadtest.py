"""造大仓库压测数据：python manage.py seed_loadtest --cases 5200 ..."""
from __future__ import annotations

import random
import time

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.defects.models import Defect
from apps.executions.models import ExecutionResult, ExecutionRun, TestPlan
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase, TestCaseVersion
from apps.traceability.models import RequirementCaseLink


class Command(BaseCommand):
    help = "生成大仓库压测数据（需求/用例/执行/缺陷），默认项目 key=LOADTEST"

    def add_arguments(self, parser):
        parser.add_argument("--key", default="LOADTEST")
        parser.add_argument("--requirements", type=int, default=520)
        parser.add_argument("--cases", type=int, default=5200)
        parser.add_argument("--executions", type=int, default=2000)
        parser.add_argument("--defects", type=int, default=500)
        parser.add_argument("--clean", action="store_true", help="先删除同名项目")

    def handle(self, *args, **options):
        started = time.time()
        user = get_user_model().objects.filter(username="steven").first() or get_user_model().objects.first()
        key = options["key"]
        with transaction.atomic():
            existing = Project.objects.filter(key=key).first()
            if existing is not None:
                existing.delete()
            project = Project.objects.create(name=f"压测仓库 {key}", key=key, owner=user)
            reqs = [Requirement(project=project, code=f"LR-{i:04d}", title=f"压测需求 {i}",
                                status="active", current_version=1)
                    for i in range(1, options["requirements"] + 1)]
            Requirement.objects.bulk_create(reqs, batch_size=500)
            reqs = list(Requirement.objects.filter(project=project))
            RequirementVersion.objects.bulk_create(
                [RequirementVersion(requirement=r, version_no=1, content=f"需求 {r.code} 内容")
                 for r in reqs], batch_size=500)

            cases = [TestCase(project=project, code=f"LC-{i:05d}", title=f"压测用例 {i}",
                              kind="api", current_version=1, status="active")
                     for i in range(1, options["cases"] + 1)]
            TestCase.objects.bulk_create(cases, batch_size=1000)
            cases = list(TestCase.objects.filter(project=project))
            TestCaseVersion.objects.bulk_create(
                [TestCaseVersion(testcase=c, version_no=1, steps=[], test_data={}) for c in cases],
                batch_size=1000)
            links = [RequirementCaseLink(requirement=reqs[i % len(reqs)], requirement_version=1,
                                         testcase=c, testcase_version=1)
                     for i, c in enumerate(cases)]
            RequirementCaseLink.objects.bulk_create(links, batch_size=1000)

            plan = TestPlan.objects.create(project=project, name="压测计划", snapshot={})
            run = ExecutionRun.objects.create(plan=plan, status="finished", environment="loadtest")
            statuses = ["passed"] * 8 + ["failed", "skipped"]
            results = [ExecutionResult(run=run, testcase=cases[i % len(cases)], testcase_version=1,
                                       status=random.choice(statuses), evidence={})
                       for i in range(options["executions"])]
            ExecutionResult.objects.bulk_create(results, batch_size=1000)

            sev = ["critical", "major", "minor", "trivial"]
            ds = ["new", "fixed", "closed", "verified", "reopened"]
            Defect.objects.bulk_create(
                [Defect(project=project, code=f"LBUG-{i:04d}", title=f"压测缺陷 {i}",
                        severity=random.choice(sev), status=random.choice(ds), current_version=1)
                 for i in range(1, options["defects"] + 1)], batch_size=500)
        self.stdout.write(
            f"项目 {project.key}（id={project.id}）：需求 {len(reqs)}、用例 {len(cases)}、"
            f"执行 {options['executions']}、缺陷 {options['defects']}；"
            f"耗时 {int((time.time() - started) * 1000)}ms")
