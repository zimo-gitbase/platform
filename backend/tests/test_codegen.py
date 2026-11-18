from django.test import SimpleTestCase
from apps.codegen.services import generate_api_test_code, generate_ui_po_code, generate_ui_test_code, generate_app_test_code

class CodegenTemplateTest(SimpleTestCase):
    def test_generate_api_code_contains_trace_and_assert(self):
        code = generate_api_test_code(case_code="TC-201", title="登录成功", method="POST",
                                      path="/api/login", requirement_code="REQ-102")
        assert "REQ-102" in code and "TC-201" in code
        assert "requests.request" in code and "assert response.status_code == 200" in code
        compile(code, "<generated>", "exec")

    def test_generate_po_code(self):
        code = generate_ui_po_code(page_name="Login", elements=[{"name": "btn_login", "locator": "#login"}])
        assert "class LoginPage" in code and "btn_login" in code
        compile(code, "<generated>", "exec")


    def test_generate_ui_full_code(self):
        code = generate_ui_test_code(case_code="TC-301", title="登录页打开", page_name="Login",
                                     elements=[{"name": "btn_login", "locator": "#login"}],
                                     requirement_code="REQ-102")
        assert "class LoginPage" in code and "sync_playwright" in code
        assert "importorskip" in code and "REQ-102" in code
        compile(code, "<generated>", "exec")


class ExecutionSkipTest(SimpleTestCase):
    def test_ui_code_skips_cleanly_without_playwright(self):
        # 用 PYTHONPATH 遮蔽模块来模拟「未安装 playwright」，与真实环境是否安装无关
        import os, tempfile
        from unittest import mock
        from apps.executions.services import run_code_content
        code = generate_ui_test_code(case_code="TC-301", title="登录页打开", page_name="Login",
                                     elements=[], requirement_code="")
        with tempfile.TemporaryDirectory() as blocker:
            pkg = os.path.join(blocker, "playwright")
            os.makedirs(pkg)
            with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
                f.write("# 空包：遮蔽真实 playwright，使 playwright.sync_api 缺失 -> importorskip 跳过\n")
            env = {"PYTHONPATH": blocker + os.pathsep + os.environ.get("PYTHONPATH", "")}
            with mock.patch.dict(os.environ, env):
                outcome = run_code_content(code, base_url="http://127.0.0.1:9/")
        assert outcome["passed"] is True and outcome["skipped"] is True


    def test_generate_app_code(self):
        code = generate_app_test_code(case_code="TC-401", title="App启动", requirement_code="REQ-201")
        assert "appium" in code and "APPIUM_SERVER" in code and "REQ-201" in code
        compile(code, "<generated>", "exec")
