"""Graph and API boundaries, plus real Chromium evidence on both isolated applications."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.executions.models import ExecutionResult
from apps.flow_lab import probe
from apps.flow_lab.exploration import checks, graph, search
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt import behavior_review
from apps.requirements_mgmt.models import BehaviorReview, FlowStudy

HERE = Path(__file__).resolve().parents[2] / "examples/state-exploration"


def documents():
    return json.loads((HERE / "document-traces.json").read_text())["traces"]


def browser_installed():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    if os.environ.get("CHROMIUM_PATH") or shutil.which("chromium"):
        return True
    with sync_playwright() as pw:
        return Path(pw.chromium.executable_path).is_file()


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class ExplorationTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create(username="steven")
        self.project = Project.objects.create(name="隔离探索",key="LAB",owner=self.owner)
        self.base = f"/api/projects/{self.project.id}/flows"
        self.review = self.base.replace("flows","behavior-reviews")

    def post(self, url, data, status=200):
        response = self.client.post(url,data,content_type="application/json")
        self.assertEqual(response.status_code,status,response.content[:180])
        return response.json()

    def test_import_only_links_witnessed_steps_and_identifies_missing_controls(self):
        data = self.post(self.base,{"adapter":"import","traces":documents()})
        model = data["graph"]
        self.assertEqual(len(model["nodes"]),3)
        self.assertEqual(len(model["edges"]),2)
        self.assertEqual(model["edges"][0]["to"],model["edges"][1]["from"])
        self.assertEqual(model["findings"][0]["kind"],"失败后变更")
        self.assertEqual([g["action"] for g in model["missing"]],["另存副本","发布"])
        self.assertEqual(len(data["traces"][1]["steps"]),1)
        self.post(f"{self.base}/{data['id']}/expand",{"revision":1,"index":0},400)
        self.assertFalse(self.project.testcases.exists())

    def test_unexplored_button_is_an_idempotent_hypothesis(self):
        data = self.post(self.base,{"adapter":"import","traces":documents()})
        url=f"{self.base}/{data['id']}/hypothesis"
        first=self.post(url,{"index":0})
        self.assertEqual(first,self.post(url,{"index":0}))
        point=BehaviorReview.objects.get(id=first["id"])
        self.assertEqual(behavior_review.assessment(point.observations)["classification"],"hypothesis")
        point.decision=dict(claim="保存副本",risk="覆盖",verification="检查原稿",counterexample="数据被覆盖",
                            decision_ref="DEC-1",field="status",path="/draft",status="200",expected_json='"ok"')
        point.save()
        self.post(f"{self.review}/{point.id}/publish",{"revision":1},400)
        for index in (True,-1,2):
            self.post(url,{"index":index},400)
        self.assertFalse(self.project.testcases.exists())

    def test_no_executable_directives_or_unknown_targets(self):
        with patch("apps.flow_lab.probe.chromium") as launch:
            for data in ({"adapter":"walk-other","depth":2,"limit":5},
                         {"adapter":"walk-library","url":"unregistered","depth":2,"limit":5},
                         {"adapter":["walk-library"],"depth":2,"limit":5}):
                self.post(self.base,data,400)
            for k,v in [("controls","bad"),("next_disabled",[None]),("log",[]),
                        ("reload",{"state":False}),("before_ui",{"view":3}),("execute","move")]:
                traces=documents()
                traces[0]["steps"][0][k]=v
                self.post(self.base,{"adapter":"import","traces":traces},400)
            launch.assert_not_called()
        self.assertFalse(FlowStudy.objects.exists())

    def test_user_must_be_project_writer(self):
        viewer=get_user_model().objects.create(username="viewer")
        ProjectMember.objects.create(project=self.project,user=viewer,role="viewer")
        data=self.post(self.base,{"adapter":"import","traces":documents()})
        self.client.force_login(viewer)
        self.post(self.base,{"adapter":"walk-library","depth":1,"limit":1},403)
        self.post(f"{self.base}/{data['id']}/hypothesis",{"index":0},403)
        self.post(f"{self.base}/{data['id']}/expand",{"revision":1,"index":0},403)

    def test_role_comparison_requires_matching_data_and_view(self):
        first=documents()[0]
        denied=deepcopy(first)
        denied["key"]="visitor"
        step=denied["steps"][0]
        step["role"]="访客"
        step["api"]["http"]=403
        def differences():
            return [f["kind"] for f in graph.graph([first,denied])["findings"]]
        self.assertIn("角色差异",differences())
        step["before"]["tickets"]=1
        self.assertNotIn("角色差异",differences())
        step["before"]["tickets"]=0
        step["before_ui"]["view"]="草稿箱"
        self.assertNotIn("角色差异",differences())

    def test_second_run_retains_reload_conflict_even_if_edge_matches(self):
        a=documents()[0]
        b=deepcopy(a)
        b["key"]="edited"
        b["steps"][0]["reload"]["state"]="草稿"
        result=graph.graph([a,b])
        self.assertEqual(len(result["edges"]),1)
        self.assertEqual(result["findings"][0]["refs"],[{"key":"edited","step":1}])
        self.assertIn("跨层冲突",[f["kind"] for f in result["findings"]])

    def test_unrecorded_ui_is_never_inferred_from_storage(self):
        a,b = documents()
        del a["steps"][0]["ui"]["state"]
        data = self.post(self.base, {"adapter":"import", "traces":[a,b]})
        graph_data = data["graph"]
        self.assertIsNone(graph_data["nodes"][1]["state"])
        self.assertNotEqual(graph_data["edges"][0]["to"], graph_data["edges"][1]["from"])
        self.assertNotIn("刷新后变化", [f["kind"] for f in graph_data["findings"]])

    def test_view_jump_and_intermittent_denials_are_distinct_from_role_differences(self):
        a,b = documents()
        variation = deepcopy(a)
        variation["key"] = "sometimes_denied"
        variation["steps"][0]["api"]["http"] = 403
        b["steps"][0]["before_ui"]["view"] = "已归档"
        a["steps"].extend(b["steps"])
        findings = [f["kind"] for f in graph.graph([a,variation])["findings"]]
        self.assertIn("界面断点",findings)
        self.assertIn("结果分叉",findings)
        self.assertNotIn("角色差异",findings)

    def test_different_outcomes_and_broken_sequences_remain_open_questions(self):
        a,b=documents()
        alternate=deepcopy(a)
        alternate["key"]="alternate"
        alternate["steps"][0]["db"]["tickets"]=0
        alternate["steps"]+=b["steps"]
        findings=graph.graph([a,alternate])["findings"]
        self.assertTrue({"记录断点","结果分叉"} <= {f["kind"] for f in findings})

    def test_rule_validation_requires_a_final_assertion_and_correct_types(self):
        trace={"steps":[s["steps"][0] for s in documents()]}
        rule={"step":2,"field":"api.http","expected":409}
        checks.validate(trace,[rule])
        for rules in ([],[rule,rule],[dict(rule,step=1)],[dict(rule,step=True)],
                      [dict(rule,field="db.unknown")],[dict(rule,expected=True)],[dict(rule,expected=99)]):
            with self.assertRaises(ValueError):
                checks.validate(trace,rules)
        data=self.post(self.base,{"adapter":"import","traces":documents()})
        self.post(f"{self.review}/{data['traces'][0]['point']}",
                  {"revision":1,"decision":{"path_rules":[rule]}},400)

    def test_invalid_budgets_and_no_browser_cannot_create_evidence(self):
        with patch("apps.flow_lab.probe.chromium") as launch:
            for depth, limit in ((7,1),(0,1),(1,25),(True,1),(1,False)):
                with self.assertRaises(ValueError):
                    search.walk([],None,depth,limit)
                self.post(self.base,{"adapter":"walk-library","depth":depth,"limit":limit},400)
            launch.assert_not_called()
        with patch("apps.flow_lab.probe.chromium",side_effect=probe.Unavailable("缺少 Chromium")):
            self.post(self.base,{"adapter":"walk-library","depth":3,"limit":12},503)
        self.assertFalse(FlowStudy.objects.exists())

    @skipUnless(browser_installed(),"需要 Chromium 和 Playwright")
    def test_real_branch_resume_role_difference_and_frozen_replay(self):
        data=self.post(self.base,{"adapter":"walk-library","depth":3,"limit":14})
        self.assertEqual(len(data["traces"]),8)
        self.assertIn("角色差异",[r["kind"] for r in data["graph"]["findings"]])
        gaps=data["exploration"]["gaps"]
        i=next(i for i,g in enumerate(gaps) if g["action"]=="确认归还")
        url=f"{self.base}/{data['id']}/expand"
        self.post(url,{"index":0,"revision":1},400)
        self.post(url,{"index":i,"revision":1,"action":"unregistered"},400)
        new=self.post(url,{"index":i,"revision":1})
        self.post(url,{"index":i,"revision":1},409)
        self.assertEqual(new["traces"][:-1],data["traces"])
        path=new["traces"][-1]
        self.assertEqual(path["assessment"]["classification"],"conflict")
        last=path["steps"][-1]
        self.assertEqual((last["ui"]["state"],last["log"]["state"],last["db"]["state"],
                          last["reload"]["state"]),("已归还","已归还","借用中","借用中"))
        self.assertTrue(new["sources"])
        point=f"{self.review}/{path['point']}"
        claim=dict(claim="归还即更新",risk="重复处理",counterexample="只显示成功提示",
                   verification="确认归还后重新读取",decision_ref="LIB-DEC-04",
                   path_rules=[{"step":4,"field":k,"expected":"已归还"} for k in ("db.state","reload.state")])
        self.post(point,{"revision":1,"decision":claim})
        self.post(point+"/publish",{"revision":2},400)
        self.post(point,{"revision":2,"decision":{"resolution":"要求入账后才能确认"}})
        approved=self.post(point+"/publish",{"revision":3})
        plan_url=f"/api/projects/{self.project.pk}/plans/"
        ids=[approved["testcase_id"]]
        rebuilt=self.post(plan_url,{"name":"重新编排","testcase_ids":ids},201)
        self.assertEqual(rebuilt["snapshot"]["journey"],data["id"])
        normal=self.project.testcases.create(title="普通用例",kind="api",code="TC-OTHER")
        self.post(plan_url,{"name":"混合环境","testcase_ids":[normal.id,*ids]},400)
        self.post(f"/api/plans/{rebuilt['plan_id']}/schedule",{"base_url":"unsupported"},400)
        self.post(f"/api/plans/{rebuilt['plan_id']}/run",{"base_url":"unsupported"},400)
        execute=f"/api/plans/{approved['plan_id']}/run"
        self.post(execute,{"base_url":"unsupported"},400)
        failure=self.post(execute,{"base_url":"lab://observed"})
        self.assertEqual(failure["failed"],1)
        self.assertTrue(failure["details"][0]["defect"]["created"])
        corrected=self.post(execute,{"base_url":"lab://corrected"})
        self.assertEqual(corrected["passed"],1)
        self.assertEqual(ExecutionResult.objects.count(),2)
        self.assertEqual(self.project.requirements.count(),1)

    @skipUnless(browser_installed(),"需要 Chromium 和 Playwright")
    def test_other_product_exposes_unplanned_actions_without_reading_order_scenarios(self):
        with patch.object(probe,"variations",side_effect=AssertionError("must not read order paths")):
            study=self.post(self.base,{"adapter":"walk-orders","depth":2,"limit":5})
        self.assertEqual(len(study["traces"]),5)
        self.assertIn(404,[r["status"] for r in study["graph"]["edges"]])
        self.assertIn("路径上限",[g["reason"] for g in study["exploration"]["gaps"]])
        self.assertFalse(ExecutionResult.objects.exists())
