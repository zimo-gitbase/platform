"""安全域阶段 4 验收：四引擎归一化解析、指纹比对只对新增高危建单、密钥原文不落库、白名单与缺失引擎。
引擎用桩替身模拟其真实输出格式；ZAP 用桩 HTTP 服务模拟守护进程 API。
"""
import json, os, stat, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, Client

SEMGREP_STUB = '''#!/usr/bin/env python3
import json, sys
print(json.dumps({"results": [
  {"check_id": "python.django.security.audit.query-set-extra", "path": "app/views.py",
   "start": {"line": 42}, "extra": {"message": "extra() with raw SQL", "severity": "ERROR"}},
  {"check_id": "generic.secrets", "path": "app/settings.py",
   "start": {"line": 3}, "extra": {"message": "possible secret", "severity": "WARNING"}}
], "errors": []}))
'''

OSV_STUB = '''#!/usr/bin/env python3
import json, sys
print(json.dumps({"results": [{"source": {"path": "package-lock.json"}, "packages": [
  {"package": {"name": "lodash", "version": "4.17.20", "ecosystem": "npm"},
   "vulnerabilities": [{"id": "GHSA-35jh-r3h4-6jhm", "summary": "Prototype Pollution in lodash",
                        "database_specific": {"severity": "HIGH"}}]}]}]}))
'''

GITLEAKS_STUB = '''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
out = args[args.index("--report-path") + 1]
with open(out, "w") as f:
    json.dump([{"RuleID": "generic-api-key", "Description": "Generic API Key",
                "File": "config.py", "StartLine": 7, "Secret": "TOPSECRET-DO-NOT-STORE"}], f)
'''

NUCLEI_STUB = '''#!/usr/bin/env python3
import json
print(json.dumps({"template-id": "git-config-exposure", "info": {"name": ".git/config exposed", "severity": "critical", "description": "Git config file publicly accessible", "remediation": "Deny access to .git directory", "reference": ["https://example.com/git-exposure"], "classification": {"cwe-id": "cwe-538"}}, "matched-at": "http://127.0.0.1:9/.git/config", "host": "127.0.0.1:9", "curl-command": "curl -X GET http://127.0.0.1:9/.git/config"}))
print(json.dumps({"template-id": "tech-detect", "info": {"name": "Tech detect", "severity": "info"}, "matched-at": "http://127.0.0.1:9/", "host": "127.0.0.1:9"}))
'''


