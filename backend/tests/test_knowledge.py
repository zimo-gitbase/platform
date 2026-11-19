"""项目知识库（阶段 1）：构建、检索、schema 提取、接口。"""
import json
import os
import tempfile

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, DiscoveredApi
from apps.projects import knowledge
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.traceability.models import RequirementCaseLink, CaseDefectLink
from apps.defects.models import Defect


class KnowledgeBuildTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("kb", password="x")
        self.project = Project.objects.create(name="知识项目", key="KB", owner=self.user)
        self.req = Requirement.objects.create(project=self.project, code="REQ-001", title="登录",
                                              current_version=1, status="active")
        RequirementVersion.objects.create(requirement=self.req, version_no=1,
                                          content="用户可用账号密码登录", source="manual")
        self.case = CaseModel.objects.create(project=self.project, code="TC-001", title="登录 · 正常流程 · 成功",
                                            kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=self.case, version_no=1,
                                       steps=[{"action": "登录", "expected": "成功"}])
        RequirementCaseLink.objects.create(requirement=self.req, requirement_version=1,
                                           testcase=self.case, testcase_version=1)
        self.defect = Defect.objects.create(project=self.project, code="BUG-001", title="登录失败",
                                            severity="major", status="new", current_version=1)
        CaseDefectLink.objects.create(testcase=self.case, testcase_version=1, defect=self.defect)
        DiscoveredApi.objects.create(project=self.project, method="POST", path="/api/login",
                                     summary="登录", source="openapi", fingerprint="f" * 32,
                                     request_params={"parameters": [{"name": "username", "in": "body"}],
                                                     "body": {"required": ["username"]}})

    def test_build_sections_and_stats(self):
        snap = knowledge.build(self.project, code_path="")
        self.assertEqual(snap.status, "ready")
        self.assertEqual(snap.version, 1)
        self.assertEqual(snap.stats["requirements"], 1)
        self.assertEqual(snap.stats["apis"], 1)
        self.assertEqual(snap.stats["testcases"], 1)
        sec = snap.sections
        self.assertTrue(sec["requirements"][0]["covered"])
        self.assertEqual(sec["requirements"][0]["case_count"], 1)
        self.assertEqual(sec["apis"][0]["required"], ["username"])
        self.assertEqual(sec["history"]["defects"]["total"], 1)

    def test_rebuild_increments_version(self):
        knowledge.build(self.project)
        snap2 = knowledge.build(self.project)
        self.assertEqual(snap2.version, 2)
        self.assertEqual(knowledge.latest(self.project).version, 2)

    def test_search(self):
        snap = knowledge.build(self.project)
        hits = knowledge.search(snap, "登录")
        self.assertTrue(hits)
        self.assertTrue(any("requirements" in h["path"] or "history" in h["path"] for h in hits))
        self.assertEqual(knowledge.search(snap, ""), [])

    def test_extract_data_model_from_code(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "schema.prisma"), "w") as fh:
                fh.write('model User {\n  id Int @id\n  email String\n}\n')
            os.makedirs(os.path.join(root, "migrations"))
            with open(os.path.join(root, "migrations", "001.sql"), "w") as fh:
                fh.write("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount NUMERIC, user_id BIGINT);\n"
                         "create table if not exists public.profiles (id uuid primary key, email text);\n")
            with open(os.path.join(root, "models.py"), "w") as fh:
                fh.write("class Song(models.Model):\n    title = models.CharField(max_length=100)\n")
            tables = knowledge.extract_data_model(root)
        names = {t["name"] for t in tables}
        self.assertIn("User", names)
        self.assertIn("orders", names)
        self.assertIn("public.profiles", names)
        self.assertIn("Song", names)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_incremental_no_change_keeps_version(self):
        first = knowledge.build(self.project)
        again = knowledge.build(self.project, incremental=True)
        self.assertEqual(again.version, first.version)
        self.assertIn("checked_at", again.sources)

    def test_incremental_rebuilds_changed_section(self):
        first = knowledge.build(self.project)
        RequirementVersion.objects.create(requirement=self.req, version_no=2,
                                          content="登录改为手机号+验证码", source="manual")
        self.req.current_version = 2
        self.req.save(update_fields=["current_version", "updated_at"])
        second = knowledge.build(self.project, incremental=True)
        self.assertEqual(second.version, first.version + 1)
        self.assertIn("登录改为手机号+验证码", second.sections["requirements"][0]["content"])
        self.assertTrue(second.sources.get("incremental"))

    def test_content_edit_marks_stale(self):
        knowledge.build(self.project)
        RequirementVersion.objects.create(requirement=self.req, version_no=2,
                                          content="内容改了但条数没变", source="manual")
        self.req.current_version = 2
        self.req.save(update_fields=["current_version", "updated_at"])
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.get(f"/api/projects/{self.project.id}/knowledge")
        self.assertTrue(r.json()["stale"])
        self.assertIn("requirements", r.json()["stale_keys"])

    def test_retrieve_returns_related_facts(self):
        knowledge.build(self.project)
        text, refs = knowledge.retrieve(self.project, "登录 账号")
        self.assertIn("项目知识库", text)
        self.assertTrue(any(r.startswith("api:") for r in refs))
        self.assertTrue(any(r.startswith("case:") for r in refs))
        empty_text, empty_refs = knowledge.retrieve(self.project, "")
        self.assertEqual((empty_text, empty_refs), ("", []))

    def test_retrieve_falls_back_to_project_tables(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.sqlite3")
            con = sqlite3.connect(path)
            con.execute("create table users (id integer primary key, email text)")
            con.commit(); con.close()
            knowledge.build(self.project, db_path=f"sqlite:///{path}")
        text, refs = knowledge.retrieve(self.project, "登录")
        self.assertIn("项目数据表概览", text)
        self.assertTrue(any(r == "table:users" for r in refs))

    def test_build_from_sqlite_dsn(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.sqlite3")
            con = sqlite3.connect(path)
            con.execute("create table users (id integer primary key, email text)")
            con.commit(); con.close()
            snap = knowledge.build(self.project, db_path=f"sqlite:///{path}")
        self.assertEqual(snap.sections["data_model"][0]["name"], "users")
        self.assertEqual(snap.sources["schema_from"], "sqlite")

    def test_stale_flag_after_changes(self):
        knowledge.build(self.project)
        Requirement.objects.create(project=self.project, code="REQ-002", title="新需求",
                                   current_version=1, status="active")
        client = Client()
        with self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.get(f"/api/projects/{self.project.id}/knowledge")
        self.assertTrue(r.json()["stale"])
        self.assertIn("requirements", r.json()["stale_keys"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_rebuild_rejects_bad_paths(self):
        client = Client()
        r = client.post(f"/api/projects/{self.project.id}/knowledge/rebuild",
                        data=json.dumps({"code_path": "/no/such/dir"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)
        r = client.post(f"/api/projects/{self.project.id}/knowledge/rebuild",
                        data=json.dumps({"db_path": "/no/such.db"}), content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_call_graph_python_and_node(self):
        with tempfile.TemporaryDirectory() as root:
            open(os.path.join(root, "models.py"), "w").write(
                "class Order(models.Model):\n    amount = models.IntegerField()\n")
            open(os.path.join(root, "views.py"), "w").write(
                "from .models import Order\n\n"
                "def create_order(req):\n    return Order.objects.create(amount=1)\n\n"
                "def order_view(req):\n    return create_order(req)\n")
            tables = knowledge.extract_data_model(root)
            graph = knowledge.extract_call_graph(
                root, [{"method": "POST", "path": "/orders", "location": "views.py:7"}], tables)
            chain = graph["chains"][0]
            self.assertEqual(chain["handler"], "order_view")
            self.assertIn("create_order", chain["calls"])
            self.assertIn("Order", chain["tables"])

            open(os.path.join(root, "server.js"), "w").write(
                "app.get('/api/users', listUsers)\n"
                "function listUsers(req,res){ return db.query('select * from users') }\n")
            graph = knowledge.extract_call_graph(
                root, [{"method": "GET", "path": "/api/users", "location": "server.js:1"}], tables)
            self.assertEqual(graph["chains"][0]["handler"], "listUsers")
            self.assertIn("users", graph["chains"][0]["tables"])

    def test_ensure_fresh_updates_stale_snapshot(self):
        first = knowledge.build(self.project)
        CaseModel.objects.create(project=self.project, code="TC-999", title="新用例",
                                     kind="api", current_version=1, status="active")
        from apps.projects.models import ProjectKnowledge as KModel
        snap = KModel.objects.get(id=first.id)
        snap.created_at = snap.created_at - __import__("datetime").timedelta(seconds=3600)
        snap.save(update_fields=["created_at"])
        fresh = knowledge.ensure_fresh(self.project, max_age_seconds=10)
        self.assertGreater(fresh.version, first.version)

    def test_assistant_declares_incomplete_knowledge(self):
        knowledge.build(self.project)   # 无 code/db：数据模型为空
        from apps.core import assistant
        context, _ = assistant.build_context(self.project)
        self.assertIn("知识完整性", context)
        self.assertIn("数据模型为空", context)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api_generation_uses_knowledge(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.sqlite3")
            con = sqlite3.connect(path)
            con.execute("create table users (id integer primary key, email text)")
            con.commit(); con.close()
            knowledge.build(self.project, db_path=f"sqlite:///{path}")
        client = Client()
        api = DiscoveredApi.objects.first()   # /api/login
        r = client.post(f"/api/projects/{self.project.id}/discover/generate-cases",
                        data=json.dumps({"api_ids": [api.id], "auto_code": False}),
                        content_type="application/json")
        self.assertEqual(r.status_code, 201)
        case = CaseModel.objects.get(id=r.json()["created"][0]["case_id"])
        version = case.versions.first()
        self.assertTrue((version.test_data or {}).get("knowledge_refs"))

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api_endpoints(self):
        client = Client()
        r = client.get(f"/api/projects/{self.project.id}/knowledge")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "empty")
        r = client.post(f"/api/projects/{self.project.id}/knowledge/rebuild",
                        data=json.dumps({}), content_type="application/json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["stats"]["requirements"], 1)
        r = client.get(f"/api/projects/{self.project.id}/knowledge?full=1")
        self.assertEqual(r.json()["sections"]["apis"][0]["path"], "/api/login")
        r = client.get(f"/api/projects/{self.project.id}/knowledge/search?q=登录")
        self.assertGreaterEqual(len(r.json()["hits"]), 1)
        r = client.get(f"/api/projects/{self.project.id}/knowledge/versions")
        self.assertEqual(len(r.json()["versions"]), 1)
