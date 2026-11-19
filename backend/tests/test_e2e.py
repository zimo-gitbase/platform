"""端到端追溯链验收：需求导入 -> 用例挂钩 -> 一键生成代码 -> 执行 -> 失败自动 BUG
-> BUG 反查需求/用例 -> 需求升版影响分析 -> 代码编辑/恢复版本。"""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, TransactionTestCase, Client

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/hello":
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *args):
        pass

class TraceabilityE2ETest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "示例项目", "key": "DEMO"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        self.base_url = f"http://127.0.0.1:{self.port}"

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_full_chain(self):
        # 1. 需求文档拆分导入：两条需求
        resp = self.post(f"/api/projects/{self.project_id}/requirements/import",
                         {"title": "PRD v1", "content": "# 用户登录\n支持账密登录。\n\n# 订单查询\n按时间查询订单。"})
        created = resp.json()["created"]
        self.assertEqual(len(created), 2)
        req_id = created[0]["id"]
        # 2. 用例挂钩需求
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "登录接口成功", "kind": "api", "requirement_id": req_id})
        case_id = resp.json()["id"]
        # 3. 一键生成代码 -> 执行通过
        resp = self.post(f"/api/testcases/{case_id}/generate-code", {"method": "GET", "path": "/hello"})
        artifact_id = resp.json()["artifact_id"]
        resp = self.post(f"/api/testcases/{case_id}/run", {"base_url": self.base_url})
        self.assertEqual(resp.json()["status"], "passed")
        self.assertEqual(resp.json()["requirement_refs"][0]["code"], "REQ-001")
        # 4. 失败用例 -> 自动 BUG（免审批）且可反查
        resp = self.post(f"/api/projects/{self.project_id}/testcases/",
                         {"title": "不存在接口应失败", "kind": "api", "requirement_id": req_id})
        bad_case_id = resp.json()["id"]
        self.post(f"/api/testcases/{bad_case_id}/generate-code", {"method": "GET", "path": "/missing"})
        resp = self.post(f"/api/testcases/{bad_case_id}/run", {"base_url": self.base_url})
        self.assertEqual(resp.json()["status"], "failed")
        defect_id = resp.json()["defect"]["id"]
        self.assertTrue(resp.json()["defect"]["created"])
        detail = self.client.get(f"/api/defects/{defect_id}/").json()
        self.assertEqual(detail["requirements"][0]["code"], "REQ-001")
        self.assertEqual(detail["testcases"][0]["id"], bad_case_id)
        # 重复失败不重复提单（去重）
        resp = self.post(f"/api/testcases/{bad_case_id}/run", {"base_url": self.base_url})
        self.assertFalse(resp.json()["defect"]["created"])
        self.assertEqual(resp.json()["defect"]["id"], defect_id)
        # 5. 需求升版 -> 影响分析：用例待复核、代码过期
        resp = self.post(f"/api/requirements/{req_id}/upgrade",
                         {"content": "# 用户登录\n支持账密登录与扫码登录。", "change_note": "新增扫码"})
        self.assertEqual(resp.json()["version"], 2)
        case_detail = self.client.get(f"/api/testcases/{case_id}/").json()
        self.assertEqual(case_detail["status"], "needs_review")
        code_detail = self.client.get(f"/api/code/{artifact_id}/").json()
        self.assertEqual(code_detail["status"], "stale")
        v1_content = code_detail["content"]
        # 6. 在线编辑保存新版本 -> 恢复 v1 内容成为新版本
        resp = self.post(f"/api/code/{artifact_id}/save",
                         {"content": v1_content + "\n# manual tweak\n", "change_note": "手工调整"})
        edited_no = resp.json()["version"]
        resp = self.post(f"/api/code/{artifact_id}/restore", {"version_no": 1})
        self.assertEqual(resp.json()["restored_from"], 1)
        self.assertGreater(resp.json()["version"], edited_no)
        code_detail = self.client.get(f"/api/code/{artifact_id}/").json()
        self.assertEqual(code_detail["content"], v1_content)
        # 7. 追溯矩阵覆盖率
        report = self.client.get(f"/api/projects/{self.project_id}/report/").json()
        self.assertEqual(report["counts"]["requirements"], 2)
        self.assertEqual(report["executions"]["total"], 3)
        self.assertEqual(report["executions"]["passed"], 1)
        self.assertEqual(report["executions"]["failed"], 2)
        self.assertEqual(report["defects_by_status"].get("new"), 1)
        health = self.client.get("/api/health/").json()
        self.assertEqual(health["status"], "ok")
        matrix = self.client.get(f"/api/projects/{self.project_id}/traceability").json()
        self.assertEqual(matrix["coverage"]["requirements"], 2)
        self.assertEqual(matrix["coverage"]["covered"], 1)
        self.assertEqual(matrix["orphan_defects"], [])


