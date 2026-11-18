"""TS 执行服务（栈迁移第一步）验收：
1) UI 用例可生成 TypeScript 代码：语义定位优先（getByTestId/getByLabel），CSS 兜底；
2) 执行分流：设置 EXECUTOR_TS_URL 后 TS 用例走 runner 服务（桩服务模拟契约），
   通过记 passed + evidence 带 runner_job_id；失败自动建 BUG；trace 可经平台接口下载；
3) 未配置执行服务时 TS 用例按环境跳过，不误建 BUG。
真实 Playwright 执行由 runner 自带 selftest 与实机联调覆盖，这里只验平台侧契约。
"""
import io, json, os, threading, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, Client


class _RunnerStub(BaseHTTPRequestHandler):
    mode = "passed"  # passed / failed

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
            self.rfile.read(length)
            self._json(202, {"job_id": "stub-job-1"})
        else:
            self._json(404, {})

    def do_GET(self):
        if self.path == "/jobs/stub-job-1":
            if self.mode == "passed":
                self._json(200, {"job_id": "stub-job-1", "status": "passed", "exit_code": 0,
                                 "output": "1 passed", "tests": [{"title": "t", "status": "passed",
                                 "duration_ms": 10, "error": ""}],
                                 "artifacts": {"trace": True, "results": True}})
            else:
                self._json(200, {"job_id": "stub-job-1", "status": "failed", "exit_code": 1,
                                 "output": "expect(locator).toBeVisible failed",
                                 "tests": [{"title": "t", "status": "failed",
                                            "duration_ms": 10, "error": "expect failed"}],
                                 "artifacts": {"trace": True, "results": True}})
        elif self.path == "/jobs/stub-job-1/artifacts/trace":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("trace.txt", "stub trace")
            body = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._json(404, {})

    def log_message(self, *args):
        pass


ELEMENTS = [
    {"name": "kw", "locator": '[data-testid="kw"]', "semantic": "客户名",
     "locators": [{"strategy": "data-testid", "value": '[data-testid="kw"]', "score": 100},
                  {"strategy": "css", "value": "#kw", "score": 50}]},
    {"name": "search", "locator": '[aria-label="查询客户"]', "semantic": "查询客户",
     "locators": [{"strategy": "aria-label", "value": '[aria-label="查询客户"]', "score": 80},
                  {"strategy": "css", "value": "button.go", "score": 50}]},
    {"name": "plain", "locator": "div.footer > span", "semantic": "",
     "locators": [{"strategy": "css", "value": "div.footer > span", "score": 50}]},
]


class TsRunnerTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _RunnerStub)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "TS项目", "key": "TSX"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "客户查询页", "kind": "ui"})
        self.case_id = resp.json()["id"]
        os.environ["EXECUTOR_TS_URL"] = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        os.environ.pop("EXECUTOR_TS_URL", None)
        _RunnerStub.mode = "passed"

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def _gen_ts(self):
        resp = self.post(f"/api/testcases/{self.case_id}/generate-code",
                         {"elements": ELEMENTS, "language": "ts"})
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["language"], "ts")
        self.assertTrue(body["file_path"].endswith(".spec.ts"))
        return body["artifact_id"]

    def test_ts_codegen_semantic_first(self):
        artifact_id = self._gen_ts()
        resp = self.client.get(f"/api/code/{artifact_id}/")
        content = resp.json()["content"]
        self.assertIn("from '@playwright/test'", content)
        self.assertIn('getByTestId("kw")', content)
        self.assertIn('getByLabel("查询客户")', content)
        self.assertIn('page.locator("div.footer > span")', content)
        self.assertIn("process.env.BASE_URL", content)

    def test_ts_run_passed_and_trace(self):
        self._gen_ts()
        resp = self.post(f"/api/testcases/{self.case_id}/run", {"base_url": "http://127.0.0.1/"})
        body = resp.json()
        self.assertEqual(body["status"], "passed")
        self.assertEqual(body["engine"], "playwright-ts")
        from apps.executions.models import ExecutionResult
        result = ExecutionResult.objects.get(id=body["result_id"])
        self.assertEqual(result.evidence.get("runner_job_id"), "stub-job-1")
        self.assertTrue(result.evidence.get("artifacts", {}).get("trace"))
        resp = self.client.get(f"/api/executions/results/{body['result_id']}/trace")
        self.assertEqual(resp.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            self.assertEqual(z.read("trace.txt"), b"stub trace")

    def test_ts_run_failed_creates_bug(self):
        _RunnerStub.mode = "failed"
        self._gen_ts()
        resp = self.post(f"/api/testcases/{self.case_id}/run", {"base_url": "http://127.0.0.1/"})
        body = resp.json()
        self.assertEqual(body["status"], "failed")
        self.assertIn("defect", body)

    def test_ts_run_without_service_is_skipped(self):
        os.environ.pop("EXECUTOR_TS_URL", None)
        self._gen_ts()
        resp = self.post(f"/api/testcases/{self.case_id}/run", {"base_url": "http://127.0.0.1/"})
        body = resp.json()
        self.assertEqual(body["status"], "skipped")
        self.assertNotIn("defect", body)
