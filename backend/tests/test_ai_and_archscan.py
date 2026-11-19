"""通用架构分析 + AI 动作 + 失败归因的单测（不依赖真实大模型与网络）。"""
import json
import os
import tempfile

from django.test import TestCase

from apps.projects import archscan
from apps.core import ai_actions
from apps.executions import attribution


FLASK = '''
from flask import Flask
app = Flask(__name__)

@app.get("/api/users/<int:uid>")
def get_user(uid): ...
'''

FASTAPI = '''
from fastapi import APIRouter
router = APIRouter()

@router.post("/api/orders")
def create_order(): ...
'''

DJANGO = '''
from django.urls import path
urlpatterns = [path("api/health/", views.health)]
'''

EXPRESS = '''
const express = require('express')
const app = express()
app.get('/api/items/:id', (req, res) => res.json({}))
router.post('/api/items', handler)
'''

NEST = '''
import { Controller, Get, Post } from '@nestjs/common';

@Controller('users')
export class UsersController {
  @Get(':id')
  findOne() {}
  @Post()
  create() {}
}
'''

SPRING = '''
@RestController
@RequestMapping("/api/v1")
public class UserController {
  @GetMapping("/users/{id}")
  public User get() { return null; }
  @PostMapping("/users")
  public User create() { return null; }
}
'''

GIN = '''
r := gin.Default()
r.GET("/api/ping", ping)
r.POST("/api/login", login)
'''

LARAVEL = '''
Route::get('/api/products', [ProductController::class, 'index']);
Route::post('/api/products', [ProductController::class, 'store']);
'''

RAILS = '''
Rails.application.routes.draw do
  get '/api/songs', to: 'songs#index'
  post '/api/songs', to: 'songs#create'
end
'''

CSHARP = '''
[ApiController]
[Route("api/[controller]")]
public class ValuesController {
  [HttpGet("{id}")]
  public string Get(int id) => "";
}
'''

RUST = '''
#[get("/api/health")]
async fn health() -> impl Responder { "ok" }
'''

NODE_HTTP = '''
if (u.pathname === '/__health') { return }
if (req.method === 'POST' && u.pathname === '/api/parse') { return }
'''


class ArchScanTest(TestCase):
    def test_python_frameworks(self):
        cases = [(FLASK, "Flask", "GET", "/api/users/{uid}"),
                 (FASTAPI, "FastAPI", "POST", "/api/orders"),
                 (DJANGO, "Django", "GET", "/api/health/")]
        for src, fw, method, path in cases:
            eps = archscan.scan_text(src, "app.py")
            hit = [(e.method, e.path) for e in eps if e.framework == fw]
            self.assertIn((method, path), hit, f"{fw} 未识别出 {method} {path}: {hit}")

    def test_node_frameworks(self):
        eps = archscan.scan_text(EXPRESS, "server.js")
        got = {(e.method, e.path) for e in eps}
        self.assertIn(("GET", "/api/items/{id}"), got)
        self.assertIn(("POST", "/api/items"), got)

    def test_nest_class_prefix(self):
        eps = archscan.scan_text(NEST, "users.controller.ts")
        got = {(e.method, e.path) for e in eps}
        self.assertIn(("GET", "/users/{id}"), got)
        self.assertIn(("POST", "/users"), got)

    def test_spring_class_prefix(self):
        eps = archscan.scan_text(SPRING, "UserController.java")
        got = {(e.method, e.path) for e in eps}
        self.assertIn(("GET", "/api/v1/users/{id}"), got)
        self.assertIn(("POST", "/api/v1/users"), got)

    def test_go_php_ruby_csharp_rust(self):
        checks = [(GIN, "go", "POST", "/api/login"), (LARAVEL, "php", "GET", "/api/products"),
                  (RAILS, "ruby", "GET", "/api/songs"), (CSHARP, "cs", "GET", "/api/{controller}/{id}"),
                  (RUST, "rs", "GET", "/api/health")]
        exts = {"go": "main.go", "php": "routes.php", "ruby": "routes.rb", "cs": "Values.cs", "rs": "main.rs"}
        for src, lang, method, path in checks:
            eps = archscan.scan_text(src, exts[lang])
            got = {(e.method, e.path) for e in eps}
            self.assertIn((method, path), got, f"{lang} 未识别：{got}")

    def test_native_node_route_is_any(self):
        eps = archscan.scan_text(NODE_HTTP, "server.mjs")
        got = {(e.method, e.path) for e in eps}
        self.assertIn(("ANY", "/__health"), got)
        self.assertIn(("POST", "/api/parse"), got)

    def test_scan_directory(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "src"))
            with open(os.path.join(root, "src", "app.py"), "w") as fh:
                fh.write(FLASK)
            with open(os.path.join(root, "src", "server.js"), "w") as fh:
                fh.write(EXPRESS)
            os.makedirs(os.path.join(root, "node_modules"))
            with open(os.path.join(root, "node_modules", "x.js"), "w") as fh:
                fh.write(EXPRESS)
            result = archscan.scan_path(root)
            self.assertGreaterEqual(len(result["endpoints"]), 3)
            self.assertEqual(result["files_scanned"], 2)  # node_modules 被跳过
            self.assertIn("Flask", result["frameworks"])

    def test_normalize_path_variants(self):
        self.assertEqual(archscan.normalize_path("/api/:id"), "/api/{id}")
        self.assertEqual(archscan.normalize_path("<int:pk>/detail"), "/{pk}/detail")
        self.assertEqual(archscan.normalize_path("^api/v1/$"), "/api/v1/")
        self.assertEqual(archscan.normalize_path("api/x/"), "/api/x/")