class ListEndpointsTest(DjangoTestCase):
    def test_project_lists(self):
        client = Client()
        resp = client.post("/api/projects/", data=json.dumps({"name": "列表项目", "key": "LIST"}),
                           content_type="application/json")
        pid = resp.json()["id"]
        client.post(f"/api/projects/{pid}/requirements/import",
                    data=json.dumps({"title": "PRD", "content": "# 登录\n内容。"}),
                    content_type="application/json")
        reqs = client.get(f"/api/projects/{pid}/requirements/").json()["requirements"]
        self.assertEqual(len(reqs), 1)
        client.post(f"/api/projects/{pid}/testcases/",
                    data=json.dumps({"title": "用例一", "kind": "api", "requirement_id": reqs[0]["id"]}),
                    content_type="application/json")
        cases = client.get(f"/api/projects/{pid}/testcases/").json()["testcases"]
        self.assertEqual(len(cases), 1)
        defects = client.get(f"/api/projects/{pid}/defects/").json()["defects"]
        self.assertEqual(defects, [])

class V3FeaturesTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "V3项目", "key": "V3"}),
                                content_type="application/json")
        self.pid = resp.json()["id"]
        self.base_url = f"http://127.0.0.1:{self.port}"

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_discovery_generate_plan_security_suggestion(self):
        # 接口发现：OpenAPI + 源码双路
        openapi = {"paths": {"/hello": {"get": {"summary": "打招呼"}},
                             "/users": {"post": {"summary": "创建用户"}}}}
        resp = self.post(f"/api/projects/{self.pid}/discover/",
                         {"openapi": json.dumps(openapi),
                          "source_code": "@app.get('/orders')\ndef orders(): pass\n"})
        self.assertEqual(resp.json()["discovered"], 3)
        # 发现接口一键生成用例+代码
        resp = self.post(f"/api/projects/{self.pid}/discover/generate-cases", {"auto_code": True})
        created = resp.json()["created"]
        self.assertEqual(len(created), 3)
        hello_case = None
        cases = self.client.get(f"/api/projects/{self.pid}/testcases/").json()["testcases"]
        for c in cases:
            if "打招呼" in c["title"]:
                hello_case = c
        self.assertIsNotNone(hello_case)
        # 测试计划：批量执行 /hello 用例
        resp = self.post(f"/api/projects/{self.pid}/plans/",
                         {"name": "冒烟计划", "testcase_ids": [hello_case["id"]]})
        plan_id = resp.json()["plan_id"]
        resp = self.post(f"/api/plans/{plan_id}/run", {"base_url": self.base_url})
        self.assertEqual(resp.json()["passed"], 1)
        # 按需求智能生成用例
        resp = self.post(f"/api/projects/{self.pid}/requirements/import",
                         {"title": "PRD", "content": "# 用户登录\n支持账密登录。"})
        req_id = resp.json()["created"][0]["id"]
        resp = self.post(f"/api/requirements/{req_id}/generate-cases", {})
        self.assertEqual(len(resp.json()["created"]), 4)
        detail = self.client.get(f"/api/requirements/{req_id}/").json()
        self.assertEqual(len(detail["testcases"]), 4)
        # 安全扫描：内网地址在白名单内，测试服务器无安全头应产生发现
        resp = self.post(f"/api/projects/{self.pid}/security/scan", {"base_url": self.base_url + "/hello"})
        self.assertTrue(resp.json()["allowed"])
        self.assertGreaterEqual(len(resp.json()["findings"]), 3)
        # 安全扫描：公网未授权域名被拦截
        resp = self.post(f"/api/projects/{self.pid}/security/scan", {"base_url": "https://example.com"})
        self.assertEqual(resp.status_code, 403)
        # 环境自检
        resp = self.post(f"/api/projects/{self.pid}/environments/check", {"base_url": self.base_url})
        self.assertIn("checks", resp.json())
        # 修复建议 + 外部缺陷未配置提示：先造一个失败 BUG
        resp = self.post(f"/api/projects/{self.pid}/testcases/",
                         {"title": "必失败用例", "kind": "api", "requirement_id": req_id})
        bad_id = resp.json()["id"]
        self.post(f"/api/testcases/{bad_id}/generate-code", {"method": "GET", "path": "/missing"})
        resp = self.post(f"/api/testcases/{bad_id}/run", {"base_url": self.base_url})
        defect_id = resp.json()["defect"]["id"]
        detail = self.client.get(f"/api/defects/{defect_id}/").json()
        self.assertIn("fix_suggestion", detail)
        self.assertTrue(detail["fix_suggestion"]["possible_causes"])
        self.assertEqual(detail["fix_suggestion"]["regression_testcases"][0]["id"], bad_id)
        resp = self.post(f"/api/defects/{defect_id}/submit-external", {})
        self.assertEqual(resp.status_code, 409)


