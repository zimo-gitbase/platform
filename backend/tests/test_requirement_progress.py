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
