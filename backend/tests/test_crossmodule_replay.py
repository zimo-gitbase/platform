"""Formal execution binds a real capture, its reviewed case, exact script and target.

Captured evidence used below comes from the local ticket application; intentionally
edited copies only exercise negative admission and are never considered successful runs.
"""
from copy import deepcopy
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from apps.defects.models import Defect
from apps.executions import reviewed_replay
from apps.executions.models import ExecutionResult
from apps.flow_lab import journeys, oracle, probe, services
from apps.flow_lab.crossmodule import driver
from apps.projects.models import Project
from apps.requirements_mgmt import behavior_review
from test_state_exploration import browser_installed


RULES = [
    {"step": 1, "field": "db.tickets", "expected": 1},
    {"step": 2, "field": "db.paid_cents", "expected": 3600},
    {"step": 4, "field": "db.refund_count", "expected": 1},
    {"step": 4, "field": "db.refund_cents", "expected": 3600},
    {"step": 4, "field": "reload.receipt_cents", "expected": 3600},
]


class FrozenBoundaryUnitTests(SimpleTestCase):
    def test_modified_source_and_wrong_language_never_call_runner(self):
        # No browser, DB or live target needed to reject mismatched code.
        check = {"mode": "journey", "adapter": driver.ADAPTER}
        binding = reviewed_replay.Binding("journey", check)
        case = SimpleNamespace(code="TC-7")
        exact = journeys.render(case.code, check)
        runner = Mock(side_effect=AssertionError("未验证脚本不应提交给执行器"))
        for source, language, target in (
            ("def test_other(): pass", "py", "lab://observed"),
            (exact, "ts", "lab://observed"),
            (exact, "py", "lab://another"),
        ):
            with self.subTest(language=language, target=target):
                result = reviewed_replay.run_bound(case, binding, source, language, target, runner)
                self.assertTrue(result["skipped"])
                self.assertFalse(result["passed"])
        runner.assert_not_called()


