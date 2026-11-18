"""兼容矩阵（阶段 5 C1）验收：计划执行带 browsers/devices 时，
矩阵透传到 runner 的 /jobs 载荷；runner 返回的 per-project 结果被汇总进计划明细，
任一 project 失败则用例整体失败。真实多引擎执行由 runner 实机联调覆盖。
"""
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, Client


class _MatrixStub(BaseHTTPRequestHandler):
    last_payload = None

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/jobs":
            length = int(self.headers.get("Content-Length") or 0)
            _MatrixStub.last_payload = json.loads(self.rfile.read(length) or b"{}")
            self._json(202, {"job_id": "mx-1"})
        elif self.path == "/check":
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            self._json(200, {"ok": True, "diagnostics": []})
        else:
            self._json(404, {})

    def do_GET(self):
        if self.path == "/jobs/mx-1":
            self._json(200, {"job_id": "mx-1", "status": "failed", "exit_code": 1, "output": "1 failed, 1 passed",
                             "tests": [
                                 {"title": "t", "status": "passed", "duration_ms": 5, "error": "", "project": "chromium"},
                                 {"title": "t", "status": "failed", "duration_ms": 5, "error": "boom", "project": "firefox"}],
                             "artifacts": {"trace": True, "results": True}})
        else:
            self._json(404, {})

    def log_message(self, *args):
        pass


class MatrixPlanTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MatrixStub)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "矩阵", "key": "MX"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        os.environ["EXECUTOR_TS_URL"] = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        os.environ.pop("EXECUTOR_TS_URL", None)

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_matrix_flows_to_runner_and_detail(self):
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "UI 用例", "kind": "ui"})
        case_id = resp.json()["id"]
        resp = self.post(f"/api/testcases/{case_id}/generate-code",
                         {"language": "ts", "elements": [
                             {"name": "kw", "locator": '[data-testid="kw"]', "semantic": "搜索框",
                              "locators": [{"strategy": "data-testid", "value": '[data-testid="kw"]', "score": 100}]}]})
        self.assertEqual(resp.status_code, 201)
        resp = self.post(f"/api/projects/{self.project_id}/plans/",
                         {"name": "矩阵计划", "testcase_ids": [case_id]})
        plan_id = resp.json()["plan_id"]
        resp = self.post(f"/api/plans/{plan_id}/run",
                         {"base_url": "http://127.0.0.1/", "browsers": ["chromium", "firefox", "safari-非法值"],
                          "devices": ["iPhone 14"]})
        summary = resp.json()
        self.assertEqual(_MatrixStub.last_payload["matrix"],
                         {"browsers": ["chromium", "firefox"], "devices": ["iPhone 14"]})
        detail = summary["details"][0]
        self.assertEqual(detail["status"], "failed")
        self.assertEqual(detail["projects"], {"chromium": "passed", "firefox": "failed"})
        self.assertIn("defect", detail)