class AttributionTest(TestCase):
    def test_environment(self):
        att = attribution.classify({"passed": False, "output": "ConnectionRefusedError: [Errno 61]"})
        self.assertEqual(att["category"], "environment")

    def test_contract(self):
        att = attribution.classify({"passed": False, "output": "expected 200 but got 404"})
        self.assertEqual(att["category"], "contract")

    def test_data_auth(self):
        att = attribution.classify({"passed": False, "output": "AssertionError: 401"})
        self.assertEqual(att["category"], "data")

    def test_product(self):
        att = attribution.classify({"passed": False, "output": "AssertionError: 500"})
        self.assertEqual(att["category"], "product")


class AiActionsTest(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from apps.projects.models import Project
        from apps.requirements_mgmt.models import Requirement, RequirementVersion
        from apps.testcases.models import TestCase
        from apps.defects.models import Defect
        self.user = get_user_model().objects.create_user("ai-user", password="x")
        self.project = Project.objects.create(name="AI 项目", key="AIP", owner=self.user)
        self.req = Requirement.objects.create(project=self.project, code="REQ-001",
                                              title="登录", current_version=1, status="active")
        RequirementVersion.objects.create(requirement=self.req, version_no=1, content="用户可用账号密码登录",
                                          source="manual")
        self.case = TestCase.objects.create(project=self.project, code="TC-001", title="登录用例",
                                            kind="api", current_version=1, status="active")
        self.defect = Defect.objects.create(project=self.project, code="BUG-001", title="登录失败",
                                            severity="major", status="new", current_version=1)

    def _mock_llm(self, payload):
        from apps.core import llm
        original = llm.chat_json
        llm.chat_json = lambda *a, **k: payload
        self.addCleanup(setattr, llm, "chat_json", original)

    def test_generate_cases_llm(self):
        self._mock_llm({"cases": [
            {"title": "正常登录", "kind": "api", "priority": "P0",
             "steps": [{"action": "POST /login", "expected": "200"}]},
            {"title": "错误密码", "kind": "api", "priority": "P1",
             "steps": [{"action": "POST /login 错密码", "expected": "401"}]},
        ]})
        out = ai_actions.generate_cases_for_requirement(self.req, create=True, user=self.user)
        self.assertEqual(out["source"], "llm")
        self.assertEqual(out["count"], 2)
        self.assertEqual(self.req.case_links.count(), 2)

    def test_generate_cases_fallback(self):
        self._mock_llm(None)
        out = ai_actions.generate_cases_for_requirement(self.req, create=True, user=self.user)
        self.assertEqual(out["source"], "rule")
        self.assertGreaterEqual(out["count"], 4)

    def test_ai_cases_use_project_knowledge(self):
        from apps.projects.models import DiscoveredApi
        from apps.projects import knowledge
        DiscoveredApi.objects.create(project=self.project, method="POST", path="/api/login",
                                     summary="登录", source="openapi", fingerprint="k" * 32)
        knowledge.build(self.project)
        captured = {}
        from apps.core import llm
        original = llm.chat_json
        def fake(system, user, timeout=120):
            captured["user"] = user
            return {"cases": [{"title": "登录 · 正常登录 · 返回 token", "kind": "api", "priority": "P0",
                               "steps": [{"action": "POST /api/login", "expected": "200 且返回 token"}]}]}
        llm.chat_json = fake
        self.addCleanup(setattr, llm, "chat_json", original)
        out = ai_actions.generate_cases_for_requirement(self.req, create=True, user=self.user)
        self.assertEqual(out["source"], "llm")
        self.assertIn("项目知识库", captured["user"])
        self.assertIn("/api/login", captured["user"])
        self.assertTrue(out["knowledge_refs"])
        version = self.req.case_links.first().testcase.versions.first()
        self.assertIn("knowledge_refs", version.test_data)

    def test_triage_caches_result(self):
        self._mock_llm({"severity": "critical", "priority": "P0", "category": "product",
                        "root_cause": "空值未校验", "impact": "登录", "reproduce": "curl",
                        "fix_plan": ["加校验"], "patch": ""})
        tri = ai_actions.triage_defect(self.defect)
        self.assertEqual(tri["severity"], "critical")
        self.defect.refresh_from_db()
        self.assertEqual(self.defect.ai_triage["priority"], "P0")

    def test_triage_fallback(self):
        self._mock_llm(None)
        tri = ai_actions.triage_defect(self.defect)
        self.assertEqual(tri["source"], "rule")
        self.assertEqual(tri["priority"], "P1")

    def test_coverage_plan_fallback(self):
        self._mock_llm(None)
        out = ai_actions.coverage_plan(self.project, limit=3)
        self.assertEqual(out["source"], "rule")
        self.assertEqual(out["uncovered"], 1)
        self.assertEqual(len(out["plan"]), 1)
