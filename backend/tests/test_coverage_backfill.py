"""需求覆盖补齐：规则补齐、幂等、每需求多条、取消。"""
from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import CoverageJob, TestCase as TestCaseModel
from apps.testcases import coverage


class CoverageBackfillTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("cov", password="x")
        self.project = Project.objects.create(name="覆盖项目", key="COV", owner=self.user)
        self.reqs = []
        for i in range(3):
            req = Requirement.objects.create(project=self.project, code=f"REQ-00{i+1}",
                                             title=f"需求{i+1}", current_version=1, status="active")
            RequirementVersion.objects.create(requirement=req, version_no=1,
                                              content=f"需求{i+1}的内容", source="manual")
            self.reqs.append(req)

    def _run(self, **kwargs):
        job = coverage.start_job(self.project, user=self.user, background=False, **kwargs)
        job.refresh_from_db()
        return job

    def test_runs_cases_for_every_requirement(self):
        job = self._run(mode="rule", per_requirement=1)
        self.assertEqual(job.status, "done")
        self.assertEqual(job.total, 3)
        self.assertEqual(job.created_cases, 3)
        self.assertEqual(TestCaseModel.objects.filter(project=self.project).count(), 3)
        for req in self.reqs:
            self.assertEqual(req.case_links.count(), 1)

    def test_idempotent_skips_covered(self):
        self._run(mode="rule", per_requirement=1)
        job = self._run(mode="rule", per_requirement=1)
        self.assertEqual(job.total, 0)
        self.assertEqual(job.created_cases, 0)
        self.assertEqual(TestCaseModel.objects.filter(project=self.project).count(), 3)

    def test_multiple_cases_per_requirement(self):
        job = self._run(mode="rule", per_requirement=2)
        self.assertEqual(job.created_cases, 6)
        self.assertEqual(self.reqs[0].case_links.count(), 2)

    def test_cancel_stops_work(self):
        job = CoverageJob.objects.create(project=self.project, mode="rule", only_uncovered=True)
        coverage.cancel_job(job)
        coverage.run_job(job.id)
        job.refresh_from_db()
        self.assertEqual(job.status, "cancelled")
        self.assertEqual(TestCaseModel.objects.filter(project=self.project).count(), 0)

    def test_llm_mode_falls_back_to_rule(self):
        from apps.core import llm
        original = llm.chat_json
        llm.chat_json = lambda *a, **k: None
        self.addCleanup(setattr, llm, "chat_json", original)
        job = self._run(mode="llm", per_requirement=1, ai_limit=2)
        self.assertEqual(job.status, "done")
        # 前 2 条走 AI（失败回退规则 4 条），第 3 条走规则 1 条
        self.assertGreaterEqual(job.created_cases, 4)
        self.assertEqual(TestCaseModel.objects.filter(project=self.project).count(), job.created_cases)
