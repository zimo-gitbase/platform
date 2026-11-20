"""生成器平台接线：Pad 视口注入 + axe 可访问性 spec。

覆盖：
- tags 含 platform:pad -> 生成的 TS spec 注入 test.use({ viewport ... isMobile/hasTouch })
  且标题/注释注明 Pad；
- tags 含 a11y / test-type:a11y -> 生成 axe 可访问性断言（AxeBuilder.analyze + violations 为空），
  依赖缺失走 test.skip，不假通过；
- 不传 tags -> 两类注入都不出现（其他生成逻辑保持原样）；
- generate_for_testcase 会把用例 tags 透传给生成函数。
"""
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.test import TestCase as DjangoTestCase

from apps.codegen.services import (generate_api_ts_code, generate_for_testcase,
                                   generate_ui_ts_code, wants_a11y, wants_pad)
from apps.projects.models import Project
from apps.testcases.models import TestCase


def _ui(tags=None, **kw):
    return generate_ui_ts_code(case_code="TC-901", title="登录页打开", page_name="Login",
                              elements=[{"name": "btn_login", "locator": "#login"}],
                              requirement_code="REQ-901", tags=tags, **kw)


def _api(tags=None, **kw):
    return generate_api_ts_code(case_code="TC-902", title="健康检查", method="GET",
                                path="/api/health/", requirement_code="REQ-902", tags=tags, **kw)


class TagParseTest(SimpleTestCase):
    def test_pad_tag_variants(self):
        assert wants_pad(["platform:pad"]) is True
        assert wants_pad([{"name": "platform:pad"}]) is True
        assert wants_pad("platform:pad") is True
        assert wants_pad(["a11y"]) is False
        assert wants_pad(None) is False

    def test_a11y_tag_variants(self):
        assert wants_a11y(["a11y"]) is True
        assert wants_a11y(["test-type:a11y"]) is True
        assert wants_a11y(["platform:pad"]) is False
        assert wants_a11y([]) is False


class PadSpecTest(SimpleTestCase):
    def test_ui_pad_spec_injects_viewport(self):
        code = _ui(tags=["platform:pad"])
        assert "test.use({ viewport: { width: 1024, height: 1366 }, isMobile: true, hasTouch: true });" in code
        assert "Pad" in code          # 标题/注释注明 Pad
        assert "[Pad]" in code
        # 原有生成内容不变
        assert "import { test, expect } from '@playwright/test';" in code
        assert "await page.goto(BASE_URL" in code

    def test_api_pad_spec_injects_viewport(self):
        code = _api(tags=["platform:pad"])
        assert "test.use({ viewport: { width: 1024, height: 1366 }, isMobile: true, hasTouch: true });" in code
        assert "Pad" in code
        assert "request.fetch" in code

    def test_no_pad_tag_keeps_plain_spec(self):
        assert "viewport" not in _ui()
        assert "viewport" not in _api()
        assert "[Pad]" not in _ui()


class A11ySpecTest(SimpleTestCase):
    def test_ui_a11y_spec_uses_axe(self):
        code = _ui(tags=["a11y"])
        assert "AxeBuilder" in code
        assert "@axe-core/playwright" in code
        assert "new AxeBuilder({ page }).analyze()" in code
        assert "expect(a11yViolations, a11ySummary(a11yViolations)).toEqual([]);" in code
        # 依赖缺失 -> skip，不假通过
        assert "test.skip(!AxeBuilder" in code
        # violations 摘要随附件输出
        assert "a11y-violations" in code and "JSON.stringify(a11yViolations" in code
        # 原有可见性断言仍在
        assert "toBeVisible()" in code

    def test_api_a11y_spec_uses_axe(self):
        code = _api(tags=["test-type:a11y"])
        assert "AxeBuilder" in code and "@axe-core/playwright" in code
        assert "{{ request, page }}" not in code  # Python 侧已渲染，确认夹具含 page
        assert "{ request, page }" in code
        assert "await page.goto(BASE_URL" in code

    def test_a11y_and_pad_together(self):
        code = _ui(tags=["platform:pad", "a11y"])
        assert "test.use({ viewport:" in code
        assert "AxeBuilder" in code
        assert "[Pad]" in code

    def test_no_a11y_tag_keeps_plain_spec(self):
        assert "AxeBuilder" not in _ui()
        assert "AxeBuilder" not in _api()
        assert "axe-core" not in _ui()


class GenerateForTestCaseWiringTest(DjangoTestCase):
    """接线：generate_for_testcase 从 case.tags 读到平台标签。"""

    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="codegen-platform-owner")
        self.project = Project.objects.create(name="生成平台接线", key="CGPL", owner=self.owner)

    def _case(self, code, kind, tags):
        return TestCase.objects.create(project=self.project, code=code, title="Pad 登录页",
                                       kind=kind, tags=tags)

    def _content(self, case):
        artifact = generate_for_testcase(case, method="GET", path="/api/health/",
                                         language="ts", elements=[{"name": "btn", "locator": "#login"}])
        return artifact.versions.get(version_no=artifact.current_version).content

    def test_ui_case_with_pad_tag(self):
        content = self._content(self._case("TC-911", "ui", ["platform:pad"]))
        assert "viewport: { width: 1024, height: 1366 }" in content
        assert "isMobile: true" in content and "hasTouch: true" in content

    def test_api_case_with_a11y_tag(self):
        content = self._content(self._case("TC-912", "api", ["test-type:a11y"]))
        assert "AxeBuilder" in content and "@axe-core/playwright" in content

    def test_case_without_tags(self):
        content = self._content(self._case("TC-913", "ui", []))
        assert "viewport" not in content and "AxeBuilder" not in content