import os
from unittest import mock
from apps.core import llm as llm_mod

class _LLMHandler(BaseHTTPRequestHandler):
    """OpenAI 兼容桩：/v1/models 与 /v1/chat/completions。"""
    def log_message(self, *a): pass
    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path.endswith("/models"):
            self._json({"data": [{"id": "stub-model-1"}]})
        else:
            self._json({}, 404)
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        system = payload["messages"][0]["content"]
        user = payload["messages"][1]["content"]
        if "需求分析师" in system:
            content = json.dumps([{"title": "语义需求甲", "content": "甲的完整内容"},
                                  {"title": "语义需求乙", "content": "乙的完整内容"}])
        elif "测试工程师" in system:
            content = json.dumps([{"title": "LLM生成-登录成功", "kind": "api", "step": "用正确账密登录", "expect": "返回 token"},
                                  {"title": "LLM生成-密码错误锁定", "kind": "api", "step": "连续输错密码", "expect": "账号锁定"}])
        elif "根因" in system or "缺陷" in user:
            content = json.dumps({"possible_causes": ["LLM根因：接口未部署"], "steps": ["LLM步骤：先部署再回归"]})
        else:
            content = "{}"
        self._json({"choices": [{"message": {"content": content}}]})

class LLMIntegrationTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _LLMHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.env = mock.patch.dict(os.environ, {
            "MAGPIE_API_BASE": f"http://127.0.0.1:{cls.port}/v1",
            "MAGPIE_API_KEY": "sk-test", "MAGPIE_MODEL": ""})
        cls.env.start()
        llm_mod._model_cache = None

    @classmethod
    def tearDownClass(cls):
        cls.env.stop(); cls.server.shutdown()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "LLM项目", "key": "LLM"}),
                                content_type="application/json")
        self.pid = resp.json()["id"]

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_llm_split_casegen_suggestion_and_provision(self):
        self.assertTrue(llm_mod.configured())
        self.assertEqual(llm_mod.resolve_model(), "stub-model-1")
        # 语义拆分（无标题的纯文本也能拆成 2 条）
        resp = self.post(f"/api/projects/{self.pid}/requirements/import",
                         {"title": "PRD", "content": "这是一段没有标题的需求文档，讲了两个功能。"})
        created = resp.json()["created"]
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0]["title"], "语义需求甲")
        # LLM 生成用例
        req_id = created[0]["id"]
        resp = self.post(f"/api/requirements/{req_id}/generate-cases", {})
        titles = [c["title"] for c in resp.json()["created"]]
        self.assertTrue(any(t.startswith("LLM生成-登录成功") for t in titles), titles)
        # LLM 修复建议
        resp = self.post(f"/api/projects/{self.pid}/testcases/",
                         {"title": "必失败", "kind": "api", "requirement_id": req_id})
        bad = resp.json()["id"]
        self.post(f"/api/testcases/{bad}/generate-code", {"method": "GET", "path": "/missing"})
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            resp = self.post(f"/api/testcases/{bad}/run", {"base_url": f"http://127.0.0.1:{port}"})
            did = resp.json()["defect"]["id"]
        finally:
            srv.shutdown()
        # R61 修复后：详情默认返回规则版（不调 LLM），大模型版走刷新接口写缓存后再读
        detail = self.client.get(f"/api/defects/{did}/").json()
        self.assertEqual(detail["fix_suggestion_source"], "rule")
        self.assertIn("规则分析", detail["fix_suggestion"]["summary"])
        refresh = self.post(f"/api/defects/{did}/fix-suggestion", {})
        self.assertEqual(refresh.status_code, 200)
        self.assertEqual(refresh.json()["fix_suggestion_source"], "llm")
        detail = self.client.get(f"/api/defects/{did}/").json()
        self.assertEqual(detail["fix_suggestion_source"], "cache")
        self.assertIn("大模型分析", detail["fix_suggestion"]["summary"])
        self.assertTrue(any("LLM根因" in c for c in detail["fix_suggestion"]["possible_causes"]))
        # 补齐 dry_run
        resp = self.post(f"/api/projects/{self.pid}/environments/provision", {"dry_run": True})
        self.assertIn("steps", resp.json())
        self.assertIn("status", resp.json())