@skipUnless(browser_installed(), "requires local Chromium and Playwright")
@override_settings(PLATFORM_AUTH_REQUIRED=False)
class PublishedReplayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create(username="replay-owner", is_staff=True)
        cls.project = Project.objects.create(key="FROZEN", name="多人售票", owner=cls.owner)
        with probe.chromium() as browser:
            observed = driver.replay(browser, "ticket-redelivery")
            cls.corrected = driver.replay(browser, "ticket-redelivery", corrected=True)
        study = services.create(cls.project, cls.owner, [observed], driver.ADAPTER)
        point = study.points.get()
        draft = behavior_review.save_draft(cls.project, point.pk, point.revision, {
            "claim": "最后一张票只售出一次，同一退款事件只入账一次",
            "risk": "重复退款", "counterexample": "重试导致重复扣账",
            "verification": "验证同一事件的回执及逐笔退款", "decision_ref": "人工确认：TICKET-36",
            "resolution": "两笔退款不等于两次应退，逐笔核对", "path_rules": RULES,
        })
        published = behavior_review.publish(cls.project, point.pk, draft.revision, cls.owner)
        cls.case, cls.plan = published.testcase, published.plan
        cls.artifact = cls.case.code_artifacts.get()
        cls.version = cls.case.versions.get(version_no=1)
        cls.script = cls.artifact.versions.get(version_no=1)
        cls.check = cls.version.test_data["reviewed_check"]

    def setUp(self):
        self.client.force_login(self.owner)
        self.single = f"/api/testcases/{self.case.pk}/run"
        self.planned = f"/api/plans/{self.plan.pk}/run"

    def post(self, endpoint, target):
        response = self.client.post(endpoint, {"base_url": target}, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content[:500])
        return response.json()

    def cell(self, raw=None):
        steps = deepcopy(self.corrected["steps"] if raw is None else raw)
        differences = oracle.compare(steps, self.check["rules"])
        return {**deepcopy(self.check), "steps": steps, "build": "lab://corrected",
                "differences": differences, "summary": "\n".join(map(oracle.describe, differences))}

    def outcome(self, cell):
        key = self.case.code.lower().replace("-", "_")
        return {"passed": not cell["differences"], "skipped": False, "output": cell["summary"],
                "exit_code": int(bool(cell["differences"])), "flows": {key: cell}}

    def test_individual_and_plan_run_the_frozen_claim_on_two_real_builds(self):
        self.assertEqual(self.script.content, journeys.render(self.case.code, self.check))
        self.assertTrue(self.case.title.startswith(driver.TITLE + " · "))
        self.assertNotIn("db.refund_cents", self.case.title)
        observed = self.post(self.single, "lab://observed")
        self.assertEqual(observed["status"], "failed", str(observed.get("reason", ""))[:300])
        self.assertTrue(observed["defect"]["created"])
        self.assertEqual({(d["field"], d["actual"]) for d in observed["flow"]["differences"]},
                         {("db.refund_count", 2), ("db.refund_cents", 7200)})
        self.assertEqual(observed["flow"]["steps"][-1]["consistency"]["status"], "conflict")
        corrected = self.post(self.planned, "lab://corrected")
        self.assertEqual((corrected["passed"], corrected["failed"], corrected["skipped"]), (1, 0, 0))
        cell = corrected["details"][0]["flow"]
        self.assertEqual(cell["rules"], observed["flow"]["rules"])
        self.assertEqual(cell["steps"][-1]["consistency"]["status"], "observed")
        self.assertEqual(Defect.objects.count(), 1)

    def assert_skipped_at_both_entrypoints(self):
        one = self.post(self.single, "lab://corrected")
        two = self.post(self.planned, "lab://corrected")
        self.assertEqual(one["status"], "skipped")
        self.assertEqual((two["skipped"], two["passed"], two["failed"]), (1, 0, 0))
        self.assertNotIn("flow", one)
        self.assertNotIn("flow", two["details"][0])
        self.assertFalse(Defect.objects.exists())
        self.assertFalse(ExecutionResult.objects.exclude(status="skipped").exists())

    def test_edited_script_even_without_its_marker_does_not_execute(self):
        self.script.content = "def test_placeholder():\n    assert True\n"
        self.script.save(update_fields=["content"])
        with patch("apps.executions.services.run_artifact_code") as single, \
             patch("apps.executions.plans.run_artifact_code") as plan:
            self.assert_skipped_at_both_entrypoints()
        single.assert_not_called()
        plan.assert_not_called()

    def test_changing_case_expected_and_rerendering_code_does_not_change_published_decision(self):
        changed = deepcopy(self.check)
        changed["rules"][2]["expected"] = 2
        self.version.test_data = {**self.version.test_data, "reviewed_check": changed}
        self.version.save(update_fields=["test_data"])
        self.script.content = journeys.render(self.case.code, changed)
        self.script.save(update_fields=["content"])
        with patch("apps.executions.services.run_artifact_code") as single, \
             patch("apps.executions.plans.run_artifact_code") as plan:
            self.assert_skipped_at_both_entrypoints()
        single.assert_not_called()
        plan.assert_not_called()

    def test_edited_results_are_incomplete_not_product_defects(self):
        changed_cases = []
        cell = self.cell()
        changed_cases.append(("wrong reported target", {**cell, "build": "lab://observed"}))
        changed_cases.append(("wrong decision", {**cell, "decision_ref": "different"}))
        changed_cases.append(("wrong scenario", {**cell, "scenario": "ticket-paid"}))
        altered_rules = deepcopy(cell)
        altered_rules["rules"] = [{"step": 4, "field": "db.refund_count", "expected": 1}]
        changed_cases.append(("narrower self-consistent rule set", altered_rules))
        wrong_event = deepcopy(cell)
        wrong_event["steps"][-1]["checkpoint"]["refund_entries"][0]["event_id"] = "another-event"
        changed_cases.append(("unrelated ledger", wrong_event))
        missing = deepcopy(cell)
        del missing["steps"][-1]["checkpoint"]["deliveries"]
        changed_cases.append(("missing deliveries", missing))
        wrong_raw = deepcopy(cell)
        for step in wrong_raw["steps"]:
            step["checkpoint"]["build"] = "observed"
        changed_cases.append(("target not witnessed", wrong_raw))
        for label, changed in changed_cases:
            with self.subTest(label=label):
                outcome = self.outcome(changed)
                with patch("apps.executions.services.run_artifact_code", return_value=outcome), \
                     patch("apps.executions.plans.run_artifact_code", return_value=outcome):
                    self.assert_skipped_at_both_entrypoints()

    def test_missing_frozen_requirement_cannot_produce_a_formal_plan_result(self):
        self.plan.snapshot["cases"][0]["requirement_refs"] = []
        self.plan.save(update_fields=["snapshot"])
        with patch("apps.executions.plans.run_artifact_code") as run:
            result = self.post(self.planned, "lab://corrected")
        run.assert_not_called()
        self.assertEqual((result["skipped"], result["failed"], result["passed"]), (1, 0, 0))
        self.assertIn("来源需求版本", result["details"][0]["reason"])
        self.assertFalse(Defect.objects.exists())

    def test_absent_or_misnamed_witness_cannot_be_a_passing_single_or_plan(self):
        cell = self.cell()
        for flows in ({}, {"tc_other": cell}):
            wrong = {**self.outcome(cell), "flows": flows}
            with patch("apps.executions.services.run_artifact_code", return_value=wrong), \
                 patch("apps.executions.plans.run_artifact_code", return_value=wrong):
                self.assert_skipped_at_both_entrypoints()
