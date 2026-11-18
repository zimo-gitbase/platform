"""性能域阶段 3 验收：白名单边界、阈值判定、超标自动建缺陷（去重）、引擎缺失跳过、硬上限钳制。
k6 用桩脚本模拟其 --summary-export 产物与退出码；真实 k6 联调在实机冒烟中另行验证。
"""
import json, os, stat, tempfile
from django.test import TestCase as DjangoTestCase, Client

STUB = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
out = args[args.index("--summary-export") + 1]
mode = os.environ.get("FAKE_K6_MODE", "pass")
if mode == "pass":
    metrics = {"http_req_duration": {"p(95)": 120.0, "avg": 80.0, "max": 300.0},
               "http_req_failed": {"value": 0.0, "passes": 0, "fails": 300},
               "http_reqs": {"count": 300, "rate": 30.0}}
    code = 0
else:
    metrics = {"http_req_duration": {"p(95)": 900.0, "avg": 400.0, "max": 2000.0},
               "http_req_failed": {"value": 0.0, "passes": 0, "fails": 280},
               "http_reqs": {"count": 280, "rate": 28.0}}
    code = 99
with open(out, "w") as f:
    json.dump({"metrics": metrics}, f)
sys.exit(code)
'''


class PerfTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fd, cls.stub_path = tempfile.mkstemp(suffix="_k6stub.py")
        with os.fdopen(fd, "w") as f:
            f.write(STUB)
        os.chmod(cls.stub_path, os.stat(cls.stub_path).st_mode | stat.S_IEXEC)

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "性能", "key": "PERF"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        os.environ["K6_BIN"] = self.stub_path
        os.environ["FAKE_K6_MODE"] = "pass"

    def tearDown(self):
        os.environ.pop("K6_BIN", None)
        os.environ.pop("FAKE_K6_MODE", None)
        os.environ.pop("LIGHTHOUSE_BIN", None)

    def post(self, payload):
        return self.client.post(f"/api/projects/{self.project_id}/perf-runs",
                                data=json.dumps(payload), content_type="application/json")

    def test_whitelist_blocks_public_target(self):
        resp = self.post({"kind": "k6", "target_url": "https://example.com/api"})
        body = resp.json()
        self.assertEqual(body["status"], "skipped")
        self.assertIn("白名单", body["note"])
        self.assertIsNone(body["defect"])

    def test_passing_run(self):
        resp = self.post({"kind": "k6", "target_url": "http://127.0.0.1:8000/api/health/",
                          "vus": 5, "duration_s": 10, "p95_ms": 500})
        body = resp.json()
        self.assertEqual(body["status"], "passed")
        self.assertEqual(body["metrics"]["p95_ms"], 120.0)
        self.assertEqual(body["metrics"]["requests"], 300)
        self.assertIsNone(body["defect"])

    def test_breach_creates_defect_once(self):
        os.environ["FAKE_K6_MODE"] = "breach"
        payload = {"kind": "k6", "target_url": "http://127.0.0.1:8000/api/health/",
                   "vus": 5, "duration_s": 10, "p95_ms": 500}
        first = self.post(payload).json()
        self.assertEqual(first["status"], "failed")
        self.assertTrue(first["breaches"])
        self.assertIsNotNone(first["defect"])
        second = self.post(payload).json()
        self.assertEqual(second["defect"]["id"], first["defect"]["id"])
        from apps.defects.models import Defect
        self.assertEqual(Defect.objects.filter(project_id=self.project_id).count(), 1)

    def test_missing_engine_skips(self):
        os.environ["K6_BIN"] = "/nonexistent/k6"
        resp = self.post({"kind": "k6", "target_url": "http://127.0.0.1:8000/api/health/"})
        self.assertEqual(resp.json()["status"], "skipped")
        self.assertIn("k6", resp.json()["note"])

    def test_caps_clamped(self):
        resp = self.post({"kind": "k6", "target_url": "http://127.0.0.1:8000/api/health/",
                          "vus": 9999, "duration_s": 9999})
        self.assertEqual(resp.json()["config"]["vus"], 200)
        self.assertEqual(resp.json()["config"]["duration_s"], 300)

    def test_lighthouse_missing_skips(self):
        os.environ["LIGHTHOUSE_BIN"] = "/nonexistent/lighthouse"
        resp = self.post({"kind": "lighthouse", "target_url": "http://127.0.0.1:8000/"})
        self.assertEqual(resp.json()["status"], "skipped")
