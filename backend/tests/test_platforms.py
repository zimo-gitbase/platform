"""阶段 2：跨平台识别与用例适配。"""
import json
import os
import tempfile
from unittest import mock

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.projects import knowledge
from apps.projects.platforms import platform_plan, infer_test_type
from apps.requirements_mgmt.models import Requirement, RequirementVersion
from apps.testcases.models import TestCase as CaseModel
from apps.core import ai_actions, llm


class PlatformPlanTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("pf", password="x")
        self.project = Project.objects.create(name="平台项目", key="PF", owner=self.user)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        open(os.path.join(self.tmp.name, "AndroidManifest.xml"), "w").write("<manifest/>")
        open(os.path.join(self.tmp.name, "index.html"), "w").write("<html></html>")
        knowledge.build(self.project, code_path=self.tmp.name)
        self.req = Requirement.objects.create(project=self.project, code="REQ-1",
                                              title="Android 安装后首次启动权限引导", current_version=1)
        RequirementVersion.objects.create(requirement=self.req, version_no=1,
                                          content="Android 首次启动申请通知权限，拒绝后不阻塞播放", source="manual")

    def test_plan_marks_unsupported(self):
        plan = platform_plan(self.project, self.req)
        self.assertIn("android", plan["platforms"])
        self.assertIn("android", plan["unsupported"])
        self.assertIn("web", plan["project_platforms"])

    def test_default_api_when_no_platform(self):
        req = Requirement.objects.create(project=self.project, code="REQ-2", title="订单查询接口",
                                         current_version=1)
        RequirementVersion.objects.create(requirement=req, version_no=1, content="GET /api/orders")
        # 项目有 web/android 平台时按项目兜底，不再默认 api
        plan = platform_plan(self.project, req)
        self.assertTrue(plan["platforms"])

    def test_test_type_inference(self):
        self.assertEqual(infer_test_type("安装后升级"), "安装升级")
        self.assertEqual(infer_test_type("并发压测 1000 QPS"), "性能")
        self.assertEqual(infer_test_type("普通登录"), "功能")

    def test_ai_generation_tags_and_status(self):
        captured = {}
        original = llm.chat_json
        def fake(system, user, timeout=120):
            captured["prompt"] = user
            return {"cases": [{"title": "Android 安装 · 首次启动 · 权限引导正确", "kind": "app",
                               "steps": [{"action": "安装后首次启动", "expected": "弹出通知权限引导"}]}]}
        llm.chat_json = fake
        self.addCleanup(setattr, llm, "chat_json", original)
        out = ai_actions.generate_cases_for_requirement(self.req, create=True, user=self.user)
        self.assertIn("平台与适配", captured["prompt"])
        case = CaseModel.objects.get(id=out["cases"][0]["id"])
        self.assertIn("platform:android", case.tags)
        self.assertIn("平台未适配", case.tags)
        self.assertEqual(case.status, "needs_review")
        version = case.versions.first()
        self.assertEqual((version.test_data or {}).get("unsupported_platforms"), ["android"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_design_summary(self):
        CaseModel.objects.create(project=self.project, code="TC-1", title="A",
                                 kind="app", current_version=1, tags=["platform:android", "类型:功能", "平台未适配"])
        CaseModel.objects.create(project=self.project, code="TC-2", title="B",
                                 kind="api", current_version=1, tags=["platform:web", "类型:安全"])
        r = Client().get(f"/api/projects/{self.project.id}/design-summary")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["by_platform"].get("android"), 1)
        self.assertEqual(data["by_type"].get("安全"), 1)
        self.assertEqual(data["unsupported_platform_cases"], 1)


class ExecutionCapabilityTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("cap", password="x")
        self.project = Project.objects.create(name="能力项目", key="CAP", owner=self.user)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        open(os.path.join(self.tmp.name, "AndroidManifest.xml"), "w").write("<manifest/>")
        open(os.path.join(self.tmp.name, "index.html"), "w").write("<html></html>")
        knowledge.build(self.project, code_path=self.tmp.name)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_unsupported_platform_refuses_run(self):
        case = CaseModel.objects.create(project=self.project, code="TC-9", title="Android 用例",
                                        kind="app", current_version=1, tags=["platform:android"])
        r = Client().post(f"/api/testcases/{case.id}/run", data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 409)
        self.assertIn("平台未适配", r.json()["error"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_capabilities_endpoint(self):
        r = Client().get(f"/api/projects/{self.project.id}/execution-capabilities")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(any(s["platform"] == "web" for s in data["supported"]))
        self.assertTrue(any(u["platform"] == "android" for u in data["unsupported"]))
