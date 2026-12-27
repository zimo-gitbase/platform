"""Review boundaries and actual pytest executions. All HTTP traffic stays on loopback."""
import json
import os
import sqlite3
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.codegen.models import CodeVersion, TestCodeArtifact
from apps.executions.flaky import compute_flaky
from apps.executions.models import ExecutionResult
from apps.executions.plans import create_plan, run_plan
from apps.projects.models import Project, ProjectMember
from apps.projects.regen import regenerate_case
from apps.requirements_mgmt import behavior_review as review
from apps.requirements_mgmt.models import BehaviorReview
from apps.requirements_mgmt.services import create_requirement, upgrade_requirement
from apps.testcases.services import create_testcase


def row(kind="api", value="open"):
    return dict(ref=kind + "-1", kind=kind, facet="boundary", note="零余位", signal="state", value=value)


SCENE = dict(key="zero-a", title="零余位", context="访客查询，余位为零",
             observations=[row(), row("ui", "full")])
DECISION = dict(claim="零余位显示已满", risk="超订", verification="选择场次后核对状态",
                counterexample="仍显示可订", resolution="按会审规则核对两端",
                decision_ref="DEC-1", path="/list", field="state", expected_json='"full"', status="200")


class LocalListing(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/list" else 404)
        self.end_headers()
        self.wfile.write(json.dumps({"state": self.server.state}).encode())


@override_settings(PLATFORM_AUTH_REQUIRED=False)
class ReviewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create(username="steven", is_staff=True)
        self.project = Project.objects.create(name="合成项目", key="LAB", owner=self.user)
        self.url = f"/api/projects/{self.project.id}/behavior-reviews"

    def post(self, path, body, status=200):
        response = self.client.post(self.url + path, data=body, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:400])
        return response.json() if status != 404 else None

    def point(self):
        return review.ingest(self.project, [SCENE])[0]

    def approved(self, **fields):
        p = self.point()
        p = review.save_draft(self.project, p.pk, p.revision, {**DECISION, **fields})
        return review.publish(self.project, p.pk, p.revision, self.user)

    def test_observation_is_not_a_business_decision(self):
        self.assertEqual(review.assessment([row("code")])["classification"], "hypothesis")
        self.assertEqual(review.assessment([row(), row()])["classification"], "observed")
        self.assertEqual(review.assessment([row(), row("ui")])["classification"], "inferred")
        self.assertEqual(review.assessment([row("data", 1), row("ui", True)])["classification"], "conflict")
        p = review.review_data(self.point())
        self.assertFalse(p["decision"])
        self.assertNotIn("expected_json", p["proposal"])
        self.assertEqual(p["assessment"]["conflicts"][0]["refs"], ["api-1", "ui-1"])
        self.assertIn("concurrency", [g["facet"] for g in p["assessment"]["gaps"]])

    def test_merge_is_atomic_idempotent_and_versioned(self):
        p = self.point()
        self.assertEqual(self.point().revision, 1)
        self.post("", {"scenarios": [{**SCENE, "key": "new"}, {**SCENE, "observations": [row("api", 2)]}]}, 409)
        self.assertEqual(BehaviorReview.objects.count(), 1)
        self.post("", {"scenarios": [{**SCENE, "context": "另一角色"}]}, 409)
        self.post("", {"scenarios": [{**SCENE, "observations": [row("api", {})]}]}, 400)
        self.post("", {"scenarios": [{**SCENE, "observations": [row("data", 0)]}]})
        self.post(f"/{p.id}", {"decision": DECISION, "revision": 1}, 409)
        p.refresh_from_db()
        self.assertEqual((len(p.observations), p.revision, p.decision), (3, 2, {}))

    def test_publication_rejects_weak_or_unsafe_oracles_and_rolls_back(self):
        p = self.point()
        for changes in ({"decision_ref": ""}, {"decision_ref": "api-1"}, {"resolution": ""},
                        {"path": "//elsewhere"}, {"path": "/../x"}, {"expected_json": "NaN"},
                        {"expected_json": "{}"}, {"status": "800"}, {"mode": "ui"},
                        {"claim": review.review_data(p)["proposal"]["claim"]}):
            p = review.save_draft(self.project, p.id, p.revision, {**DECISION, **changes, "mode": changes.get("mode", "api")})
            self.post(f"/{p.pk}/publish", {"revision": p.revision}, 400)
        self.assertFalse(self.project.requirements.exists())
        self.assertFalse(self.project.test_plans.exists())
        draft = review.save_draft(self.project, p.id, p.revision, DECISION)
        with patch("apps.codegen.services.generate_for_testcase", side_effect=ValueError("synthetic gate error")):
            self.post(f"/{p.pk}/publish", {"revision": draft.revision}, 400)
        self.assertFalse(self.project.requirements.exists())
        self.assertFalse(self.project.testcases.exists())
        first = self.post(f"/{p.pk}/publish", {"revision": draft.revision})
        retry = self.post(f"/{p.pk}/publish", {"revision": draft.revision})
        self.assertEqual(first["plan_id"], retry["plan_id"])
        self.assertEqual(self.project.test_plans.count(), 1)
        self.post(f"/{p.pk}", {"decision": DECISION, "revision": first["revision"]}, 409)
        self.post("", {"scenarios": [{**SCENE, "observations": [row("data", 0)]}]}, 409)

    def test_asset_collection_does_not_invent_runtime_or_copy_payload(self):
        kwargs = dict(method="GET", path="/list")
        a = self.project.discovered_apis.create(**kwargs, source="source", fingerprint="one")
        self.project.discovered_apis.create(**kwargs, source="openapi", fingerprint="two", response_fields={"state":"string"})
        pid = self.post("", {"asset_type":"api", "asset_id": a.id})["ids"][0]
        p = BehaviorReview.objects.get(id=pid)
        self.assertFalse(review.assessment(p.observations)["facts"])
        p = review.save_draft(self.project, p.id, p.revision, DECISION)
        self.post(f"/{p.pk}/publish", {"revision": p.revision}, 400)
        self.project.discovered_apis.create(**kwargs, source="runtime", fingerprint="three",
                                            request_params={"payload":"SYNTHETIC-UNRELATED"})
        other = self.post("", {"asset_type":"api", "asset_id": a.id})["ids"][0]
        self.assertNotEqual(other, pid)
        observations = BehaviorReview.objects.get(pk=other).observations
        self.assertNotIn("SYNTHETIC-UNRELATED", str(observations))
        self.assertNotIn("http_status", str(observations))
        page = self.project.page_objects.create(url_template="/", name="场次", source="crawler", page_fingerprint="a")
        page.elements.create(name="提交")
        ui = self.post("", {"asset_type":"ui", "asset_id":page.id})["ids"][0]
        self.assertIn("提交", BehaviorReview.objects.get(pk=ui).observations[0]["note"])

    def test_project_and_role_boundaries(self):
        other = Project.objects.create(name="其他", key="OTHER", owner=self.user)
        asset = other.discovered_apis.create(method="GET", path="/check", fingerprint="b")
        point = review.ingest(other, [SCENE])[0]
        self.post("", {"asset_type":"api", "asset_id":asset.pk}, 404)
        self.post(f"/{point.pk}/publish", {"revision":1}, 404)
        self.assertEqual(self.client.get(f"{self.url}/{point.pk}").status_code, 404)
        reader = get_user_model().objects.create(username="readonly")
        ProjectMember.objects.create(project=self.project, user=reader, role="viewer")
        self.client.force_login(reader)
        self.post("", {"scenarios":[SCENE]}, 403)
        self.assertFalse(self.project.behavior_reviews.exists())

    def test_requirement_version_race_is_blocked(self):
        req = create_requirement(self.project, "场次", "第一版", user=self.user)
        pid = self.post("", {"requirement_id":req.pk, "version":1})["ids"][0]
        p = BehaviorReview.objects.get(pk=pid)
        self.post("", {"scenarios":[dict(key=p.scenario_key, title=p.title, context=p.context, observations=[row()])]})
        p.refresh_from_db()
        p = review.save_draft(self.project, p.id, p.revision, DECISION)
        upgrade_requirement(req, "第二版", user=self.user)
        self.post(f"/{pid}/publish", {"revision":p.revision}, 409)
        self.assertFalse(self.project.testcases.exists())

    def test_offline_model_boundary_fixtures_never_decide(self):
        p = self.point()
        with patch("apps.core.llm.configured", return_value=False):
            self.assertEqual(review.suggest_questions(p)["source"], "rule")
        with patch("apps.core.llm.configured", return_value=True), patch("apps.core.llm.chat_json") as fake:
            for bad in (None, {}, [{"text":"虚构引用", "refs":["missing"]}], [{"text":"无依据", "refs":[]}]):
                fake.return_value = bad
                self.assertEqual(review.suggest_questions(p)["source"], "rule")
            fake.return_value = [{"text":"状态定义？", "refs":["api-1"]}, {"text":"错误", "refs":["missing"]}]
            self.assertEqual(review.suggest_questions(p)["questions"], fake.return_value[:1])
        p.refresh_from_db()
        self.assertEqual(p.decision, {})

    def target(self, value):
        server = ThreadingHTTPServer(("127.0.0.1", 0), LocalListing)
        server.state = value
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_frozen_replay_binds_code_language_requirement_and_defect(self):
        p = self.approved()
        case = p.testcase
        art = case.code_artifacts.get()
        CodeVersion.objects.create(artifact=art, version_no=2, content="throw Error('unrelated revision')",
                                   based_on_testcase_version=1, source="manual_edit")
        art.current_version, art.language = 2, "ts"
        art.save()
        req = p.requirement_version.requirement
        upgrade_requirement(req, "变更", user=self.user)
        change = regenerate_case(case, req, old_content="初版", new_content="变更",
                                 changes={"changed":True}, use_llm=False)
        self.assertIn("重新复核", change["skipped"])
        faulty, fixed = self.target("open"), self.target("full")
        one, two, three = [run_plan(p.plan, target)["details"][0] for target in (faulty, faulty, fixed)]
        self.assertEqual([d["status"] for d in (one, two, three)], ["failed","failed","passed"])
        self.assertFalse(compute_flaky(self.project))
        self.assertEqual(one["defect"]["id"], two["defect"]["id"])
        bug = self.client.get(f"/api/defects/{one['defect']['id']}/").json()
        self.assertEqual({f["result_id"] for f in bug["failures"]}, {one["result_id"], two["result_id"]})
        for result in ExecutionResult.objects.all():
            self.assertEqual(result.code_version, 1)
            self.assertEqual(result.requirement_refs[0]["version"], 1)
        self.assertIn("full", bug["failures"][0]["output"])
        causes = str(bug["fix_suggestion"]["possible_causes"])
        self.assertIn("断言不符", causes)
        self.assertNotIn("超时", causes)

    def test_bool_is_not_a_numeric_match_and_missing_is_not_null(self):
        p = self.approved(expected_json="1")
        self.assertEqual(run_plan(p.plan, self.target(True))["failed"], 1)
        self.assertEqual(run_plan(p.plan, self.target(1))["passed"], 1)
        from apps.codegen.reviewed import render_check
        from apps.executions.services import run_code_content
        script = render_check("TC-2", {"path":"/list", "field":"other", "expected":None, "status":200}, "py")
        output = run_code_content(script, self.target(None))
        self.assertFalse(output["passed"])
        self.assertIn("缺少字段", output["output"])

    def test_missing_and_all_skipped_are_not_passes(self):
        case = create_testcase(self.project, "待补全")
        missing = create_plan(self.project, "未生成", [case.id])
        art = TestCodeArtifact.objects.create(testcase=case, current_version=1, language="py", kind="api")
        CodeVersion.objects.create(artifact=art, version_no=1, based_on_testcase_version=1,
                                   content="import pytest\ndef test_skip(): pytest.skip('incomplete')")
        for plan in (missing, create_plan(self.project, "全部跳过", [case.id])):
            s = run_plan(plan)
            self.assertEqual((s["passed"], s["skipped"], s["failed"]), (0, 1, 0))
            self.assertTrue(s["details"][0]["reason"])
        report = self.client.get(f"/api/projects/{self.project.pk}/report/").json()
        self.assertEqual(report["executions"]["skipped"], 2)

    def test_frozen_postconditions_use_original_version_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, PLATFORM_LOG_DIRS=temp):
            store = Path(temp) / "fixture.db"
            log = Path(temp) / "fixture.log"
            log.write_text("ok\n")
            with sqlite3.connect(store) as db:
                db.execute("CREATE TABLE bookings (id INTEGER)")
            p = self.approved()
            url = self.target("full")
            case = p.testcase
            version = case.versions.get()
            version.test_data.update(data_checks=[{"table":"bookings", "sql":"SELECT id FROM bookings", "expect":"non_empty"}],
                                     log_checks=[{"path":str(log), "patterns":["ERROR"]}])
            version.save()
            self.assertEqual(run_plan(p.plan, url)["skipped"], 1)
            self.project.db_url = str(store)
            self.project.save()
            case.versions.create(version_no=2, test_data={})
            case.current_version = 2
            case.save()
            failure = run_plan(p.plan, url)["details"][0]
            self.assertEqual(failure["attribution"]["category"], "data")
            with sqlite3.connect(store) as db:
                db.execute("INSERT INTO bookings VALUES(1)")
            log.write_text("ERROR rollback\n")
            failure = run_plan(p.plan, url)["details"][0]
            self.assertEqual(failure["attribution"]["category"], "product")
            log.write_text("ok\n")
            self.assertEqual(run_plan(p.plan, url)["passed"], 1)

    def test_pending_reviews_remain_visible_and_gate_pipeline(self):
        from apps.pipeline.services import _stage_prepare_cases, compute_verdict
        from apps.executions.reports import build_project_report
        self.assertEqual(build_project_report(self.project)["reviews"]["total"], 0)
        p = self.point()
        self.assertEqual(build_project_report(self.project)["reviews"]["pending"], 1)
        prep = _stage_prepare_cases(self.project, {}, self.user)
        self.assertEqual(compute_verdict({"prepare_cases":prep})[0], "conditional")
        self.assertEqual(compute_verdict({"execute_plan":{"passed":1,"skipped":1,"total":2}})[0], "conditional")
        p = self.approved()
        stats = build_project_report(self.project)["reviews"]
        self.assertEqual(stats, {"total":1, "pending":0, "superseded":0})
        req = p.requirement_version.requirement
        upgrade_requirement(req, "第二版", user=self.user)
        self.assertEqual(build_project_report(self.project)["reviews"]["superseded"], 1)
        detail = self.client.get(f"/api/requirements/{req.pk}/").json()
        self.assertEqual(detail["versions"][1]["reviews"][0]["id"], p.id)
        plan = create_plan(self.project, "新计划", [p.testcase_id])
        self.assertEqual(run_plan(plan)["skipped"], 1)
        self.assertEqual(self.client.post(f"/api/testcases/{p.testcase_id}/run").status_code, 409)

    def test_auto_draft_cannot_bypass_review(self):
        case = create_testcase(self.project, "候选", status="draft", origin="rule")
        plan = create_plan(self.project, "未审核", [case.pk])
        summary = run_plan(plan)
        self.assertEqual(summary["skipped"], 1)
        self.assertIn("草稿", summary["details"][0]["reason"])

    def test_artifact_permissions_and_absent_ts_service(self):
        case = self.approved().testcase
        artifact = case.code_artifacts.get()
        artifact.language = "ts"
        artifact.save()
        path = f"/api/code/{artifact.pk}/"
        reader = get_user_model().objects.create(username="read-other")
        self.client.force_login(reader)
        self.assertEqual(self.client.get(path).status_code, 403)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(path).status_code, 200)
        with patch.dict(os.environ, EXECUTOR_TS_URL=""):
            result = self.client.post(path + "debug").json()
            self.assertEqual(result["status"], "skipped")
            self.assertIsNone(artifact.debug_runs.get().exit_code)
        self.assertFalse(ExecutionResult.objects.exists())

    def test_contract_conflict_checks_only_recorded_success_fields(self):
        kwargs = dict(method="GET", path="/list")
        contract = self.project.discovered_apis.create(**kwargs, source="openapi", fingerprint="a",
                    response_fields={"state":"string", "optional":"boolean", "qty":"number"})
        self.project.discovered_apis.create(**kwargs, source="runtime", fingerprint="b",
                    request_params={"status":200}, response_fields={"state":"boolean", "qty":"integer"})
        point_id = self.post("", {"asset_type":"api", "asset_id":contract.id})["ids"][0]
        data = self.client.get(f"{self.url}/{point_id}").json()
        conflicts = data["assessment"]["conflicts"]
        self.assertEqual([c["signal"] for c in conflicts], ["response.state.type"])
        self.assertFalse(data["decision"])

    def test_pipeline_never_substitutes_homepage_for_unspecified_check(self):
        from apps.pipeline.services import _stage_generate_code, compute_verdict
        case = create_testcase(self.project, "列表")
        result = _stage_generate_code(self.project, {}, self.user)
        self.assertEqual(result, {"candidates":1, "generated":0, "skipped":1})
        self.assertFalse(case.code_artifacts.exists())
        self.assertEqual(compute_verdict({"generate_code":result})[0], "conditional")

    def test_generic_draft_approval_is_version_checked_and_visible(self):
        case = create_testcase(self.project, "列表", origin="rule", status="draft")
        url = f"/api/testcases/{case.pk}/"
        decision = {"action":"approve", "note":"会审 DEC-1", "version":2}
        response = self.client.post(url + "review", data=decision, content_type="application/json")
        self.assertEqual(response.status_code, 409)
        decision["version"] = 1
        response = self.client.post(url + "review", data=decision, content_type="application/json")
        self.assertEqual(response.json()["status"], "active")
        case_data = self.client.get(url).json()
        self.assertEqual(case_data["last_review"]["note"], "会审 DEC-1")

    def test_archived_requirement_cannot_be_published(self):
        req = create_requirement(self.project, "旧版", "旧规则", user=self.user)
        req.status = "archived"
        req.save()
        point = review.ingest(self.project, [{**SCENE, "requirement_version_id":req.versions.get().id}])[0]
        point = review.save_draft(self.project, point.id, point.revision, DECISION)
        self.post(f"/{point.id}/publish", {"revision":point.revision}, 409)
        self.assertFalse(self.project.testcases.exists())

    def test_missing_log_file_is_not_a_success_or_defect(self):
        p = self.approved()
        version = p.testcase.versions.get()
        version.test_data["log_checks"] = [{"path":"", "patterns":["X"]}]
        version.save()
        result = run_plan(p.plan, self.target("full"))["details"][0]
        self.assertEqual(result["status"], "skipped")
        self.assertIn("日志不可用", result["reason"])
        self.assertFalse(self.project.defects.exists())

    def test_runner_exception_marks_plan_error(self):
        p = self.approved()
        with patch("apps.executions.plans.run_artifact_code", side_effect=OSError("synthetic runner fault")):
            with self.assertRaises(OSError):
                run_plan(p.plan)
        self.assertEqual(p.plan.runs.get().status, "error")
        self.assertFalse(ExecutionResult.objects.exists())
