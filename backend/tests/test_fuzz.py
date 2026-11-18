"""接口域 B（Schemathesis 属性化 Fuzz）验收：基于契约快照运行、JUnit 解析、
只有 5xx 崩溃自动建缺陷、白名单拦截、无快照报错。引擎用桩替身按真实 CLI
约定产出 JUnit 报告；真实引擎联调在实机冒烟中另行验证。
"""
import json, os, stat, tempfile
from django.test import TestCase as DjangoTestCase, Client

SPEC = json.dumps({
    "openapi": "3.0.0", "info": {"title": "t", "version": "1"},
    "paths": {
        "/api/health/": {"get": {"responses": {"200": {"description": "ok"}}}},
        "/api/orders/": {"get": {"responses": {"200": {"description": "ok"}}}},
    }})

SCH_STUB = '''#!/usr/bin/env python3
import sys
args = sys.argv[1:]
out = args[args.index("--report-junit-path") + 1]
xml = """<testsuites><testsuite name="schemathesis" tests="3" failures="2">
<testcase name="GET /api/health/"><failure message="ST101, ST103">1. Test Case ID: aaa

- ST101 Server error

- ST103 Undocumented status code

    Received: 500
</failure></testcase>
<testcase name="GET /api/orders/"><failure message="ST102">1. Test Case ID: bbb

- ST102 Response violates the schema

    Missing property: total
</failure></testcase>
<testcase name="GET /api/orders/">ok</testcase>
</testsuite></testsuites>"""
with open(out, "w") as f:
    f.write(xml)
'''


def _write_stub(content: str) -> str:
    fd, path = tempfile.mkstemp(suffix="_stub.py")
    with os.fdopen(fd, "w") as f:
        f.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class FuzzTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "Fuzz", "key": "FZ"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        os.environ["SCHEMATHESIS_BIN"] = _write_stub(SCH_STUB)

    def tearDown(self):
        os.environ.pop("SCHEMATHESIS_BIN", None)

    def post(self, payload):
        return self.client.post(f"/api/projects/{self.project_id}/api-fuzz",
                                data=json.dumps(payload), content_type="application/json")

    def _snapshot(self):
        from apps.projects.models import Project
        from apps.projects import contract
        project = Project.objects.get(id=self.project_id)
        contract.record_snapshot(project, SPEC)

    def test_fuzz_parses_and_only_5xx_creates_defect(self):
        self._snapshot()
        body = self.post({"base_url": "http://127.0.0.1:8000", "max_examples": 5}).json()
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["summary"], {"tests": 3, "failures": 2})
        self.assertEqual(body["spec_version"], 1)
        self.assertEqual(len(body["defect_codes"]), 1)
        titles = [f["endpoint"] for f in body["failures"]]
        self.assertIn("GET /api/health/", titles)
        checks = [f["check"] for f in body["failures"]]
        self.assertTrue(any("ST101" in c for c in checks))

    def test_fuzz_whitelist_and_missing_snapshot(self):
        blocked = self.post({"base_url": "https://example.com"}).json()
        self.assertEqual(blocked["status"], "error")  # 先无快照
        self.assertIn("契约快照", blocked["note"])
        self._snapshot()
        blocked = self.post({"base_url": "https://example.com"}).json()
        self.assertEqual(blocked["status"], "skipped")
        self.assertIn("白名单", blocked["note"])
