"""Requirement list facts used for the next step in Test Management."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.projects.models import Project
from apps.requirements_mgmt.models import RequirementClarification, RequirementReviewIssue
from apps.requirements_mgmt.services import create_requirement
from apps.testcases.services import create_testcase
from apps.traceability.models import RequirementCaseLink


class RequirementProgressTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username="reviewer")
        self.project = Project.objects.create(key="GUIDE", name="Guide", owner=self.user)
        self.client.force_login(self.user)
        self.url = f"/api/projects/{self.project.id}/requirements/"
        self.req = create_requirement(self.project, "Requirement", "content", acceptance="acceptance", user=self.user)

    def row(self):
        result = self.client.get(self.url)
        self.assertEqual(result.status_code, 200)
        return next(r for r in result.json()["requirements"] if r["id"] == self.req.id)

    def test_review_exposes_saved_criteria(self):
        result = self.client.get(f"/api/requirements/{self.req.id}/")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["versions"][0]["acceptance_criteria"], "acceptance")

    def test_pending_review_follows_issues_and_questions_only_for_this_requirement(self):
        other = create_requirement(self.project, "Other", "content", user=self.user)
        RequirementReviewIssue.objects.create(requirement=other, category="omission", description="Other")
        self.assertFalse(self.row()["needs_review"])
        issue = RequirementReviewIssue.objects.create(
            requirement=self.req, category="scenario_gap", description="Missing boundary"
        )
        self.assertTrue(self.row()["needs_review"])
        card = RequirementClarification.objects.create(requirement=self.req, question="Which boundary?")
        issue.status = "resolved"
        issue.save()
        self.assertTrue(self.row()["needs_review"])
        card.status = "answered"
        card.save()
        self.assertFalse(self.row()["needs_review"])
        issue.status = "open"
        issue.save()
        self.assertTrue(self.row()["needs_review"])

    def test_only_active_current_links_qualify_without_changing_historical_counts(self):
        self.assertFalse(self.row()["current_active_case_ids"])
        case = create_testcase(self.project, "Check", user=self.user, requirement=self.req)
        self.assertEqual(self.row()["current_active_case_ids"], [case.pk])
        for status in ("draft", "disabled", "needs_review"):
            case.status = status
            case.save()
            self.assertFalse(self.row()["current_active_case_ids"])
        case.status = "active"
        case.current_version += 1
        case.save()
        self.assertFalse(self.row()["current_active_case_ids"])
        link = RequirementCaseLink.objects.get(requirement=self.req, testcase=case)
        link.testcase_version = case.current_version
        link.save()
        self.assertEqual(self.row()["current_active_case_ids"], [case.pk])
        self.req.current_version += 1
        self.req.save()
        row = self.row()
        self.assertFalse(row["current_active_case_ids"])
        self.assertEqual(row["case_count"], 1)
        new = create_testcase(self.project, "Current check", user=self.user, requirement=self.req)
        for _ in range(3):
            RequirementReviewIssue.objects.create(requirement=self.req, category="omission", description="Review")
        row = self.row()
        self.assertEqual(row["current_active_case_ids"], [new.pk])
        self.assertTrue(row["needs_review"])
        self.assertEqual(row["case_count"], 2)

    def test_current_script_and_run_facts_never_reuse_old_versions(self):
        from apps.codegen.models import TestCodeArtifact, CodeVersion
        from apps.executions.models import TestPlan, ExecutionRun, ExecutionResult
        case = create_testcase(self.project, "Real case", user=self.user, requirement=self.req)
        artifact = TestCodeArtifact.objects.create(testcase=case, kind="api", file_path="test_case.py")
        CodeVersion.objects.create(artifact=artifact, version_no=1, content="pass",
                                   based_on_testcase_version=1, source="manual_edit")
        plan = TestPlan.objects.create(project=self.project, name="Guide regression")
        run = ExecutionRun.objects.create(plan=plan, status="finished")
        result = ExecutionResult.objects.create(run=run, testcase=case, testcase_version=1,
            code_version=1, status="passed", requirement_refs=[{"code":self.req.code,"version":1}])
        def row():
            r = self.client.get(f"/api/projects/{self.project.pk}/testcases/")
            self.assertEqual(r.status_code, 200, r.content)
            return next(x for x in r.json()["testcases"] if x["id"] == case.pk)
        self.assertEqual((row()["current_script_state"], row()["current_run_status"]), ("ready", "passed"))
        artifact.status = "stale"
        artifact.save()
        self.assertEqual((row()["current_script_state"], row()["current_run_status"]), ("review", ""))
        # A new code revision invalidates the old result without changing its history.
        artifact.status = "fresh"
        artifact.current_version = 2
        artifact.save()
        CodeVersion.objects.create(artifact=artifact, version_no=2, content="pass",
                                   based_on_testcase_version=1, source="manual_edit")
        self.assertEqual((row()["current_script_state"], row()["current_run_status"]), ("ready", ""))
        self.assertEqual(row()["last_status"], "passed")
        result.code_version = 2
        result.requirement_refs = []
        result.save()
        self.assertEqual(row()["current_run_status"], "")
        result.requirement_refs = [{"code":self.req.code, "version":1}]
        result.save()
        self.assertEqual(row()["current_run_status"], "passed")
        case.current_version = 2
        case.save()
        self.assertEqual((row()["current_script_state"], row()["current_run_status"]), ("review", ""))