class _ZapStub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = {}
        if self.path.startswith("/JSON/core/view/version"):
            body = {"version": "2.15.0"}
        elif self.path.startswith("/JSON/core/action/accessUrl"):
            body = {"Result": "OK"}
        elif self.path.startswith("/JSON/spider/action/scan"):
            body = {"scan": "1"}
        elif self.path.startswith("/JSON/spider/view/status"):
            body = {"status": "100"}
        elif self.path.startswith("/JSON/pscan/view/recordsToScan"):
            body = {"recordsToScan": "0"}
        elif self.path.startswith("/JSON/core/view/alerts"):
            body = {"alerts": [
                {"pluginId": "10038", "alert": "Content Security Policy (CSP) Header Not Set",
                 "risk": "Medium", "url": "http://127.0.0.1:8000/",
                 "description": "<p>Content Security Policy (CSP) is an added layer of security.</p>",
                 "solution": "<p>Ensure that your web server sets the Content-Security-Policy header.</p>",
                 "reference": "https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP", "cweid": "693"},
                {"pluginId": "40012", "alert": "Cross Site Scripting (Reflected)",
                 "risk": "High", "url": "http://127.0.0.1:8000/search?q=x",
                 "param": "q", "evidence": "<script>alert(1)</script>", "attack": "x",
                 "description": "Cross-site scripting description", "solution": "Encode output"}]}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def _write_stub(content: str) -> str:
    fd, path = tempfile.mkstemp(suffix="_stub.py")
    with os.fdopen(fd, "w") as f:
        f.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class SecscanTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.zap = ThreadingHTTPServer(("127.0.0.1", 0), _ZapStub)
        cls.zap_port = cls.zap.server_address[1]
        threading.Thread(target=cls.zap.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.zap.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "安全", "key": "SEC"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        self.src = tempfile.mkdtemp()
        with open(os.path.join(self.src, "package-lock.json"), "w") as f:
            f.write("{}")
        os.environ["SEMGREP_BIN"] = _write_stub(SEMGREP_STUB)
        os.environ["OSV_SCANNER_BIN"] = _write_stub(OSV_STUB)
        os.environ["GITLEAKS_BIN"] = _write_stub(GITLEAKS_STUB)
        os.environ["NUCLEI_BIN"] = _write_stub(NUCLEI_STUB)
        os.environ["NUCLEI_TEMPLATES"] = self.src
        os.environ["ZAP_URL"] = f"http://127.0.0.1:{self.zap_port}"

    def tearDown(self):
        for key in ("SEMGREP_BIN", "OSV_SCANNER_BIN", "GITLEAKS_BIN", "ZAP_URL",
                    "NUCLEI_BIN", "NUCLEI_TEMPLATES"):
            os.environ.pop(key, None)

    def post(self, payload):
        return self.client.post(f"/api/projects/{self.project_id}/security-runs",
                                data=json.dumps(payload), content_type="application/json")

    def test_gitleaks_secret_not_stored_and_defect_once(self):
        body = self.post({"engine": "gitleaks", "target": self.src}).json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["counts"]["high"], 1)
        self.assertNotIn("TOPSECRET", json.dumps(body))
        self.assertEqual(len(body["defect_codes"]), 1)
        again = self.post({"engine": "gitleaks", "target": self.src}).json()
        self.assertEqual(again["new_finding_keys"], [])
        self.assertEqual(again["defect_codes"], [])
        from apps.defects.models import Defect
        self.assertEqual(Defect.objects.filter(project_id=self.project_id).count(), 1)

    def test_semgrep_and_osv_parsing(self):
        body = self.post({"engine": "semgrep", "target": self.src}).json()
        self.assertEqual(body["counts"], {"high": 1, "medium": 1, "low": 0, "info": 0})
        self.assertEqual(len(body["defect_codes"]), 1)  # 仅新增高危建单，中危不建
        body = self.post({"engine": "osv", "target": self.src}).json()
        self.assertEqual(body["counts"]["high"], 1)
        self.assertIn("lodash@4.17.20", body["findings"][0]["location"])

    def test_zap_flow_and_whitelist(self):
        blocked = self.post({"engine": "zap", "target": "https://example.com/"}).json()
        self.assertEqual(blocked["status"], "skipped")
        self.assertIn("白名单", blocked["note"])
        body = self.post({"engine": "zap", "target": "http://127.0.0.1:8000/"}).json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["counts"]["high"], 1)
        self.assertEqual(len(body["defect_codes"]), 1)
        # 详情字段：说明/建议去 HTML 标签、CWE 进参考、参数+证据进依据
        med = next(f for f in body["findings"] if f["rule"] == "10038")
        self.assertIn("added layer of security", med["description"])
        self.assertNotIn("<p>", med["description"])
        self.assertIn("Content-Security-Policy", med["solution"])
        self.assertIn("CWE-693", med["reference"])
        xss = next(f for f in body["findings"] if f["rule"] == "40012")
        self.assertIn("参数：q", xss["evidence"])
        self.assertIn("证据：", xss["evidence"])
        # 自动建的缺陷正文应带解决建议
        from apps.defects.models import Defect
        defect = Defect.objects.get(project_id=self.project_id, code=body["defect_codes"][0])
        self.assertIn("Encode output", defect.versions.get(version_no=1).description)

    def test_missing_engine_and_bad_dir(self):
        os.environ["SEMGREP_BIN"] = "/nonexistent/semgrep"
        body = self.post({"engine": "semgrep", "target": self.src}).json()
        self.assertEqual(body["status"], "skipped")
        body = self.post({"engine": "osv", "target": "/nonexistent/dir/xyz"}).json()
        self.assertEqual(body["status"], "error")

    def test_nuclei_controlled_scan(self):
        body = self.post({"engine": "nuclei", "target": "http://127.0.0.1:9/"}).json()
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["counts"]["high"], 1)   # critical 映射为 high
        self.assertEqual(body["counts"]["info"], 1)
        self.assertEqual(len(body["defect_codes"]), 1)  # 新增高危建单
        git_finding = next(f for f in body["findings"] if f["rule"] == "git-config-exposure")
        self.assertIn("publicly accessible", git_finding["description"])
        self.assertIn("Deny access", git_finding["solution"])
        self.assertIn("CWE-538", git_finding["reference"])
        self.assertIn("curl -X GET", git_finding["evidence"])
        blocked = self.post({"engine": "nuclei", "target": "https://example.com/"}).json()
        self.assertEqual(blocked["status"], "skipped")

    def test_ai_analysis_flow_and_fallback(self):
        from unittest import mock
        from apps.core import llm as llm_module
        body = self.post({"engine": "zap", "target": "http://127.0.0.1:8000/"}).json()
        run_id = body["id"]
        fake = {"summary": "整体以响应头缺失为主，先修 XSS 与 CSP。",
                "items": [
                    {"index": 0, "explain": "没设 CSP 头", "risk": "本目标风险中等",
                     "fix": "在服务端加 Content-Security-Policy 响应头", "priority": "中",
                     "false_positive": "无"},
                    {"index": 1, "explain": "反射型 XSS", "risk": "可被利用窃取会话",
                     "fix": "对输出做编码", "priority": "高", "false_positive": "无"}]}
        with mock.patch.object(llm_module, "configured", return_value=True), \
             mock.patch.object(llm_module, "resolve_model", return_value="test-model"), \
             mock.patch.object(llm_module, "chat_json", return_value=fake):
            resp = self.client.post(f"/api/security-runs/{run_id}/ai-analyze")
        data = resp.json()
        self.assertEqual(data["ai_model"], "test-model")
        self.assertIn("响应头缺失", data["ai_summary"])
        ai0 = data["findings"][0]["ai"]
        self.assertEqual(ai0["explain"], "没设 CSP 头")
        self.assertIn("Content-Security-Policy", ai0["fix"])
        self.assertEqual(data["findings"][1]["ai"]["priority"], "高")
        # AI 分析不影响指纹与新增判定
        self.assertEqual(data["findings"][0]["fingerprint"], body["findings"][0]["fingerprint"])
        # LLM 失败：明确报错且发现不被改动
        with mock.patch.object(llm_module, "configured", return_value=True), \
             mock.patch.object(llm_module, "resolve_model", return_value="test-model"), \
             mock.patch.object(llm_module, "chat_json", return_value=None):
            resp = self.client.post(f"/api/security-runs/{run_id}/ai-analyze")
        self.assertIn("大模型调用失败", resp.json()["error"])
        # 未配置：明确提示未配置
        with mock.patch.object(llm_module, "configured", return_value=False):
            resp = self.client.post(f"/api/security-runs/{run_id}/ai-analyze")
        self.assertIn("未配置", resp.json()["error"])

    def test_baseline_suppresses_new(self):
        body = self.post({"engine": "gitleaks", "target": self.src}).json()
        self.assertEqual(len(body["defect_codes"]), 1)
        resp = self.client.post(f"/api/projects/{self.project_id}/security-baseline",
                                data=json.dumps({"engine": "gitleaks"}), content_type="application/json")
        self.assertEqual(resp.json()["count"], 1)
        # 模拟历史运行被清掉：基线仍应让同一批发现不再算新增、不再建单
        from apps.secscan.models import SecurityRun
        SecurityRun.objects.all().delete()
        again = self.post({"engine": "gitleaks", "target": self.src}).json()
        self.assertEqual(again["new_finding_keys"], [])
        self.assertEqual(again["defect_codes"], [])
        self.assertTrue(all(f["baselined"] for f in again["findings"]))
        from apps.defects.models import Defect
        self.assertEqual(Defect.objects.filter(project_id=self.project_id).count(), 1)
