"""验收修复 C 组：
1. 生成用例消费 OpenAPI 必填参数（discovery.request_params → codegen 带参请求），
   并在真实本地 HTTP 服务上跑通生成的 py 代码；
2. 一键全流程阶段间健康门禁（目标挂了就隔离、不产生假失败）；
3. 安全高危聚合建单 + 批量忽略 + 阈值告警。
"""
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.test import Client, TestCase as DjangoTestCase

from apps.codegen.services import generate_api_test_code, generate_api_ts_code, generate_for_testcase
from apps.projects.discovery import discover, parse_openapi
from apps.projects.contract import record_snapshot
from apps.projects.models import Project
from apps.testcases.models import TestCase
from apps.pipeline import services as pipeline_services
from apps.pipeline.models import PipelineRun
from apps.secscan import services as sec_services
from apps.secscan.models import SecBaseline, SecurityRun

SPEC = {
    "openapi": "3.0.0",
    "components": {
        "parameters": {
            "LimitParam": {"name": "limit", "in": "query", "required": True,
                           "schema": {"type": "integer", "example": 10}},
        },
    },
    "paths": {
        "/api/items": {
            "get": {
                "summary": "列出条目",
                "parameters": [
                    {"$ref": "#/components/parameters/LimitParam"},
                    {"name": "q", "in": "query", "required": False,
                     "schema": {"type": "string"}},
                ],
                "responses": {"200": {"description": "ok"}},
            },
        },
        "/api/login": {
            "post": {
                "summary": "登录",
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {
                        "type": "object", "required": ["username"],
                        "properties": {
                            "username": {"type": "string"},
                            "password": {"type": "string"},
                        }}}},
                },
                "responses": {"200": {"description": "ok"}},
            },
        },
        "/api/upload": {
            "post": {
                "summary": "上传",
                "requestBody": {
                    "required": True,
                    "content": {"multipart/form-data": {"schema": {
                        "type": "object", "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}}}}},
                },
                "responses": {"200": {"description": "ok"}},
            },
        },
        "/api/users/{id}": {
            "get": {
                "summary": "用户详情",
                "parameters": [{"name": "id", "in": "path", "required": True,
                                "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "ok"}},
            },
        },
    },
}


class _StubService(BaseHTTPRequestHandler):
    """真实被测桩：缺必填参数就 400（复现验收报告里生成用例 400 失败的场景），
    带齐参数才 200。"""

    def _send(self, code, payload):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        if urlparse(self.path).path == "/api/items":
            if "limit" not in qs:
                self._send(400, {"error": "缺少必填参数 limit"})
                return
            self._send(200, {"ok": True, "items": []})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        if urlparse(self.path).path == "/api/login":
            if "username" not in body:
                self._send(400, {"error": "缺少必填字段 username"})
                return
            self._send(200, {"ok": True})
            return
        self._send(404, {"error": "not found"})

    def log_message(self, *args):
        pass


class RequestParamsTest(DjangoTestCase):
    def test_parse_openapi_request_params(self):
        rows = {r["path"]: r for r in parse_openapi(SPEC)}
        items = rows["/api/items"]["request_params"]
        # $ref 解一层：limit 必填且带 example；可选 q 不收录
        self.assertEqual(items["parameters"], [
            {"name": "limit", "in": "query", "type": "integer", "example": 10}])
        self.assertFalse(items["body_required"])
        login = rows["/api/login"]["request_params"]
        self.assertTrue(login["body_required"])
        self.assertEqual(login["body"]["required"], ["username"])
        self.assertEqual(login["body"]["properties"], {"username": "test"})
        # 非 JSON 只记字段名，不给占位值
        upload = rows["/api/upload"]["request_params"]
        self.assertEqual(upload["body"]["required"], ["file"])
        self.assertEqual(upload["body"]["properties"], {})
        user = rows["/api/users/{id}"]["request_params"]
        self.assertEqual(user["parameters"], [
            {"name": "id", "in": "path", "type": "integer", "example": 1}])

    def test_generated_py_code_passes_against_real_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _StubService)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}"
            rows = {r["path"]: r for r in parse_openapi(SPEC)}
            # 缺参的旧式代码在真实服务上就是 400（复现验收问题）
            old_code = generate_api_test_code(case_code="TC-OLD", title="旧代码",
                                              method="GET", path="/api/items")
            ns = {}
            exec(compile(old_code, "<generated>", "exec"), ns)
            with self.assertRaises(AssertionError):
                ns["test_tc_old"](base)
            # 带参的新代码真实跑通
            rp = rows["/api/items"]["request_params"]
            code = generate_api_test_code(case_code="TC-NEW", title="带参",
                                          method="GET", path="/api/items",
                                          request_params=rp)
            self.assertIn('params = {"limit": 10}', code)
            ns = {}
            exec(compile(code, "<generated>", "exec"), ns)
            ns["test_tc_new"](base)  # 不抛错即 200 通过
            # POST 带 body 同样真实跑通
            rp_login = rows["/api/login"]["request_params"]
            code2 = generate_api_test_code(case_code="TC-LOGIN", title="登录带参",
                                           method="POST", path="/api/login",
                                           request_params=rp_login)
            self.assertIn('payload = {"username": "test"}', code2)
            ns2 = {}
            exec(compile(code2, "<generated>", "exec"), ns2)
            ns2["test_tc_login"](base)
            # TS 代码同样带参
            ts = generate_api_ts_code(case_code="TC-NEW", title="带参", method="GET",
                                      path="/api/items", request_params=rp)
            self.assertIn("limit=10", ts)
            ts2 = generate_api_ts_code(case_code="TC-LOGIN", title="登录带参", method="POST",
                                       path="/api/login", request_params=rp_login)
            self.assertIn('data: {"username": "test"}', ts2)
        finally:
            server.shutdown()
            server.server_close()

    def test_no_params_code_unchanged(self):
        code = generate_api_test_code(case_code="TC-201", title="登录成功", method="POST",
                                      path="/api/login", requirement_code="REQ-102")
        self.assertIn('requests.request("POST", f"{base_url}/api/login", timeout=10)', code)
        self.assertNotIn("params =", code)
        self.assertNotIn("payload =", code)
        self.assertNotIn("headers =", code)
        compile(code, "<generated>", "exec")
        ts = generate_api_ts_code(case_code="TC-201", title="登录成功", method="POST",
                                  path="/api/users/{id}")
        self.assertIn("request.fetch(BASE_URL + \"/api/users/1\"", ts)
        self.assertNotIn("data:", ts)
        self.assertNotIn("headers:", ts)

    def test_discover_persists_and_snapshot_carries_request_params(self):
        owner = get_user_model().objects.create_user(username="c-owner")
        project = Project.objects.create(name="C 项目", key="CAC", owner=owner)
        spec_text = json.dumps(SPEC)
        saved = discover(project, openapi_text=spec_text)
        self.assertGreaterEqual(len(saved), 4)
        api = project.discovered_apis.get(path="/api/items")
        self.assertEqual(api.request_params["parameters"][0]["name"], "limit")
        snap = record_snapshot(project, spec_text)
        self.assertTrue(snap["changed"])
        from apps.projects.models import ApiSpecSnapshot
        endpoints = ApiSpecSnapshot.objects.get(
            project=project, version_no=snap["version_no"]).endpoints
        by_path = {e["path"]: e for e in endpoints}
        self.assertEqual(by_path["/api/login"]["request_params"]["body"]["required"],
                         ["username"])

    def test_generate_cases_from_apis_passes_request_params(self):
        owner = get_user_model().objects.create_user(username="c-owner2")
        project = Project.objects.create(name="C 项目二", key="CAB", owner=owner)
        discover(project, openapi_text=json.dumps(SPEC))
        client = Client()
        resp = client.post(f"/api/projects/{project.id}/discover/generate-cases",
                           data=json.dumps({"auto_code": True, "language": "py"}),
                           content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        created = resp.json()["created"]
        self.assertGreaterEqual(len(created), 4)
        from apps.codegen.models import TestCodeArtifact
        codes = []
        for item in created:
            art = TestCodeArtifact.objects.get(id=item["artifact_id"])
            codes.append(art.versions.get(version_no=art.current_version).content)
        joined = "\n".join(codes)
        self.assertIn('params = {"limit": 10}', joined)
        self.assertIn('payload = {"username": "test"}', joined)

    def test_generate_for_testcase_passthrough(self):
        owner = get_user_model().objects.create_user(username="c-owner3")
        project = Project.objects.create(name="C 项目三", key="CAD", owner=owner)
        case = TestCase.objects.create(project=project, code="TC-900",
                                       title="带参用例", kind="api")
        rp = {"parameters": [{"name": "limit", "in": "query", "type": "integer",
                              "example": 5}],
              "body": {"required": [], "properties": {}}, "body_required": False}
        art = generate_for_testcase(case, user=owner, method="GET", path="/api/items",
                                    request_params=rp)
        content = art.versions.get(version_no=art.current_version).content
        self.assertIn('params = {"limit": 5}', content)


class PipelineGateTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="c-pipe-owner")
        self.project = Project.objects.create(name="门禁项目", key="CGATE", owner=self.owner)

    def test_dead_target_gates_execute_perf_chaos(self):
        dead = "http://127.0.0.1:9"
        run = PipelineRun.objects.create(project=self.project, name="门禁轮次", config={
            "env_check": False, "prepare_cases": False, "auto_code": False,
            "execute_plan": True, "base_url": dead,
            "perf_target": dead, "chaos_target": dead, "security_engines": []})
        pipeline_services.run_pipeline(run.id)
        run.refresh_from_db()
        stages = {s["key"]: s for s in run.stages}
        for key in ("execute_plan", "perf", "chaos"):
            self.assertEqual(stages[key]["status"], "skipped", key)
            self.assertTrue(run.summary[key].get("gated"), key)
            self.assertIn("健康门禁", stages[key]["note"])
        # 被隔离不算失败、不产生假失败；裁决为 conditional 并如实写明原因
        self.assertEqual(run.status, "done")
        self.assertEqual(run.verdict, "conditional")
        self.assertTrue(any("隔离" in r for r in run.summary["verdict_reasons"]))

    def test_target_alive_semantics(self):
        alive, _ = pipeline_services._target_alive("")
        self.assertTrue(alive)
        alive, reason = pipeline_services._target_alive("http://127.0.0.1:9")
        self.assertFalse(alive)
        self.assertTrue(reason)


class SecscanAggregationTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="c-sec-owner")
        self.project = Project.objects.create(name="聚合项目", key="CSEC", owner=self.owner)

    def _osv(self, lock, version):
        return sec_services._finding(
            "osv", "GHSA-35jh-r3h4-6jhm", "high", "Prototype Pollution in lodash",
            f"{lock} · lodash@{version}（npm）")

    def _gitleaks(self, location):
        return sec_services._finding(
            "gitleaks", "generic-api-key", "high", "Generic API Key", location)

    def test_aggregate_creates_two_defects_for_eight_findings(self):
        # 同一漏洞打中同一包的 5 个不同版本/锁文件 → 同一修复动作，聚合成 1 单；
        # 同规则 gitleaks 3 个不同文件 → 1 单
        findings = [self._osv("package-lock.json", "4.17.20"),
                    self._osv("package-lock.json", "4.17.21"),
                    self._osv("pnpm-lock.yaml", "4.17.20"),
                    self._osv("package-lock.json", "4.17.19"),
                    self._osv("yarn.lock", "4.17.20"),
                    self._gitleaks("config.py:7"),
                    self._gitleaks("app/settings.py:3"),
                    self._gitleaks("deploy/env.sh:12")]
        codes = sec_services._auto_create_defects(self.project, findings, self.owner)
        self.assertEqual(len(codes), 2)
        from apps.defects.models import Defect
        defects = list(Defect.objects.filter(project=self.project))
        self.assertEqual(len(defects), 2)
        by_title = {d.title: d for d in defects}
        osv_title = [t for t in by_title if "GHSA-35jh-r3h4-6jhm" in t][0]
        self.assertIn("共 5 处", osv_title)
        osv_desc = by_title[osv_title].versions.get(version_no=1).description
        for ver in ("4.17.20", "4.17.21", "4.17.19"):
            self.assertIn(f"lodash@{ver}", osv_desc)
        self.assertIn("pnpm-lock.yaml", osv_desc)
        gl_title = [t for t in by_title if "generic-api-key" in t][0]
        self.assertIn("共 3 处", gl_title)
        gl_desc = by_title[gl_title].versions.get(version_no=1).description
        for loc in ("config.py:7", "app/settings.py:3", "deploy/env.sh:12"):
            self.assertIn(loc, gl_desc)
        # 同 advisory 打中不同包名是不同修复动作，不合并；已建的组不重复建单
        codes2 = sec_services._auto_create_defects(
            self.project,
            [self._osv("package-lock.json", "4.17.20"),
             sec_services._finding("osv", "GHSA-35jh-r3h4-6jhm", "high",
                                  "Prototype Pollution in react",
                                  "package-lock.json · react@18.0.0（npm）")],
            self.owner)
        self.assertEqual(len(codes2), 1)
        self.assertEqual(Defect.objects.filter(project=self.project).count(), 3)
        # 每建一个聚合缺陷记一笔审计
        from apps.core.models import AuditLog
        self.assertEqual(
            AuditLog.objects.filter(action="defect.auto_create").count(), 3)

    def test_ignore_findings_merges_into_baseline(self):
        # 一次运行只有一个引擎：osv 发现与 gitleaks 发现分属两次运行
        osv_f = self._osv("package-lock.json", "4.17.20")
        gl_f = self._gitleaks("config.py:7")
        SecurityRun.objects.create(project=self.project, engine="osv",
                                   target="/tmp", status="completed",
                                   findings=[osv_f])
        SecurityRun.objects.create(project=self.project, engine="gitleaks",
                                   target="/tmp", status="completed",
                                   findings=[gl_f])
        fps = [osv_f["fingerprint"], gl_f["fingerprint"]]
        result = sec_services.ignore_findings(self.project, fps, user=self.owner)
        self.assertEqual(result, {"ignored": 2})
        self.assertEqual(set(SecBaseline.objects.get(project=self.project,
                                                     engine="osv").keys), {fps[0]})
        self.assertEqual(set(SecBaseline.objects.get(project=self.project,
                                                     engine="gitleaks").keys), {fps[1]})
        # 查不到归属的指纹归入 manual 基线行
        result2 = sec_services.ignore_findings(self.project, ["deadbeefdeadbeef"],
                                               user=self.owner)
        self.assertEqual(result2, {"ignored": 1})
        self.assertIn("deadbeefdeadbeef",
                      SecBaseline.objects.get(project=self.project,
                                              engine="manual").keys)

    def test_threshold_alert_in_run_note(self):
        findings = [self._osv("package-lock.json", f"4.17.{20 + i}")
                    for i in range(10)]

        def _stub_osv(run, path):
            run.status = "completed"
            run.findings = findings
            run.note = "桩扫描完成"

        with tempfile.TemporaryDirectory() as td, \
                mock.patch("apps.secscan.services._run_osv", side_effect=_stub_osv):
            run = sec_services.run_security_scan(self.project, engine="osv",
                                                 target=td, user=self.owner)
        self.assertEqual(run.status, "completed")
        self.assertIn("阈值告警", run.note)
        self.assertIn("新增高危 10 条（聚合为 1 个缺陷）", run.note)
        self.assertEqual(len(run.defect_codes), 1)
