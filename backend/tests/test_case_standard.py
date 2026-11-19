"""用例书写规范：标题三段式、步骤/前置条件/优先级强制补齐。"""
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.management import call_command
from io import StringIO

from apps.projects.models import Project
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.testcases.services import create_testcase
from apps.testcases import standard
from apps.traceability.services import trace_for_testcase


class CaseStandardTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("std", password="x")
        self.project = Project.objects.create(name="规范项目", key="STD", owner=self.user)

    def test_compose_and_detect(self):
        title = standard.compose_title("接口 GET /api/lyric", "正常请求", "返回 2xx")
        self.assertTrue(standard.is_compliant_title(title))
        self.assertFalse(standard.is_compliant_title("lyric"))
        self.assertEqual(standard.normalize_title("lyric", "api", subject="接口 GET /api/lyric"),
                         "接口 GET /api/lyric · 正常流程 · 返回 2xx 且响应结构符合契约")

    def test_create_testcase_fills_standard_fields(self):
        case = create_testcase(self.project, "健康检查", kind="api", user=self.user)
        self.assertTrue(standard.is_compliant_title(case.title))
        self.assertEqual(case.title, "健康检查 · 正常流程 · 返回 2xx 且响应结构符合契约")
        version = case.versions.first()
        self.assertTrue(version.preconditions)
        self.assertTrue(version.steps)
        self.assertTrue(version.steps[0]["action"] and version.steps[0]["expected"])
        self.assertIn(case.priority, ("P0", "P1", "P2", "P3"))
        self.assertEqual(case.origin, "manual")
        other = create_testcase(self.project, "接口发现用例 · 正常请求 · 2xx", kind="api", origin="discovery")
        self.assertEqual(other.origin, "discovery")

    def test_compliant_title_is_kept(self):
        title = "同步码 · 输入超长码 · 拒绝绑定并提示长度限制"
        case = create_testcase(self.project, title, kind="api", user=self.user)
        self.assertEqual(case.title, title)

    def test_detail_exposes_spec_fields(self):
        case = create_testcase(self.project, "搜索歌曲", kind="api", user=self.user,
                               steps=[{"action": "GET /api/search?q=x", "expected": "返回列表"}],
                               priority="P1", tags=["冒烟"])
        data = trace_for_testcase(case)
        for key in ("priority", "author", "preconditions", "steps", "tags", "origin"):
            self.assertIn(key, data)
        self.assertEqual(data["priority"], "P1")
        self.assertEqual(data["steps"][0]["action"], "GET /api/search?q=x")

    def test_normalize_command(self):
        case = CaseModel.objects.create(project=self.project, code="TC-900", title="lyric",
                                        kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[], preconditions="")
        out = StringIO()
        call_command("normalize_cases", project="STD", stdout=out)
        self.assertIn("预览模式", out.getvalue())
        case.refresh_from_db()
        self.assertEqual(case.title, "lyric")
        call_command("normalize_cases", project="STD", apply=True, stdout=StringIO())
        case.refresh_from_db()
        self.assertTrue(standard.is_compliant_title(case.title))
        self.assertGreaterEqual(case.current_version, 2)
