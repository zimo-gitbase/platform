"""探索式测试：场景规划、真实 HTTP 变异执行、崩溃建单、白名单。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, DiscoveredApi
from apps.testcases.models import TestCase, TestCaseVersion, ExploratoryRun
from apps.testcases.exploratory import plan_for_api, plan_for_case
from apps.defects.models import Defect


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        if u.path != "/items":
            return self._json(404, {"error": "not found"})
        q = (parse_qs(u.query).get("q") or [""])[0]
        if not q:
            return self._json(400, {"error": "q required"})
        if len(q) > 100:
            return self._json(500, {"error": "boom"})
        return self._json(200, {"ok": True, "q": q})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        name = str(body.get("name") or "")
        if not name:
            return self._json(400, {"error": "name required"})
        if len(name) > 100:
            return self._json(500, {"error": "boom"})
        return self._json(200, {"ok": True})


class ExploratoryTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user("ex", password="x")
        self.project = Project.objects.create(name="探索项目", key="EXP", owner=self.user)
        self.api = DiscoveredApi.objects.create(
            project=self.project, method="GET", path="/items", source="openapi",
            request_params={
                "parameters": [{"name": "q", "in": "query", "type": "string", "required": True}],
                "body": {"properties": {"name": "string"}, "required": ["name"],
                         "body_required": True},
            })
        self.base = f"http://127.0.0.1:{self.port}"

    def test_plan_generates_boundary_missing_and_pairwise(self):
        plan = plan_for_api(self.api, strategy="mixed", max_cases=40)
        names = [s["name"] for s in plan["scenarios"]]
        self.assertGreaterEqual(len(names), 8)
        self.assertTrue(any("基线" in n for n in names))
        self.assertTrue(any("空串" in n or "空值" in n for n in names))
        self.assertTrue(any("缺失" in n for n in names))
        self.assertTrue(any(n.startswith("pairwise") for n in names))

    def test_plan_only_boundary(self):
        plan = plan_for_api(self.api, strategy="boundary", max_cases=10)
        self.assertFalse(any("缺失" in s["name"] for s in plan["scenarios"]))

    def test_case_without_request_fails(self):
        case = TestCase.objects.create(project=self.project, code="TC-E1", title="无请求",
                                       kind="api", current_version=1)
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[], test_data={})
        with self.assertRaises(ValueError):
            plan_for_case(case)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_plan_api_endpoint(self):
        r = Client().post(f"/api/projects/{self.project.id}/exploratory/plan",
                          data=json.dumps({"api_id": self.api.id, "strategy": "mixed"}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertGreater(r.json()["count"], 5)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_executes_and_creates_crash_defect(self):
        r = Client().post(f"/api/projects/{self.project.id}/exploratory/run",
                          data=json.dumps({"api_id": self.api.id, "base_url": self.base,
                                           "strategy": "boundary", "max_cases": 30}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertGreater(body["total"], 3)
        self.assertGreaterEqual(body["counts"].get("crash", 0), 1)
        self.assertTrue(any(f["type"] == "crash" for f in body["findings"]))
        self.assertTrue(body["defects"])
        self.assertTrue(ExploratoryRun.objects.filter(project=self.project).exists())
        self.assertTrue(Defect.objects.filter(project=self.project).exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_host_not_allowed(self):
        r = Client().post(f"/api/projects/{self.project.id}/exploratory/run",
                          data=json.dumps({"api_id": self.api.id, "base_url": "http://example.com"}),
                          content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("白名单", r.json()["error"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_list_runs(self):
        ExploratoryRun.objects.create(project=self.project, base_url=self.base,
                                      strategy="mixed", target="GET /items",
                                      scenario_count=3, summary={"total": 3})
        r = Client().get(f"/api/projects/{self.project.id}/exploratory/run")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["runs"]), 1)