from django.test import override_settings
from django.utils import timezone
from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
import io, zipfile
from apps.executions.plans import run_due_plans
from apps.executions.models import TestPlan

@override_settings(PLATFORM_AUTH_REQUIRED=True)
class AuthFlowTest(DjangoTestCase):
    def post(self, c, url, payload):
        return c.post(url, data=json.dumps(payload), content_type="application/json")

    def test_setup_login_guard_and_users(self):
        c = Client()
        self.assertEqual(c.get("/api/projects/").status_code, 200)  # 待设置状态放行
        resp = self.post(c, "/api/auth/setup", {"username": "boss", "password": "secret1"})
        self.assertEqual(resp.status_code, 201, resp.content)
        token = resp.json()["token"]
        self.assertEqual(c.get("/api/projects/").status_code, 401)  # 有用户后未登录拦截
        self.assertEqual(c.get("/api/projects/", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)
        self.assertEqual(self.post(c, "/api/auth/setup", {"username": "x", "password": "secret1"}).status_code, 403)
        self.assertEqual(self.post(c, "/api/auth/login", {"username": "boss", "password": "wrong"}).status_code, 401)
        resp = self.post(c, "/api/auth/login", {"username": "boss", "password": "secret1"})
        self.assertEqual(resp.status_code, 200)
        me = c.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(me.json()["username"], "boss")
        resp = self.post(c, "/api/auth/users", {"username": "tester1", "password": "secret2"})
        self.assertEqual(resp.status_code, 403)  # 无 token 不能建号（中间件先拦也会是401/403）
        resp = c.post("/api/auth/users", data=json.dumps({"username": "tester1", "password": "secret2"}),
                      content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.post(c, "/api/auth/login", {"username": "tester1", "password": "secret2"})
        self.assertEqual(resp.status_code, 200)


class FinalRoundTest(DjangoTestCase):
    def setUp(self):
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "收尾项目", "key": "FIN"}),
                                content_type="application/json")
        self.pid = resp.json()["id"]

    def post(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type="application/json")

    def test_elements_to_po_case_loop(self):
        resp = self.post("/api/assets/elements/sync", {
            "project_id": self.pid, "url": "https://app.test/login", "title": "登录页",
            "elements": [
                {"name": "usernameInput", "semantic": "用户名输入框",
                 "locators": [{"strategy": "css", "value": "#username", "score": 95}]},
                {"name": "loginBtn", "semantic": "登录按钮",
                 "locators": [{"strategy": "text", "value": "登录", "score": 80},
                              {"strategy": "css", "value": ".btn-login", "score": 60}]},
            ]})
        self.assertEqual(resp.json()["synced"], 2)
        resp = self.post(f"/api/projects/{self.pid}/elements/generate-case", {"page_name": "Login"})
        self.assertEqual(resp.status_code, 201, resp.content)
        detail = self.client.get(f"/api/code/{resp.json()['artifact_id']}/").json()
        content = detail["content"]
        self.assertIn("class LoginPage", content)
        self.assertIn("#username", content)
        self.assertIn("text=登录", content)

    def test_schedule_due_plan_runs(self):
        resp = self.post(f"/api/projects/{self.pid}/testcases/", {"title": "调度用例", "kind": "api"})
        case_id = resp.json()["id"]
        resp = self.post(f"/api/projects/{self.pid}/plans/", {"name": "夜间回归", "testcase_ids": [case_id]})
        plan_id = resp.json()["plan_id"]
        resp = self.post(f"/api/plans/{plan_id}/schedule",
                         {"enabled": True, "type": "interval", "interval_hours": 1})
        self.assertTrue(resp.json()["next_run_at"])
        plan = TestPlan.objects.get(id=plan_id)
        plan.next_run_at = timezone.now() - timedelta(minutes=1)
        plan.save(update_fields=["next_run_at"])
        ran = run_due_plans()
        self.assertEqual(len(ran), 1)
        plan.refresh_from_db()
        self.assertIsNotNone(plan.last_run_at)

    def test_report_trends_shape(self):
        report = self.client.get(f"/api/projects/{self.pid}/report/").json()
        self.assertEqual(len(report["trends"]["days"]), 14)
        self.assertIn("pass_rate", report["trends"]["days"][-1])

    def test_datafactory_generate_and_cleanup(self):
        resp = self.post(f"/api/projects/{self.pid}/testdata/", {"kind": "user", "count": 3})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.json()["records"]), 3)
        self.assertTrue(resp.json()["records"][0]["phone"].startswith("199"))
        run_id = resp.json()["run_id"]
        resp = self.post(f"/api/projects/{self.pid}/testdata/cleanup", {"run_id": run_id})
        self.assertGreaterEqual(resp.json()["deleted_batches"], 1)
        rows = self.client.get(f"/api/projects/{self.pid}/testdata/").json()["batches"]
        self.assertEqual(rows, [])

    def test_docx_requirement_import(self):
        xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
               '<w:p><w:r><w:t># 登录功能</w:t></w:r></w:p>'
               '<w:p><w:r><w:t>用户可以用账号密码登录</w:t></w:r></w:p>'
               '<w:p><w:r><w:t># 订单功能</w:t></w:r></w:p>'
               '<w:p><w:r><w:t>用户可以下单购买</w:t></w:r></w:p>'
               '</w:body></w:document>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            zf.writestr("word/document.xml", xml)
        upload = SimpleUploadedFile("需求.docx", buf.getvalue(),
                                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        resp = self.client.post(f"/api/projects/{self.pid}/requirements/import", {"file": upload})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertGreaterEqual(len(resp.json()["created"]), 2)

    def test_postman_import(self):
        collection = {"info": {"name": "示例"}, "item": [
            {"name": "登录", "request": {"method": "POST", "url": {"path": ["api", "login"]}}},
            {"name": "组", "item": [
                {"name": "订单列表", "request": {"method": "GET", "url": "https://x.test/api/orders"}}]},
        ]}
        resp = self.post(f"/api/projects/{self.pid}/discover/postman", {"collection": collection})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.json()["discovered"], 2)
        rows = self.client.get(f"/api/projects/{self.pid}/discover/").json()["apis"]
        self.assertTrue(any(a["source"] == "postman" for a in rows))


