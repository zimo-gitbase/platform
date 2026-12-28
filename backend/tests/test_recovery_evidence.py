"""Recovery evidence is collected locally. A synthetic contract supplies expectations."""
from copy import deepcopy
import json
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.executions.models import ExecutionResult
from apps.executions.services import _validated_flow
from apps.flow_lab import probe
from apps.flow_lab.recovery import driver, windows
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import FlowStudy
from test_state_exploration import browser_installed

HERE = Path(__file__).resolve().parents[2]/"examples/recovery-evidence"
SAME = dict(field="db.累计出库",other="api.累计出库",by=2,through=3)
REFUND = dict(field="db.refunded",expected=4200,by=3,through=4)


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class RecoveryTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="退款",key="TICKET",owner=owner)
        self.base = f"/api/projects/{self.project.pk}/flows"
        self.rows = json.loads((HERE/"warehouse.json").read_text())["traces"]

    def post(self, url, data, status=200):
        response = self.client.post(url,data,content_type="application/json")
        self.assertEqual(response.status_code,status,response.content[:220])
        return response.json()

    def test_comparison_offline_history_and_revision(self):
        study = self.post(self.base,dict(adapter="import",traces=self.rows))
        path = f"{self.base}/{study['id']}"
        result = self.post(path+"/window",dict(spec=SAME,revision=1))
        analysis, = result["timeline"]["history"]
        self.assertEqual([r["status"] for r in analysis["rows"]],["relapse","stable","unknown","unknown"])
        self.assertEqual(analysis["rows"][0]["samples"][-1],dict(step=3,left=0,right=1,match=False))
        self.assertEqual(self.client.get(path).json()["timeline"],result["timeline"])
        self.post(path+"/window",dict(spec=SAME,revision=1),409)
        self.assertEqual(self.post(path+"/window",dict(spec=SAME,revision=2))["timeline"],result["timeline"])
        self.assertFalse(ExecutionResult.objects.exists())
        self.assertFalse(any(p.decision for p in self.project.behavior_reviews.all()))

    def test_unknown_bool_or_type_change_even_when_fields_match(self):
        for value in (True,"1"):
            step = self.rows[1]["steps"][2]
            step["db"]["累计出库"] = step["api"]["累计出库"] = value
            self.assertEqual(windows.compare(self.rows,SAME)["rows"][1]["status"],"unknown")

    def test_incomplete_crossmodule_evidence_overrides_apparent_equality(self):
        capture = json.loads((HERE.parents[1]/"docs/crossmodule-consistency/sample/study.json").read_text())
        spec = dict(field="ui.receipt_cents",other="db.refund_cents",by=3,through=4)
        full = next(t for t in capture["traces"] if t["key"]=="ticket-redelivery")
        verdict = windows.compare([full],spec)["rows"][0]
        self.assertEqual(verdict["status"],"unknown")
        self.assertIsNone(verdict["samples"][0]["match"])
        self.assertIn("回执丢失",verdict["samples"][0]["reason"])
        self.assertIs(verdict["samples"][1]["match"],False)
        partial = json.loads((HERE.parents[1]/"docs/crossmodule-consistency/sample/partial-input.json").read_text())
        partial["traces"][1]["steps"] *= 2
        study = self.post(self.base,dict(adapter="import",traces=partial["traces"]))
        result = self.post(f"{self.base}/{study['id']}/window",
                           dict(revision=1,spec=dict(field="ui.receipt_cents",other="reload.receipt_cents",by=1,through=2)))
        row = result["timeline"]["history"][0]["rows"][1]
        self.assertEqual(row["status"],"unknown")
        self.assertTrue(all(s.get("reason") and s["match"] is None for s in row["samples"]))

    def test_reject_bad_bounds_and_unobserved_fields(self):
        for change in [dict(by=False),dict(by=3),dict(through=21),dict(through="4"),dict(by=0),
                       dict(other="db.累计出库"),dict(other="ui.state"),dict(expected=0),
                       dict(field=[]),dict(field="db.未知"),dict(other={}),dict(code="invalid")]:
            with self.assertRaises(ValueError):
                windows.compare(self.rows,{**SAME,**change})
        for bad in [True,{},None,1.2,"1",2**54]:
            with self.assertRaises(ValueError):
                windows.compare(self.rows,dict(field="db.累计出库",by=2,through=3,expected=bad))

    def test_reject_unregistered_options_before_launch(self):
        with patch.object(probe,"chromium") as launch:
            for item in [dict(limit=4),dict(url="unknown"),dict(corrected=True),dict(depth=2,limit=3)]:
                self.post(self.base,dict(adapter=driver.ADAPTER,**item),400)
            launch.assert_not_called()
        with patch.object(probe,"chromium",side_effect=probe.Unavailable("缺少浏览器")):
            self.post(self.base,dict(adapter=driver.ADAPTER),503)
        self.assertFalse(FlowStudy.objects.exists())

    def test_viewer_cannot_collect_or_change_analysis(self):
        study = self.post(self.base,dict(adapter="import",traces=self.rows))
        viewer = get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        self.client.force_login(viewer)
        self.post(self.base,dict(adapter=driver.ADAPTER),403)
        self.post(f"{self.base}/{study['id']}/window",dict(revision=1,spec=SAME),403)
        self.assertEqual(FlowStudy.objects.get().revision,1)

    @skipUnless(browser_installed(),"需要 Chromium 和 Playwright")
    def test_concurrent_compensation_review_and_replay(self):
        study = self.post(self.base,dict(adapter=driver.ADAPTER))
        path = f"{self.base}/{study['id']}"
        self.assertEqual([t["key"] for t in study["traces"]],list(driver.SCHEDULES))
        for trace in study["traces"]:
            self.assertNotIn("退款服务不可用",trace["proposal"]["verification"])
            self.assertGreater(driver.overlap(trace["steps"][0]["requests"]),0)
            self.assertEqual(trace["steps"][0]["api"],dict(statuses="202/409",successes=1))
        change = self.post(path+"/window",dict(revision=1,spec=REFUND))
        self.assertEqual([r["status"] for r in change["timeline"]["history"][0]["rows"]],
                         ["relapse","stable","late","absent"])
        trace = study["traces"][0]
        self.assertEqual(trace["assessment"]["conflicts"][0]["signal"],"第 4 步累计退款")
        review = self.base.replace("flows","behavior-reviews")+f"/{trace['point']}"
        read = self.client.get(review).json()
        self.assertFalse(read["decision"])
        rules = [dict(step=i,field=f,expected=v) for i,f,v in json.loads((HERE/"decision.json").read_text())["rules"]]
        self.assertEqual(read["window_options"],[{"spec":REFUND,"rules":rules[:2]}])
        decision = dict(claim="每票只退一次",risk="重复入账",counterexample="重投重复记账",
                        verification="查流水和净额",decision_ref="TKT-42",path_rules=rules)
        self.post(review,dict(revision=1,decision=decision))
        self.post(review+"/publish",dict(revision=2),400)
        self.post(review,dict(revision=2,decision={"resolution":"以流水核对回执"}))
        plan = self.post(review+"/publish",dict(revision=3))["plan_id"]
        self.assertEqual(self.project.testcases.get().title,"末票争抢与退款补偿 · 确认丢失后重投 · 每票只退一次")
        execute = f"/api/plans/{plan}/run"
        self.post(execute,{"base_url":"unregistered"},400)
        failed = self.post(execute,{"base_url":"lab://observed"})["details"][0]
        self.assertTrue(failed["defect"]["created"])
        flow = failed["flow"]
        self.assertEqual([(d["step"],d["field"],d["actual"]) for d in flow["differences"]],
                         [(4,"db.refunded",8400),(4,"db.refunds",2),(4,"db.net",-4200)])
        self.assertTrue(_validated_flow(flow))
        for edit in (lambda s:s.pop(), lambda s:s[0]["requests"][1].update(start_us=s[0]["requests"][0]["end_us"]),
                     lambda s:s[0]["api"].update(successes=True),
                     lambda s:s[3]["db"].update(流水事件="refund-T1,refund-T2"),
                     lambda s:s[1].pop("at_us"), lambda s:s[2]["db"].pop("refunded"),
                     lambda s:s[3]["before"].update(paid=0),lambda s:s[3]["requests"][0].update(path="/unknown"),
                     lambda s:s[2]["log"].update(event="unknown")):
            broken = deepcopy(flow)
            edit(broken["steps"])
            self.assertFalse(_validated_flow(broken))
        self.assertFalse(_validated_flow({**flow,"differences":[]}))
        self.assertFalse(_validated_flow({**flow,"scenario":"late"}))
        self.assertFalse(_validated_flow({**flow,"version":"old"}))
        self.assertFalse(_validated_flow({**flow,"build":"lab://corrected"}))
        fixed = self.post(execute,{"base_url":"lab://corrected"})["details"][0]
        self.assertEqual(fixed["status"],"passed")
        self.assertEqual(fixed["flow"]["rules"],rules)
        self.assertEqual(fixed["flow"]["steps"][3]["log"]["结果"],"去重已确认")
        self.assertEqual(ExecutionResult.objects.count(),2)
        # Saving an unrelated script, including one without the journey marker, cannot
        # turn a reviewed journey into a pass. Both execution entries use the frozen case.
        case = self.project.testcases.get()
        artifact = case.code_artifacts.get()
        self.post(f"/api/code/{artifact.id}/save",{"content":"def test_unrelated(): assert 1 == 1"})
        manual = self.post(f"/api/projects/{self.project.id}/plans/",
                           dict(name="改写后",testcase_ids=[case.id]),201)
        with patch("apps.executions.services.run_with_autofix") as run:
            direct = self.post(f"/api/testcases/{case.id}/run",{})
            rebuilt = self.post(f"/api/plans/{manual['plan_id']}/run",{})["details"][0]
            run.assert_not_called()
        for row in (direct,rebuilt):
            self.assertEqual(row["status"],"skipped")
            self.assertIn("已复核的工件",row["reason"])
            self.assertNotIn("defect",row)
        # A valid record from the other target must also be rejected.
        with patch("apps.executions.services.run_with_autofix",return_value={
                "flows":{case.code.lower().replace("-","_"):fixed["flow"]},"passed":True,"output":"","exit_code":0}):
            mismatched = self.post(execute,{"base_url":"lab://observed"})["details"][0]
            self.assertEqual(mismatched["status"],"skipped")
            self.assertIn("冻结复核",mismatched["reason"])
