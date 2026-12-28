"""Project integration and negative admission tests for the registered workflow adapter."""
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.executions.models import ExecutionResult
from apps.flow_lab import probe
from apps.flow_lab.crossmodule import driver
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import FlowStudy
from test_state_exploration import browser_installed


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class CrossModuleApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="票务一致性", key="TICKETS", owner=self.owner)
        self.client.force_login(self.owner)
        self.url = f"/api/projects/{self.project.id}/flows"

    def post(self, url, body, expected=200):
        response = self.client.post(url, body, content_type="application/json")
        self.assertEqual(response.status_code, expected, response.content[:1000])
        return response.json()

    def test_reject_invalid_budgets_and_custom_targets_before_browser(self):
        with patch.object(probe, "chromium") as launch:
            for body in (
                {"adapter": driver.ADAPTER, "limit": True},
                {"adapter": driver.ADAPTER, "limit": 0},
                {"adapter": driver.ADAPTER, "limit": 5},
                {"adapter": driver.ADAPTER, "limit": "1"},
                {"adapter": driver.ADAPTER, "limit": 1, "url": "http://outside.invalid/"},
                {"adapter": driver.ADAPTER, "limit": 1, "depth": 2},
                {"adapter": "walk-external", "limit": 1},
            ):
                self.post(self.url, body, 400)
            launch.assert_not_called()
        self.assertFalse(FlowStudy.objects.exists())

    def test_read_only_and_cross_project_members_cannot_capture(self):
        model = get_user_model()
        stranger = model.objects.create(username="stranger")
        viewer = model.objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project, user=viewer, role="viewer")
        with patch.object(driver, "explore") as explore:
            for user in (stranger, viewer):
                self.client.force_login(user)
                self.post(self.url, {"adapter": driver.ADAPTER, "limit": 1}, 403)
            explore.assert_not_called()
        self.assertFalse(FlowStudy.objects.exists())

    def test_browser_failure_does_not_bury_a_partial_study(self):
        with patch.object(probe, "chromium", side_effect=probe.Unavailable("缺少 Chromium")):
            self.post(self.url, {"adapter": driver.ADAPTER, "limit": 1}, 503)
        self.assertFalse(FlowStudy.objects.exists())
        self.assertFalse(self.project.behavior_reviews.exists())

    @skipUnless(browser_installed(), "requires Chromium and Playwright")
    def test_real_capture_is_persisted_and_requires_independent_review(self):
        payload = self.post(self.url, {"adapter": driver.ADAPTER, "limit": 1})
        self.assertEqual(payload["adapter"], driver.ADAPTER)
        self.assertEqual(len(payload["traces"]), 1)
        trace = payload["traces"][0]
        self.assertEqual(trace["key"], "ticket-redelivery")
        self.assertEqual(len(trace["steps"]), 4)
        self.assertEqual(payload["exploration"]["remaining"], 3)
        for step in trace["steps"]:
            self.assertIn("checkpoint", step)
            self.assertIn("consistency", step)
        point = self.project.behavior_reviews.get(pk=trace["point"])
        self.assertFalse(point.decision)
        self.assertIsNone(point.published_at)
        self.assertFalse(self.project.testcases.exists())
        self.assertFalse(ExecutionResult.objects.exists())
        readback = self.client.get(f"{self.url}/{payload['id']}").json()
        self.assertEqual(readback["traces"], payload["traces"])
        review_url = self.url.replace("flows", "behavior-reviews") + f"/{point.pk}"
        self.post(review_url + "/publish", {"revision": 1}, 400)
        self.assertFalse(self.project.testcases.exists())
        self.post(f"{self.url}/{payload['id']}/expand", {"revision": 1, "index": 0}, 400)

    @skipUnless(browser_installed(), "requires Chromium and Playwright")
    def test_complete_capture_distinguishes_lost_ack_from_terminal_conflict(self):
        payload = self.post(self.url, {"adapter": driver.ADAPTER, "limit": 4})
        self.assertEqual(payload["exploration"]["remaining"], 0)
        traces = {trace["key"]: trace for trace in payload["traces"]}
        self.assertEqual(set(traces), set(driver.SCENARIOS))
        pending = traces["ticket-lost-ack"]["steps"][-1]["consistency"]
        self.assertEqual(pending["status"], "insufficient")
        self.assertEqual(pending["ack"], "lost_ack")
        final = traces["ticket-redelivery"]["steps"][-1]["consistency"]
        self.assertEqual(final["status"], "conflict")
        self.assertTrue(final["duplicate_refund"])
        self.assertEqual((final["refund_cents"], final["receipt_cents"]), (7200, 3600))
        compare_url = f"{self.url}/{payload['id']}/challenge"
        base = {"left": "ui.receipt_cents", "right": "db.refund_cents",
                "role": driver.ROLE, "outcome": "success"}
        pending_result = self.post(compare_url, {"revision": 1,
            "spec": {**base, "action": driver.ACTIONS[2]}})["comparisons"]["history"][0]
        self.assertFalse(pending_result["counterexamples"])
        self.assertEqual(pending_result["unknown"][0]["key"], "ticket-lost-ack")
        result = self.post(compare_url, {"revision": 2,
            "spec": {**base, "action": driver.ACTIONS[3]}})["comparisons"]["history"][0]
        self.assertEqual([row["key"] for row in result["counterexamples"]], ["ticket-redelivery"])
        self.assertTrue(all(not point.decision for point in self.project.behavior_reviews.all()))
        self.assertFalse(self.project.testcases.exists())
        self.assertFalse(ExecutionResult.objects.exists())