class _SiteHandler(BaseHTTPRequestHandler):
    """多页测试站点：/home 有登录墙，登录后有 /page-a。"""
    def log_message(self, *a): pass
    def _send(self, html, status=200, headers=None):
        body = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path == "/":
            self._send('<a href="/login">登录</a><a href="/public">公开页</a><button id="homeBtn">首页按钮</button>')
        elif self.path == "/public":
            self._send('<input id="pubInput" type="text"><a href="/">回首页</a>')
        elif self.path == "/login":
            self._send('<form method="POST" action="/do-login">'
                       '<input id="u" name="username" type="text">'
                       '<input id="p" name="pwd" type="password">'
                       '<button type="submit">登录</button></form>')
        elif self.path == "/home":
            if "session=ok" in (self.headers.get("Cookie") or ""):
                self._send('<a href="/page-a">功能页A</a><button id="dashBtn">工作台按钮</button>')
            else:
                self._send("", status=302, headers={"Location": "/login"})
        elif self.path == "/page-a":
            self._send('<input id="q" type="text"><button id="searchBtn">查询</button>')
        elif self.path == "/slow":
            time.sleep(25)  # 故意挂起：验证任务超时杀进程与手动停止
            self._send('<button id="slowBtn">慢页面按钮</button>')
        elif self.path == "/app":
            # SPA 页签页：点按钮用 JS 切换内容（网址不变），验证点击驱动探索与视图拆分
            self._send(
                '<header><button id="iconBtn" title="主题切换" '
                'style="width:26px;height:26px"><svg width="14" height="14">'
                '<circle cx="7" cy="7" r="6"></circle></svg></button>'
                '<button id="hdrBtn">页头按钮</button></header>'
                '<div class="sidebar"><button id="tabA" onclick="showA()">客户列表</button>'
                '<button id="tabB" onclick="showB()">订单管理</button>'
                '<button id="delBtn" onclick="pwn()">删除</button></div>'
                '<main><div id="panel"></div></main>'
                '<div id="custModal" style="display:none;position:fixed;inset:0;'
                'background:rgba(0,0,0,.45)"><div role="dialog" style="background:#fff;'
                'margin:120px auto;width:300px;padding:16px">'
                '<input id="dlgName" type="text"><button id="dlgOk">完成</button></div></div>'
                '<script>'
                'function showA(){document.getElementById("panel").innerHTML='
                '\'<input id="custName" type="text"><button id="custSearch">查询客户</button>\''
                '+\'<button id="dlgOpen" onclick="openDlg()">新建客户</button>\';}'
                'function openDlg(){document.getElementById("custModal").style.display="block";}'
                'function showB(){document.getElementById("panel").innerHTML='
                '\'<input id="orderNo" type="text"><button id="orderSearch">查询订单</button>\';}'
                'function pwn(){document.getElementById("panel").innerHTML='
                '\'<input id="pwned" type="text">\';}'
                'showA();'
                '</script>')
        else:
            self._send("nf", status=404)
    def do_POST(self):
        if self.path == "/do-login":
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            self._send("", status=302, headers={"Location": "/home", "Set-Cookie": "session=ok"})
        else:
            self._send("nf", status=404)


