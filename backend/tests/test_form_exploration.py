"""No provider, account, network target or pre-recorded live browser result required."""
from copy import deepcopy
import json
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.executions.models import ExecutionResult
from apps.executions.services import _validated_flow
from apps.flow_lab import analysis, probe
from apps.flow_lab.forms import compare, driver
from apps.flow_lab.exploration import graph
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import FlowStudy
from test_state_exploration import browser_installed

HERE = Path(__file__).resolve().parents[2] / "examples/form-counterexamples"
SPEC = dict(role="门店",action="退回库存",outcome="rejected",left="before.数量",right="db.数量")
VISIT = dict(role="团体领队",action="确认预约",outcome="success",left="first_ui.人数",right="db.人数")


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class FormsTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="联动表单",key="FORMS",owner=self.user)
        self.base = f"/api/projects/{self.project.id}/flows"
        self.rows = json.loads((HERE/"refunds.json").read_text())["traces"]

    def post(self, url, data, expected=200):
        response = self.client.post(url,data,content_type="application/json")
        self.assertEqual(response.status_code,expected,response.content[:220])
        return response.json()

    def test_offline_contradictions_and_missing_data(self):
        study = self.post(self.base,dict(adapter="import",traces=self.rows))
        url = f"{self.base}/{study['id']}/challenge"
        data = self.post(url,dict(spec=SPEC,revision=1))
        result, = data["comparisons"]["history"]
        self.assertEqual(result["support"],["return-1"])
        self.assertEqual(result["unknown"][0]["key"],"return-3")
        bad, = result["counterexamples"]
        self.assertEqual((bad["control"]["key"],bad["key"]),("return-1","return-2"))
        self.assertEqual(bad["control"]["field"],"件数")
        self.assertEqual(data["comparisons"]["suggestions"],[{"spec":SPEC,"count":1}])
        self.assertEqual([f["kind"] for f in data["graph"]["findings"]],["失败后变更"])
        self.post(url,dict(spec=SPEC,revision=1),409)
        again = self.post(url,dict(spec=SPEC,revision=2))
        self.assertEqual(again["comparisons"],data["comparisons"])
        self.assertEqual(again["traces"],study["traces"])
        self.assertFalse(self.project.testcases.exists())
        self.assertFalse(ExecutionResult.objects.exists())

    def test_failures_never_satisfy_success_rule(self):
        result = compare.compare(self.rows,dict(SPEC,outcome="success"))
        self.assertEqual(result["excluded"],3)
        self.assertEqual(result["support"]+result["counterexamples"],[])
        self.rows[1]["steps"][0]["db"]["数量"]=True
        self.assertEqual(len(compare.compare(self.rows,SPEC)["unknown"]),2)

    def test_no_one_variable_control_when_preconditions_also_change(self):
        self.rows[0]["steps"][0]["inputs"]["仓库"]="异地"
        self.assertIsNone(compare.compare(self.rows,SPEC)["counterexamples"][0]["control"])
        self.rows[0]["steps"][0]["inputs"]["仓库"]="本地"
        self.rows[0]["steps"][0]["before"]["门店编号"]=7
        self.assertIsNone(compare.compare(self.rows,SPEC)["counterexamples"][0]["control"])

    def test_graph_does_not_merge_different_inputs(self):
        data=graph.graph(self.rows)
        self.assertEqual(len({e["from"] for e in data["edges"]}),3)
        self.assertNotIn("结果分叉",[f["kind"] for f in data["findings"]])

    def test_permissions_and_restricted_comparisons(self):
        study=self.post(self.base,dict(adapter="import",traces=self.rows))
        url=f"{self.base}/{study['id']}/challenge"
        for changed in (dict(left="db.数量"),dict(outcome=[]),dict(right="db.unknown"),dict(role="其他"),
                        dict(script="x"),dict(action="missing")):
            self.post(url,dict(revision=1,spec={**SPEC,**changed}),400)
        viewer=get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        self.client.force_login(viewer)
        self.post(url,dict(revision=1,spec=SPEC),403)
        self.post(self.base,dict(adapter=driver.ADAPTER,limit=2),403)
        self.assertEqual(FlowStudy.objects.get().revision,1)

    def test_no_unknown_instructions_or_unbounded_values(self):
        with patch.object(probe,"chromium") as launch:
            for item in [dict(limit=False),dict(limit=0),dict(limit=33),dict(url="outside",limit=1),
                         dict(depth=2,limit=2),dict(inputs={"人数":5},limit=1)]:
                self.post(self.base,dict(adapter=driver.ADAPTER,**item),400)
            launch.assert_not_called()
        for values in ({"x":2**60},{"field":[]},{"a.b":1}):
            self.rows[0]["steps"][0]["inputs"]=values
            with self.assertRaises(ValueError):
                analysis.import_traces(self.rows)
        self.assertFalse(FlowStudy.objects.exists())

    def test_browser_down_never_writes_a_study(self):
        with patch.object(probe,"chromium",side_effect=probe.Unavailable("缺少浏览器")):
            self.post(self.base,dict(adapter=driver.ADAPTER,limit=2),503)
        self.assertFalse(FlowStudy.objects.exists())

    def test_explicitly_missing_storage_never_implies_unchanged_data(self):
        for trace in self.rows:
            step=trace["steps"][0]
            del step["db"],step["before"]
            step.update(storage="unobserved",api={"http":200,"state":"已退回"})
        self.rows[0]["steps"][0]["ui"]["state"]="已退回"
        data=self.post(self.base,dict(adapter="import",traces=self.rows))
        self.assertEqual(data["traces"][1]["assessment"]["classification"],"conflict")
        self.assertTrue(all(n["db"] is None for n in data["graph"]["nodes"]))
        self.assertTrue(all("data" not in [r["kind"] for r in point.observations]
                            for point in self.project.behavior_reviews.all()))
        spec=dict(SPEC,left="api.state",right="ui.state",outcome="success")
        result=compare.compare(self.rows,spec)
        self.assertTrue(all(not c["control"] for c in result["counterexamples"]))
        self.assertEqual(len(result["counterexamples"]),2)
        self.rows[0]["steps"][0]["db"]={"state":"已退回"}
        self.post(self.base,dict(adapter="import",traces=self.rows),400)

    def test_suggestions_are_not_decisions(self):
        rows=deepcopy(self.rows)
        rows[1]["steps"][0]["db"]["数量"]=True
        self.assertEqual(compare.suggestions(rows),[])
        data=self.post(self.base,dict(adapter="import",traces=self.rows))
        self.assertEqual(data["comparisons"]["history"],[])
        self.assertTrue(all(not p.decision and not p.published_at for p in self.project.behavior_reviews.all()))

    @skipUnless(browser_installed(),"需要 Chromium 和 Playwright")
    def test_browser_dialog_boundaries_comparison_and_frozen_form_replay(self):
        study=self.post(self.base,dict(adapter=driver.ADAPTER,limit=24))
        meta=study["exploration"]
        self.assertEqual(len(study["traces"]),21)
        self.assertEqual(meta["remaining"],0)
        self.assertEqual([b["invalid"][0]["reason"] for b in meta["blocked"]],
                         ["valueMissing","rangeUnderflow","rangeOverflow"])
        self.assertTrue(all(b["posts"]==0 and b["before"]==b["after"] for b in meta["blocked"]))
        self.assertEqual(len(meta["variants"]),3)
        url=f"{self.base}/{study['id']}"
        study=self.post(url+"/challenge",dict(spec=VISIT,revision=1))
        result,=study["comparisons"]["history"]
        self.assertEqual((len(result["support"]),len(result["counterexamples"]),result["excluded"]),(16,2,3))
        bad=result["counterexamples"][0]
        self.assertEqual((bad["control"]["control"],bad["control"]["counter"]),(4,5))
        trace=next(t for t in study["traces"] if t["key"]==bad["key"])
        self.assertEqual(trace["assessment"]["classification"],"conflict")
        self.assertEqual(trace["steps"][-1]["requests"][0]["path"],"/confirm")
        review=self.base.replace("flows","behavior-reviews")+f"/{trace['point']}"
        rules=[dict(step=i,field=f,expected=v) for i,f,v in json.loads((HERE/"decision.json").read_text())["rules"]]
        decision=dict(claim="人数一致",risk="预约缺人",counterexample="领队未计入",
                      verification="读回凭证与余位",decision_ref="VISIT-08",path_rules=rules)
        self.post(review,dict(revision=1,decision=decision))
        self.post(review+"/publish",dict(revision=2),400)
        self.post(review,dict(revision=2,decision={"resolution":"独立决定要求所有人计入"}))
        plan=self.post(review+"/publish",dict(revision=3))["plan_id"]
        execute=f"/api/plans/{plan}/run"
        failed=self.post(execute,{"base_url":"lab://observed"})["details"][0]
        self.assertTrue(failed["defect"]["created"])
        self.assertEqual([d["field"] for d in failed["flow"]["differences"]],["ui.人数","db.人数","reload.人数"])
        self.assertTrue(_validated_flow(failed["flow"]))
        for change in ({"inputs":{"人数":1}},{"choice":1},{"version":"old"}):
            self.assertFalse(_validated_flow({**failed["flow"],**change}))
        broken=deepcopy(failed["flow"])
        del broken["steps"][-1]["reload"]
        self.assertFalse(_validated_flow(broken))
        fixed=self.post(execute,{"base_url":"lab://corrected"})["details"][0]
        self.assertEqual(fixed["status"],"passed")
        self.assertEqual(failed["flow"]["inputs"],fixed["flow"]["inputs"])
        self.assertEqual(fixed["flow"]["rules"],rules)
        self.assertEqual(ExecutionResult.objects.count(),2)
