"""静态域阶段 2 验收：
A 生成物静态门禁：断言存在性/坏味道本地拦截；tsc 诊断（桩 /check）未过时不产生新版本；
C Flaky：同用例同版本结果翻转被检出并进报告；flaky 用例再失败时隔离——不建 BUG、结果照实。
"""
import json, os, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, Client
from apps.codegen.gate import check_generated
from apps.codegen.services import generate_api_ts_code


class _CheckStub(BaseHTTPRequestHandler):
    mode = "ok"  # ok / diag

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        if self.path == "/check":
            if self.mode == "ok":
                self._json(200, {"ok": True, "diagnostics": []})
            else:
                self._json(200, {"ok": False, "diagnostics": [
                    {"file": "case.spec.ts", "line": 3, "col": 7, "code": "TS2322",
                     "message": "Type 'string' is not assignable to type 'number'."}]})
        else:
            self._json(404, {})

    def log_message(self, *args):
        pass


class GateUnitTest(DjangoTestCase):
    def test_assertion_presence_and_smells(self):
        self.assertTrue(check_generated("test('x', async () => {});", "ts"))
        self.assertTrue(check_generated(
            "import { test, expect } from '@playwright/test';\n"
            "test('x', async ({ page }) => { await page.waitForTimeout(1000); expect(1).toBe(1); });", "ts"))
        self.assertTrue(check_generated("def test_x():\n    pass\n", "py"))
        good = generate_api_ts_code(case_code="TC-1", title="t", method="GET", path="/a")
        self.assertEqual(check_generated(good, "ts"), [])


class GateTscIntegrationTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _CheckStub)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "门禁", "key": "GATE"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        resp = self.client.post(f"/api/projects/{self.project_id}/testcases/",
                                data=json.dumps({"title": "接口", "kind": "api"}),
                                content_type="application/json")
        self.case_id = resp.json()["id"]
        os.environ["EXECUTOR_TS_URL"] = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        os.environ.pop("EXECUTOR_TS_URL", None)
        _CheckStub.mode = "ok"

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_tsc_diag_blocks_generation(self):
        _CheckStub.mode = "diag"
        resp = self.post(f"/api/testcases/{self.case_id}/generate-code",
                         {"language": "ts", "method": "GET", "path": "/a"})
        self.assertEqual(resp.status_code, 500)
        self.assertIn("静态门禁", resp.json()["error"])
        from apps.codegen.models import TestCodeArtifact
        self.assertFalse(TestCodeArtifact.objects.filter(testcase_id=self.case_id).exists())

    def test_tsc_ok_passes_generation(self):
        resp = self.post(f"/api/testcases/{self.case_id}/generate-code",
                         {"language": "ts", "method": "GET", "path": "/a"})
        self.assertEqual(resp.status_code, 201)


class FlakyTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "翻转", "key": "FLK"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_flaky_detected_and_isolated(self):
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "不稳定接口", "kind": "api"})
        case_id = resp.json()["id"]
        resp = self.post(f"/api/testcases/{case_id}/generate-code",
                         {"method": "GET", "path": "/definitely-missing"})
        artifact_id = resp.json()["artifact_id"]
        # 预置历史：同用例同版本一过一败 -> flaky
        from apps.executions.models import TestPlan, ExecutionRun, ExecutionResult
        from apps.testcases.models import TestCase
        case = TestCase.objects.get(id=case_id)
        plan = TestPlan.objects.create(project_id=self.project_id, name="历史", snapshot={})
        run = ExecutionRun.objects.create(plan=plan, status="finished")
        for status in ("passed", "failed"):
            ExecutionResult.objects.create(
                run=run, testcase=case, testcase_version=case.current_version,
                code_version=1, status=status, evidence={})
        from apps.executions.flaky import compute_flaky
        from apps.projects.models import Project
        flaky = compute_flaky(Project.objects.get(id=self.project_id))
        self.assertEqual([f["testcase_id"] for f in flaky], [case_id])
        resp = self.client.get(f"/api/projects/{self.project_id}/report/")
        self.assertEqual(len(resp.json()["flaky_cases"]), 1)
        # 再真实执行（必然失败）：隔离，不建 BUG
        resp = self.post(f"/api/testcases/{case_id}/run", {"base_url": "http://127.0.0.1:9"})
        body = resp.json()
        self.assertEqual(body["status"], "failed")
        self.assertTrue(body["flaky"])
        self.assertNotIn("defect", body)
