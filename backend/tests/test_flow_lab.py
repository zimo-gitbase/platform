"""Flow checks, separation of controls from observed behavior, and measured fault detection."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from apps.codegen.models import CodeVersion
from apps.executions.models import ExecutionResult
from apps.executions.services import _validated_flow, run_code_content
from apps.flow_lab import analysis, oracle, probe, services
from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.models import FlowStudy

# Explicitly synthetic input for unit tests. Browser tests below collect new traces.
TRACE = {"key":"delivery", "title":"申请配送", "steps":[
    {"action":"提交配送", "role":"申请人", "before":{"state":"已下单","parcels":0},
     "api":{"state":"已接单","http":200},"ui":{"text":"受理中","state":"已接单"},
     "db":{"state":"待接单","parcels":0}}]}


def decision_file():
    return json.loads((Path(__file__).resolve().parents[2]/"examples/order-flow/decisions.json").read_text())


def synthetic_cases():
    """Structural fixtures for validation and query count tests, never used as browser evidence."""
    rows = []
    for key,title,actions in probe.variations(["create","pay","ship","cancel"]):
        steps = []
        for action in actions:
            step = {**action, "before":{"state":"sample"},
                    "api":{"http":200,"state":"sample","successes":1,"statuses":"200,409"},
                    "ui":{"state":"sample","text":"样例"},
                    "db":{"state":"sample","stock":0,"orders":0,"paid":0,"refunded":0,"refunds":0,"net":0}}
            steps.append(step)
        rows.append({"key":key,"title":title,"steps":steps})
    return rows


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class FlowTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username="steven",is_staff=True)
        self.project = Project.objects.create(key="L",name="样例",owner=self.user)
        self.base = f"/api/projects/{self.project.pk}/flows"

    def post(self, path, data, status=200):
        response = self.client.post(self.base+path,data=data,content_type="application/json")
        self.assertEqual(response.status_code,status,response.content[:200])
        if status in (200,201):
            return response.json()

    def study(self):
        return services.create(self.project,self.user,synthetic_cases(),"orders")

    def approved(self):
        study = self.study()
        services.save(study,study.revision,decision_file())
        services.publish(study,study.revision,self.user)
        return study

    def test_imported_observations_cannot_execute_and_do_not_supply_oracles(self):
        data=self.post("",{"adapter":"import","traces":[TRACE]})
        self.assertEqual(data["traces"][0]["assessment"]["classification"],"conflict")
        self.assertEqual(data["model"]["edges"][0]["to"],"待接单")
        self.assertIn("未对照其他角色",data["model"]["questions"][0]["gaps"])
        self.assertEqual(data["draft"],{})
        self.post(f"/{data['id']}/publish",{"revision":1},400)
        self.post(f"/{data['id']}/campaigns",{},400)
        self.assertFalse(self.project.testcases.exists())

    def test_malformed_trajectories_and_external_target_are_rejected(self):
        for traces in [[],{},[TRACE,TRACE],[{**TRACE,"steps":[{}]}],
                       [{**TRACE,"steps":[{**TRACE["steps"][0],"outage":5}]}],
                       [{**TRACE,"steps":[{**TRACE["steps"][0],"api":{"http":True}}]}]]:
            self.post("",{"adapter":"import","traces":traces},400)
        self.post("",{"adapter":"orders","url":"unsupported"},400)
        self.assertFalse(FlowStudy.objects.exists())

    def test_project_isolation_and_viewer(self):
        study=self.study()
        other=Project.objects.create(key="O",name="其他",owner=self.user)
        self.assertEqual(self.client.get(f"/api/projects/{other.id}/flows/{study.id}").status_code,404)
        reader=get_user_model().objects.create(username="reader")
        ProjectMember.objects.create(project=self.project,user=reader,role="viewer")
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.base).status_code,200)
        self.post("",{"adapter":"orders"},403)
        self.post(f"/{study.pk}/draft",{"revision":1,"draft":decision_file()},403)
        self.client.force_login(get_user_model().objects.create(username="nonmember"))
        for url in [self.base, f"{self.base}/{study.pk}", self.base.replace("flows","behavior-reviews")]:
            self.assertEqual(self.client.get(url).status_code,403)

    def test_plan_execution_and_schedule_are_scoped(self):
        study = self.approved()
        urls = [f"/api/plans/{study.plan_id}/run",f"/api/plans/{study.plan_id}/schedule",
                f"/api/testcases/{study.points.first().testcase_id}/run"]
        for url in urls:
            response = self.client.post(url, {"base_url":"unsupported"},content_type="application/json")
            self.assertEqual(response.status_code,400)
        response = self.client.post(urls[1],{"enabled":False},content_type="application/json")
        self.assertEqual(response.json()["schedule_base_url"],"order://reference")
        reader = get_user_model().objects.create(username="reader")
        ProjectMember.objects.create(project=self.project,user=reader,role="viewer")
        self.client.force_login(reader)
        for url in urls:
            self.assertEqual(self.client.post(url,{},content_type="application/json").status_code,403)
        self.assertFalse(ExecutionResult.objects.exists())

    def test_unchanged_state_is_not_a_retry_and_roles_need_same_preconditions(self):
        other = deepcopy(TRACE)
        step = other["steps"][0]
        step.update(role="guest",before={"state":"待接单"}, api={"http":403})
        gaps = analysis.model([TRACE,other])["questions"][0]["gaps"]
        self.assertIn("未对照其他角色",gaps)
        self.assertIn("重复操作及幂等性待验证",gaps)
        step["before"] = {"state":"已下单"}
        other["steps"].append(deepcopy(step))
        gaps = analysis.model([TRACE,other])["questions"][0]["gaps"]
        self.assertNotIn("未对照其他角色",gaps)
        self.assertNotIn("重复操作及幂等性待验证",gaps)

    def test_timeout_and_partial_evidence_cannot_produce_product_defects(self):
        import subprocess
        with patch("apps.executions.services.subprocess.run", side_effect=subprocess.TimeoutExpired("pytest",1)):
            outcome = run_code_content(oracle.MARKER, "order://reference",timeout=1)
        self.assertTrue(outcome["skipped"])
        self.assertFalse(outcome["passed"])
        for data in ([],None,{},{"scenario":"x","differences":[],"summary":""}):
            self.assertFalse(_validated_flow(data))

    def test_adapter_upgrade_preserves_prior_review_and_blocks_execution(self):
        study = self.approved()
        with patch("apps.flow_lab.probe.version", return_value="changed"):
            response = self.client.post(f"{self.base}/{study.pk}/campaigns",{},content_type="application/json")
        self.assertEqual(response.status_code,409)
        self.assertIn("执行器版本",response.json()["error"])
        self.assertFalse(study.campaigns.exists())

    def test_incomplete_release_is_atomic_and_versioned(self):
        study=self.study()
        prefix=f"/{study.id}"
        self.assertTrue(all(not d["rules"] and not d["decision_ref"] and not d["claim"] for d in study.draft.values()))
        data=decision_file()
        data["shipped"]["decision_ref"]=""
        self.post(prefix+"/draft",{"revision":1,"draft":data})
        self.post(prefix+"/draft",{"revision":1,"draft":data},409)
        self.post(prefix+"/publish",{"revision":2},400)
        self.assertFalse(self.project.requirements.exists())
        self.assertFalse(self.project.test_plans.exists())
        study.refresh_from_db()
        self.assertEqual(study.revision,2)
        self.assertFalse(study.points.filter(published_at__isnull=False).exists())

    def test_invalid_assertions(self):
        study=self.study()
        bad={"step":3,"field":"api.http","expected":200}
        for rules in [[bad,bad],[{**bad,"step":True}],[{**bad,"step":4}],[{**bad,"expected":True}],
                      [{**bad,"expected":700}],[{**bad,"field":"db.missing"}],[{**bad,"sql":"not allowed"}]]:
            self.post(f"/{study.pk}/draft",{"revision":1,"draft":{"paid":{"rules":rules}}},400)
        study.refresh_from_db()
        self.assertEqual(study.revision,1)

    def test_independent_decision_reference_and_immutable_observations(self):
        study=self.study()
        p=services.indexed_points(study)["paid"]
        data=decision_file()
        data["paid"]["decision_ref"]=p.observations[0]["ref"]
        services.save(study,1,data)
        self.post(f"/{study.id}/publish",{"revision":2},400)
        route=f"/api/projects/{self.project.pk}/behavior-reviews"
        update={"key":p.scenario_key,"context":p.context,"title":p.title,
                "observations":[dict(p.observations[0],ref="another")]}
        self.assertEqual(self.client.post(route,{"scenarios":[update]},content_type="application/json").status_code,409)
        self.assertEqual(self.client.post(f"{route}/{p.id}/publish",{"revision":1},content_type="application/json").status_code,409)

    def test_eight_case_publication_and_replay_have_bounded_queries(self):
        study=self.study()
        services.save(study,1,decision_file())
        with CaptureQueriesContext(connection) as queries:
            services.publish(study,2,self.user)
        if connection.features.can_return_rows_from_bulk_insert:
            self.assertLessEqual(len(queries),30)
        self.assertEqual(self.project.testcases.count(),8)
        self.assertEqual(self.project.requirements.count(),8)
        self.assertEqual(self.project.test_plans.count(),1)
        self.assertEqual(study.points.filter(plan=study.plan).count(),8)
        for item in study.plan.snapshot["cases"]:
            case=self.project.testcases.get(id=item["testcase_id"])
            self.assertEqual(case.requirement_links.get().requirement_id,item["requirement_refs"][0]["id"])
            self.assertEqual(case.versions.get().test_data["flow_study"],study.pk)
        with CaptureQueriesContext(connection) as reads:
            suite=services.frozen_suite(study)
        self.assertLessEqual(len(reads),5)
        self.assertEqual(suite.count("def test_tc"),8)
        compile(suite,"flow-suite","exec")
        self.post(f"/{study.id}/publish",{"revision":3},409)
        self.post(f"/{study.id}/draft",{"revision":3,"draft":decision_file()},409)

    def test_frozen_suite_ignores_current_code_and_refuses_snapshot_drift(self):
        study=self.approved()
        original=services.frozen_suite(study)
        case=self.project.testcases.first()
        artifact=case.code_artifacts.get()
        CodeVersion.objects.create(artifact=artifact,version_no=2,content="unrelated",
                                   based_on_testcase_version=1,source="manual_edit")
        artifact.current_version=2
        artifact.save()
        self.assertEqual(services.frozen_suite(study),original)
        artifact.versions.filter(version_no=1).update(content="different")
        with self.assertRaises(ValueError):
            services.frozen_suite(study)
        from apps.executions.plans import run_plan
        result = run_plan(study.plan,"order://reference",self.user)
        self.assertEqual((result["passed"], result["failed"], result["skipped"]),(0,0,8))
        self.assertIn("快照不符",result["details"][0]["reason"])
        self.assertFalse(ExecutionResult.objects.exclude(status="skipped").exists())

    @skipUnless(shutil.which("chromium") or os.environ.get("CHROMIUM_PATH"),"需要本地 Chromium")
    def test_formal_batch_retains_per_case_results_and_has_bounded_reads(self):
        if not available():
            self.skipTest("需要安装 Playwright")
        from apps.executions.plans import run_plan
        study = self.approved()
        with CaptureQueriesContext(connection) as queries:
            result = run_plan(study.plan,"order://reference",self.user)
        self.assertEqual((result["passed"],result["failed"],result["skipped"]),(8,0,0))
        self.assertLessEqual(len(queries),25)
        self.assertEqual(len({item["result_id"] for item in result["details"]}),8)
        self.assertEqual({item["flow"]["scenario"] for item in result["details"]},set(decision_file()))
        for item in ExecutionResult.objects.all():
            self.assertEqual(len(item.evidence["flows"]),1)
            self.assertEqual(len(item.requirement_refs),1)

    def test_control_required_and_incomplete_is_not_a_detection(self):
        study=self.approved()
        url=f"/{study.pk}/campaigns"
        campaign=self.post(url,{},201)
        self.post(f"{url}/{campaign['id']}",{"revision":1,"build":"double"},400)
        self.post(f"{url}/{campaign['id']}",{"revision":1,"build":"other"},400)
        self.post(f"{url}/{campaign['id']}",{"revision":2,"build":"reference"},409)
        row=services.classify("double",{"exit_code":1,"skipped":False,"flows":{}},["retry"])
        self.assertEqual(row["status"],"incomplete")
        row=services.classify("double",{"exit_code":1,"skipped":True,"flows":{"tc":{"scenario":"retry","differences":[1]}}},["retry"])
        self.assertEqual(row["status"],"incomplete")
        self.assertIsNone(campaign["score"])

    def test_compare_preserves_all_differences_and_detects_absent_fields(self):
        steps=[{"db":{"refunds":True,"net":-3600}}]
        rules=[{"step":1,"field":"db."+f,"expected":v} for f,v in [("refunds",1),("net",0),("stock",1)]]
        diffs=oracle.compare(steps,rules)
        self.assertEqual(len(diffs),3)
        self.assertTrue(diffs[-1]["missing"])

    def test_missing_browser_does_not_produce_a_study(self):
        with patch("apps.flow_lab.probe.explore",side_effect=probe.Unavailable("缺少浏览器")):
            self.post("",{"adapter":"orders"},503)
        self.assertFalse(self.project.flow_studies.exists())


def available():
    try:
        from playwright.sync_api import sync_playwright
        return bool(shutil.which("chromium") or os.environ.get("CHROMIUM_PATH"))
    except ImportError:
        return False


@skipUnless(available(),"真实浏览器测试需要 Playwright 和 Chromium")
class LiveOrderTests(TestCase):
    def test_weak_check_misses_refund_and_strong_check_finds_it(self):
        t=next(row for row in synthetic_cases() if row["key"]=="retry")
        d=decision_file()["retry"]
        weak={**d,"rules":[{"step":4,"field":"api.http","expected":200}]}
        for decision,status in [(weak,"missed"),(d,"detected")]:
            script=oracle.render("TC-1",oracle.make_check(t,decision))
            control=services.classify("reference",run_code_content(script,"order://reference"),["retry"])
            self.assertEqual(control["status"],"passed",control.get("note"))
            mutant=services.classify("double",run_code_content(script,"order://double"),["retry"])
            self.assertEqual(mutant["status"],status,mutant.get("note"))
            if status == "missed":
                changes = services.uncovered_changes(control,mutant)
                self.assertIn({"scenario":"retry","step":4,"field":"db.refunds","control":1,
                               "observed":2,"concurrent":False},changes)
                cell = deepcopy(mutant["cells"]["retry"])
                self.assertTrue(_validated_flow(cell))
                cell["steps"][-1]["api"]["http"] = 500
                self.assertFalse(_validated_flow(cell))
        diff=mutant["cells"]["retry"]["differences"][0]
        self.assertEqual((diff["step"],diff["field"],diff["expected"],diff["actual"]),(4,"db.refunds",1,2))
        self.assertFalse(ExecutionResult.objects.exists())

    def test_real_concurrent_reservations_reset_between_runs(self):
        actions=[{"action":"checkout_pair","role":"buyer","outage":False}]
        with probe.chromium() as browser:
            for build in ("reference","oversell","reference"):
                step=probe.record(browser,build,actions)[0]
                self.assertEqual(step["before"]["stock"],1)
                self.assertEqual(step["db"]["stock"],-1 if build=="oversell" else 0)
                self.assertEqual(step["api"]["successes"],2 if build=="oversell" else 1)