class CrawlTest(TransactionTestCase):
    """抓取任务化验收：建任务立即返回 -> 后台抓 -> 快照/SSE 看进度 -> 终态。
    用 TransactionTestCase 是为了让后台线程的连接能看到已提交的任务行。"""
    def setUp(self):
        from apps.executions.provision import status as prov_status
        st = prov_status()
        if not (st["playwright"] and st["chromium"]):
            self.skipTest("本环境无 Playwright/Chromium，跳过爬取实测")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _SiteHandler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "爬取项目", "key": "CRW"}),
                                content_type="application/json")
        self.pid = resp.json()["id"]

    def tearDown(self):
        self.srv.shutdown()

    def _start(self, payload):
        resp = self.client.post(f"/api/projects/{self.pid}/elements/crawl",
                                data=json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()["job_id"]

    def _wait_terminal(self, jid, deadline=120):
        end = time.time() + deadline
        snap = {}
        while time.time() < end:
            snap = self.client.get(f"/api/projects/{self.pid}/elements/crawl/{jid}").json()
            if snap["status"] != "running":
                return snap
            time.sleep(1)
        self.fail(f"抓取任务 {jid} 在 {deadline}s 内未结束，最后状态：{snap}")

    def test_auto_crawl_with_login(self):
        payload = {"start_url": f"http://127.0.0.1:{self.port}/home", "max_pages": 10,
                   "username": "tester", "password": "pw123456"}
        jid = self._start(payload)
        snap = self._wait_terminal(jid)
        self.assertEqual(snap["status"], "done", snap)
        self.assertTrue(snap["login_performed"])
        self.assertGreaterEqual(snap["pages_done"], 2)
        types = [e["type"] for e in snap["events"]]
        self.assertIn("visiting", types)   # 流式进度：访问事件
        self.assertIn("page", types)       # 流式进度：完成事件
        rows = self.client.get(f"/api/projects/{self.pid}/elements/").json()["elements"]
        names = {r["name"] for r in rows}
        self.assertIn("dashBtn", names)   # 登录后工作台页的元素
        self.assertIn("q", names)          # 二级页面 /page-a 的元素
        # SSE 流：补发全部事件并以 end 收尾
        resp = self.client.get(f"/api/projects/{self.pid}/elements/crawl/{jid}/stream")
        self.assertTrue(resp["Content-Type"].startswith("text/event-stream"))
        body = b"".join(resp.streaming_content).decode()
        self.assertIn('"type": "page"', body)
        self.assertIn('"type": "end"', body)
        # id 定位换算回归：生成的代码里是 #q 而不是 ##q
        q_row = next(r for r in rows if r["name"] == "q")
        resp = self.client.post(f"/api/projects/{self.pid}/elements/generate-case",
                                data=json.dumps({"element_ids": [q_row["id"]], "page_name": "PageA"}),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)
        content = self.client.get(f"/api/code/{resp.json()['artifact_id']}/").json()["content"]
        self.assertIn("#q", content)
        self.assertNotIn("##", content)

    def test_crawl_timeout_keeps_partial_and_reports(self):
        jid = self._start({"start_url": f"http://127.0.0.1:{self.port}/slow",
                           "max_pages": 5, "timeout_seconds": 6})
        snap = self._wait_terminal(jid, deadline=90)
        self.assertEqual(snap["status"], "timeout", snap)
        self.assertIn("超时", snap["message"])

    def test_crawl_cancel(self):
        jid = self._start({"start_url": f"http://127.0.0.1:{self.port}/slow",
                           "max_pages": 5, "timeout_seconds": 300})
        end = time.time() + 30
        while time.time() < end:  # 等任务进入正在访问 /slow 的状态再停
            snap = self.client.get(f"/api/projects/{self.pid}/elements/crawl/{jid}").json()
            if "/slow" in (snap.get("current_url") or ""):
                break
            time.sleep(0.5)
        resp = self.client.post(f"/api/projects/{self.pid}/elements/crawl/{jid}/cancel",
                                data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        snap = self._wait_terminal(jid, deadline=60)
        self.assertEqual(snap["status"], "cancelled", snap)

    def test_provision_phase_respects_timeout(self):
        """环境补齐阶段也受任务总超时约束（曾出现补齐下载 555 秒不终止的缺陷）。"""
        import apps.executions.provision as prov
        from unittest import mock

        def slow_provision():
            time.sleep(60)
            return {"all_ok": True, "steps": [], "status": {}}

        fake_status = {"python": "3", "pytest": True, "requests": True,
                       "playwright": False, "chromium": False}
        with mock.patch.object(prov, "status", return_value=fake_status), \
                mock.patch.object(prov, "provision", side_effect=slow_provision):
            jid = self._start({"start_url": f"http://127.0.0.1:{self.port}/page-a",
                               "max_pages": 3, "timeout_seconds": 5})
            snap = self._wait_terminal(jid, deadline=40)
        self.assertEqual(snap["status"], "timeout", snap)
        self.assertIn("环境补齐", snap["message"])

    def test_cancel_during_provision(self):
        """环境补齐阶段点停止也要能终止任务。"""
        import apps.executions.provision as prov
        from unittest import mock

        def slow_provision():
            time.sleep(60)
            return {"all_ok": True, "steps": [], "status": {}}

        fake_status = {"python": "3", "pytest": True, "requests": True,
                       "playwright": False, "chromium": False}
        with mock.patch.object(prov, "status", return_value=fake_status), \
                mock.patch.object(prov, "provision", side_effect=slow_provision):
            jid = self._start({"start_url": f"http://127.0.0.1:{self.port}/page-a",
                               "max_pages": 3, "timeout_seconds": 300})
            time.sleep(2)
            resp = self.client.post(f"/api/projects/{self.pid}/elements/crawl/{jid}/cancel",
                                    data="{}", content_type="application/json")
            self.assertEqual(resp.status_code, 200, resp.content)
            snap = self._wait_terminal(jid, deadline=40)
        self.assertEqual(snap["status"], "cancelled", snap)

    def test_spa_tab_views_split_and_danger_skipped(self):
        """点击驱动探索：页签切换出的视图独立成页、元素不混杂；「删除」按钮绝不点。"""
        jid = self._start({"start_url": f"http://127.0.0.1:{self.port}/app", "max_pages": 10})
        snap = self._wait_terminal(jid)
        self.assertEqual(snap["status"], "done", snap)
        data = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        app_pages = [p for p in data["pages"] if "/app" in p["url"]]
        self.assertGreaterEqual(len(app_pages), 2, data["pages"])  # 至少拆出两个视图
        by_name = {}
        for p in app_pages:
            by_name.setdefault(p["name"], set()).update(e["name"] for e in p["elements"])
        all_names = set().union(*by_name.values()) if by_name else set()
        self.assertNotIn("pwned", all_names)  # 点了删除才会出现，必须不存在
        order_pages = [n for n, names in by_name.items() if "orderNo" in names]
        self.assertTrue(order_pages, by_name)
        self.assertIn("订单管理", order_pages[0])  # 视图名带点击路径（面包屑）
        cust_pages = [names for names in by_name.values() if "custName" in names]
        self.assertTrue(cust_pages)
        self.assertNotIn("orderNo", cust_pages[0])  # 两视图元素互不混杂
        # 区域标记：导航里的页签按钮是「导航」，主体面板里的输入框是「主体」
        flat = {e["name"]: e for e in data["elements"]}
        self.assertEqual(flat["orderNo"]["region"], "主体")
        self.assertEqual(flat["tabB"]["region"], "导航")
        # 语义富化：只有图标、没有文字的按钮，靠 title 也能在「说明」里说清是什么
        self.assertEqual(flat["iconBtn"]["semantic"], "主题切换")
        # 坐标：元素带视口坐标，供截图标记定位
        self.assertGreater(flat["orderNo"]["box"].get("w", 0), 0)
        # 弹窗遮挡：打开「新建客户」弹窗的视图单独成页，弹窗内元素正常、底层元素标 covered
        modal_pages = [p for p in app_pages
                       if "dlgName" in {e["name"] for e in p["elements"]}]
        self.assertTrue(modal_pages, [p["name"] for p in app_pages])
        mels = {e["name"]: e for e in modal_pages[0]["elements"]}
        self.assertEqual(mels["dlgName"]["region"], "弹窗")
        self.assertFalse(mels["dlgName"]["covered"])
        self.assertTrue(mels["custName"]["covered"])
        base_page = next(p for p in app_pages
                         if "custName" in {e["name"] for e in p["elements"]}
                         and "dlgName" not in {e["name"] for e in p["elements"]})
        bels = {e["name"]: e for e in base_page["elements"]}
        self.assertFalse(bels["custName"]["covered"])
        # 全局框架：每个视图都有的页头按钮归入 shared，各视图内容不算 shared
        shared_names = {e["name"] for g in data["shared_groups"] for e in g["elements"]}
        self.assertIn("hdrBtn", shared_names)
        self.assertNotIn("orderNo", shared_names)
        order_row = next(e for e in data["elements"] if e["name"] == "orderNo")
        hdr_row = next(e for e in data["elements"] if e["name"] == "hdrBtn")
        self.assertFalse(order_row["shared"])
        self.assertTrue(hdr_row["shared"])
        # 截图：视图带截图，接口返回 JPEG
        shot_page = next(p for p in data["pages"] if p["has_shot"])
        resp = self.client.get(
            f"/api/projects/{self.pid}/elements/pages/{shot_page['id']}/screenshot")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/jpeg")
        self.assertGreater(len(resp.content), 1000)
        # 删页：只删订单视图一页，客户视图不受影响
        order_page = next(p for p in app_pages
                          if "orderNo" in {e["name"] for e in p["elements"]})
        resp = self.client.post(
            f"/api/projects/{self.pid}/elements/pages/{order_page['id']}/delete",
            data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        data2 = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        remaining = {e["name"] for e in data2["elements"]}
        self.assertNotIn("orderNo", remaining)
        self.assertIn("custName", remaining)
        # 一键删除全部导航元素：导航区域的副本全删，主体元素不受影响
        nav_before = [e for e in data2["elements"] if e["region"] == "导航"]
        self.assertTrue(nav_before)
        resp = self.client.post(
            f"/api/projects/{self.pid}/elements/navigation/delete-all",
            data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["deleted"], len(nav_before))
        data3 = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        self.assertFalse([e for e in data3["elements"] if e["region"] == "导航"])
        self.assertIn("custName", {e["name"] for e in data3["elements"]})
        # 存量推断：region 为空、但在多个视图共有且坐标落在左侧栏内的元素，
        # 列表里应显示为导航且能被一键删除（单视图独有的靠左内容元素不会被误判）
        from apps.elements.models import PageObject as PO, UiElement as UE
        from apps.projects.models import Project
        proj = Project.objects.get(id=self.pid)
        for i in (1, 2):
            pg = PO.objects.create(project=proj, url_template="http://legacy.test/app",
                                   page_fingerprint=f"legacyfp000{i}", shot_vp=[1280, 800])
            for j in (1, 2, 3, 4):
                UE.objects.create(
                    page_object=pg, name=f"railItem{j}", fingerprint=f"railfp{j}",
                    locators=[{"strategy": "id", "value": f"#railItem{j}", "score": 90}],
                    region="", box={"x": 8, "y": 60 + j * 40, "w": 150, "h": 32})
        data4 = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        rail = next(e for e in data4["elements"] if e["name"] == "railItem1")
        self.assertEqual(rail["region"], "导航")
        resp = self.client.post(
            f"/api/projects/{self.pid}/elements/navigation/delete-all",
            data="{}", content_type="application/json")
        self.assertEqual(resp.json()["deleted"], 8)
        self.assertFalse(UE.objects.filter(name__startswith="railItem").exists())
        # 一键删除全部元素：视图与元素全清，列表回到空
        data5 = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        resp = self.client.post(
            f"/api/projects/{self.pid}/elements/delete-all",
            data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["deleted_pages"], len(data5["pages"]))
        self.assertEqual(resp.json()["deleted_elements"], len(data5["elements"]))
        data6 = self.client.get(f"/api/projects/{self.pid}/elements/").json()
        self.assertEqual(data6["pages"], [])
        self.assertEqual(data6["elements"], [])

    def test_crawl_rejects_public_host(self):
        resp = self.client.post(f"/api/projects/{self.pid}/elements/crawl",
                                data=json.dumps({"start_url": "https://example.com/"}),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400, resp.content)
