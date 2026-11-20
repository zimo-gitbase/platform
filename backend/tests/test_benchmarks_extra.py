"""效果度量基准验收：归因准确率/误报/漏报、样本不足不伪造、复现基准真实 HTTP、
白名单 403、端点 200/400、迁移已生成。

复现用例用本机真实 HTTP 服务（127.0.0.1 随机端口）当被测目标，不打桩 requests：
这样验的是“真的发请求并按响应判定”，而不是 mock 出来的通过。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.db import connection
from django.test import TestCase as DjangoTestCase, Client

from apps.defects.models import Defect, DefectVersion
from apps.executions.models import ExecutionResult, ExecutionRun, TestPlan
from apps.projects.models import (BenchmarkRun, DiscoveredApi, Project,
                                  ReproductionCase)
from apps.testcases.models import TestCase


class _Sut(BaseHTTPRequestHandler):
    """极简被测服务：/api/lyric 返回 200 JSON；/api/search 返回 400（模拟未修 BUG）。"""

    def do_GET(self):
        if self.path.startswith("/api/lyric"):
            self._send(200, {"ok": True, "lyric": "hello"})
        elif self.path.startswith("/api/search"):
            self._send(400, {"ok": False, "error": "missing keyword"})
        else:
            self._send(404, {"ok": False})

    def do_POST(self):
        self._send(200, {"ok": True, "path": self.path})

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class BenchBase(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/",
                                data=json.dumps({"name": "基准", "key": "BM"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        self.project = Project.objects.get(id=self.project_id)

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload),
                                content_type="application/json")


class AttributionBenchTest(BenchBase):
    def _result(self, expected, predicted, code):
        case = TestCase.objects.create(project=self.project, code=code, title=code, kind="api")
        plan = TestPlan.objects.create(project=self.project, name="基准计划")
        run = ExecutionRun.objects.create(plan=plan, status="done")
        attribution = {"category": predicted, "confidence": 0.6} if predicted else {}
        return ExecutionResult.objects.create(run=run, testcase=case, testcase_version=1,
                                              status="failed", attribution=attribution)

    def test_accuracy_false_positive_and_false_negative(self):
        pairs = [("product", "product"), ("product", "product"), ("data", "data"),
                 ("environment", "environment"), ("data", "product"),   # 误报：非 product 判 product
                 ("product", "environment")]                             # 漏报：product 未判 product
        labels = []
        for i, (expected, predicted) in enumerate(pairs):
            result = self._result(expected, predicted, f"TC-{i}")
            labels.append({"execution_id": result.id, "expected_category": expected})

        resp = self.post(f"/api/projects/{self.project_id}/benchmarks/attribution",
                         {"labels": labels})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["total"], 6)
        self.assertEqual(body["correct"], 4)
        self.assertAlmostEqual(body["accuracy"], round(4 / 6, 4))
        self.assertEqual(body["false_positive"], 1)
        self.assertEqual(body["false_negative"], 1)
        self.assertAlmostEqual(body["false_positive_rate"], round(1 / 3, 4))
        self.assertAlmostEqual(body["false_negative_rate"], round(1 / 3, 4))
        self.assertEqual(body["confusion"]["data"]["product"], 1)

        run = BenchmarkRun.objects.get(id=body["benchmark_id"])
        self.assertEqual(run.kind, "attribution")
        self.assertEqual((run.total, run.correct, run.false_positive, run.false_negative),
                         (6, 4, 1, 1))
        self.assertIn("误报率", run.metric["definition"])

        listed = self.client.get(f"/api/projects/{self.project_id}/benchmarks").json()
        self.assertEqual(len(listed["runs"]), 1)
        self.assertEqual(listed["attribution"]["benchmark_id"], body["benchmark_id"])

    def test_insufficient_samples_does_not_fabricate(self):
        labels = []
        for i in range(2):
            result = self._result("product", "product", f"TC-{i}")
            labels.append({"execution_id": result.id, "expected_category": "product"})
        body = self.post(f"/api/projects/{self.project_id}/benchmarks/attribution",
                         {"labels": labels}).json()
        self.assertEqual(body["status"], "insufficient")
        self.assertEqual(body["samples"], 2)
        self.assertIsNone(body["accuracy"])
        self.assertIsNone(body["false_positive_rate"])
        self.assertIsNone(body["false_negative_rate"])
        self.assertEqual(BenchmarkRun.objects.count(), 0)

    def test_unknown_prediction_is_not_product(self):
        first = self._result("product", "unknown", "TC-U1")
        second = self._result("data", "", "TC-U2")   # 无归因 -> 跳过，不参与分母
        body = self.post(f"/api/projects/{self.project_id}/benchmarks/attribution",
                         {"labels": [{"execution_id": first.id, "expected_category": "product"},
                                     {"execution_id": second.id, "expected_category": "data"}],
                          "min_samples": 1}).json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["correct"], 0)
        self.assertEqual(body["skipped"]["no_attribution"], 1)
        self.assertEqual(body["false_negative"], 1)
        self.assertAlmostEqual(body["false_negative_rate"], 1.0)
        self.assertIsNone(body["false_positive_rate"])   # 没判过 product -> 不冒充 0%

    def test_bad_labels_400(self):
        self.assertEqual(self.post(f"/api/projects/{self.project_id}/benchmarks/attribution",
                                   {"labels": []}).status_code, 400)
        self.assertEqual(self.post(f"/api/projects/{self.project_id}/benchmarks/attribution",
                                   {}).status_code, 400)

    def test_migration_tables_exist(self):
        names = set(connection.introspection.table_names())
        self.assertIn("projects_benchmarkrun", names)
        self.assertIn("projects_reproductioncase", names)


class ReproductionBenchTest(BenchBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Sut)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        super().tearDownClass()

    def _case(self, steps, base_url=""):
        resp = self.post(f"/api/projects/{self.project_id}/reproductions",
                         {"name": "历史 BUG 复现", "steps": steps, "base_url": base_url})
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()

    def test_run_passes_and_records_benchmark(self):
        case = self._case([{"method": "GET", "path": "/api/lyric", "expect_status": 200,
                            "expect_json_path": "ok==True"}])
        out = self.post(f"/api/reproductions/{case['id']}/run",
                        {"base_url": self.base_url}).json()
        self.assertEqual(out["status"], "passed")
        self.assertEqual(out["steps_ok"], 1)
        self.assertEqual(out["steps"][0]["actual_status"], 200)
        self.assertTrue(out["steps"][0]["json_ok"])
        self.assertTrue(BenchmarkRun.objects.filter(kind="reproduction").exists())
        stored = ReproductionCase.objects.get(id=case["id"])
        self.assertEqual(stored.status, "passed")
        self.assertEqual(stored.last_result["steps_total"], 1)

    def test_run_failed_does_not_create_defect(self):
        before = Defect.objects.count()
        case = self._case([{"method": "GET", "path": "/api/search", "expect_status": 200}])
        out = self.post(f"/api/reproductions/{case['id']}/run",
                        {"base_url": self.base_url}).json()
        self.assertEqual(out["status"], "failed")
        self.assertEqual(out["steps_failed"], 1)
        self.assertEqual(out["steps"][0]["actual_status"], 400)
        self.assertEqual(Defect.objects.count(), before)     # 复现基准只做度量，不建 BUG
        run = BenchmarkRun.objects.filter(kind="reproduction").first()
        self.assertEqual((run.correct, run.false_negative), (0, 1))

    def test_whitelist_denied_403(self):
        case = self._case([{"method": "GET", "path": "/api/lyric", "expect_status": 200}])
        before = BenchmarkRun.objects.filter(kind="reproduction").count()
        resp = self.post(f"/api/reproductions/{case['id']}/run",
                         {"base_url": "http://example.com"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("白名单", resp.json()["error"])
        self.assertEqual(BenchmarkRun.objects.filter(kind="reproduction").count(), before)

    def test_create_validation_400(self):
        bad_path = self.post(f"/api/projects/{self.project_id}/reproductions",
                             {"name": "坏步骤",
                              "steps": [{"method": "GET", "path": "http://evil/x",
                                         "expect_status": 200}]})
        self.assertEqual(bad_path.status_code, 400)
        self.assertIn("path", bad_path.json()["error"])
        missing_name = self.post(f"/api/projects/{self.project_id}/reproductions",
                                 {"steps": [{"method": "GET", "path": "/api/lyric",
                                             "expect_status": 200}]})
        self.assertEqual(missing_name.status_code, 400)

    def test_list_reports_manual_hint_when_empty(self):
        body = self.client.get(f"/api/projects/{self.project_id}/reproductions").json()
        self.assertEqual(body["cases"], [])
        self.assertTrue(body["needs_manual_steps"])
        self.assertIn("人工补充", body["hint"])

    def test_seed_derives_only_real_paths(self):
        DiscoveredApi.objects.create(project=self.project, method="GET", path="/api/lyric",
                                     fingerprint="fp-lyric")
        defect = Defect.objects.create(project=self.project, code="BUG-1", title="TRACE 500")
        DefectVersion.objects.create(defect=defect, version_no=1, status_snapshot="new",
                                     description='curl -X TRACE http://127.0.0.1:8840/api/lyric'
                                                 '\n\nUnsupported method returned 500, expected 405')
        fake = Defect.objects.create(project=self.project, code="BUG-2", title="不存在的接口")
        DefectVersion.objects.create(defect=fake, version_no=1, status_snapshot="new",
                                     description='curl -X GET http://127.0.0.1:8840/api/nope'
                                                 '\nexpected 200')
        body = self.post(f"/api/projects/{self.project_id}/reproductions",
                         {"seed_from_defects": True}).json()
        self.assertEqual(body["created"], 1)
        steps = body["cases"][0]["steps"]
        self.assertEqual(steps[0]["method"], "TRACE")
        self.assertEqual(steps[0]["path"], "/api/lyric")
        self.assertEqual(steps[0]["expect_status"], 405)
        self.assertEqual(ReproductionCase.objects.count(), 1)
        # 幂等：再跑一次不会重复建
        again = self.post(f"/api/projects/{self.project_id}/reproductions",
                          {"seed_from_defects": True}).json()
        self.assertEqual(again["created"], 0)
