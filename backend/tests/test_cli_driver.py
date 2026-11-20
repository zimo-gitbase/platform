"""CLI 执行驱动（platform:cli）：白名单、元字符拦截、超时、证据与 run-platform 路由。

安全边界验证：命令不经 shell（argv 直传），首命令白名单可用 EXECUTOR_CLI_ALLOW 扩展，
cwd 只取项目知识库 code_path 或临时目录。全部用例不依赖网络。
"""
import json
import os
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from apps.executions.drivers import CLIDriver, driver_for, status
from apps.projects.models import Project, ProjectKnowledge
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion


def _mock_case(project=None):
    case = mock.Mock()
    case.project = project
    return case


class CLIBaseTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.override = override_settings(MEDIA_ROOT=self.media.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.driver = CLIDriver()
        self.case = _mock_case()


class CLIDriverContractTest(CLIBaseTest):
    def test_available_on_local_host(self):
        self.assertEqual(self.driver.available(), (True, ""))
        row = {r["platform"]: r for r in status()}["cli"]
        self.assertTrue(row["available"])
        self.assertEqual(row["engine"], "cli-shlex")

    def test_missing_command_rejected(self):
        out = self.driver.run(self.case, {}, 0)
        self.assertFalse(out["passed"])
        self.assertEqual(out["exit_code"], 2)
        self.assertIn("command", out["output"])

    def test_echo_success_records_evidence(self):
        out = self.driver.run(self.case, {"command": "echo hello-cli",
                                          "expect_stdout": "hello-cli"}, 11)
        self.assertTrue(out["passed"], out["output"])
        self.assertEqual(out["exit_code"], 0)
        self.assertEqual(out["engine"], "cli-shlex")
        ev = out["evidence"]
        self.assertEqual(ev["stdout"].strip(), "hello-cli")
        self.assertEqual(ev["exit_code"], 0)
        self.assertTrue(ev["expect_ok"])
        self.assertFalse(ev["timed_out"])
        self.assertTrue(os.path.isfile(ev["log_path"]))
        with open(ev["log_path"], encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["exit_code"], 0)

    def test_expect_stdout_mismatch_fails(self):
        out = self.driver.run(self.case, {"command": "echo nope", "expect_stdout": "wanted"}, 0)
        self.assertFalse(out["passed"])
        self.assertEqual(out["exit_code"], 0)   # 命令本身成功，断言失败要能被区分
        self.assertFalse(out["evidence"]["expect_ok"])
        self.assertIn("未匹配", out["output"])


class CLIDriverSecurityTest(CLIBaseTest):
    def test_non_allowlisted_command_rejected(self):
        out = self.driver.run(self.case, {"command": "rm -rf /tmp/cli-driver-never"}, 0)
        self.assertFalse(out["passed"])
        self.assertEqual(out["exit_code"], 126)
        self.assertTrue(out["evidence"]["denied"])
        self.assertIn("白名单", out["output"])

    def test_command_path_rejected(self):
        out = self.driver.run(self.case, {"command": "/bin/ls"}, 0)
        self.assertFalse(out["passed"])
        self.assertEqual(out["exit_code"], 126)
        self.assertIn("路径", out["output"])

    def test_shell_metachar_rejected(self):
        for command in ("echo hi && rm -rf /", "ls | wc", "echo hi > /tmp/x",
                        "echo $HOME", "echo `id`", "ls; pwd"):
            out = self.driver.run(self.case, {"command": command}, 0)
            self.assertFalse(out["passed"], command)
            self.assertEqual(out["exit_code"], 126, command)
            self.assertIn("元字符", out["output"], command)

    def test_allowlist_extension_via_env(self):
        denied = self.driver.run(self.case, {"command": "true"}, 0)
        self.assertFalse(denied["passed"])
        self.assertEqual(denied["exit_code"], 126)
        with mock.patch.dict(os.environ, {"EXECUTOR_CLI_ALLOW": "true,whoami"}):
            allowed = self.driver.run(self.case, {"command": "true"}, 0)
        self.assertTrue(allowed["passed"], allowed["output"])
        self.assertIn("true", allowed["evidence"]["argv"])


class CLIDriverExecutionTest(CLIBaseTest):
    def test_nonzero_exit_is_failure(self):
        out = self.driver.run(self.case, {"command": "ls /no-such-dir-cli-driver"}, 0)
        self.assertFalse(out["passed"])
        self.assertNotEqual(out["exit_code"], 0)
        self.assertTrue(out["evidence"]["stderr"])

    def test_timeout_kills_and_reports(self):
        out = self.driver.run(self.case, {"command": "sleep 1", "timeout": 0.2}, 0)
        self.assertFalse(out["passed"])
        self.assertEqual(out["exit_code"], 124)
        self.assertTrue(out["evidence"]["timed_out"])
        self.assertLess(out["evidence"]["duration_ms"], 900)
        self.assertIn("超时", out["output"])

    def test_cwd_uses_tempdir_and_ignores_config_cwd(self):
        out = self.driver.run(self.case, {"command": "echo cwd", "cwd": "/"}, 0)
        ev = out["evidence"]
        self.assertEqual(ev["cwd_source"], "tempdir")
        self.assertNotEqual(ev["cwd"], "/")
        self.assertTrue(ev["cwd_removed"])
        self.assertFalse(os.path.exists(ev["cwd"]))


class CLIKnowledgeCwdTest(CLIBaseTest):
    def test_cwd_from_knowledge_code_path(self):
        user = get_user_model().objects.create_user("cli-cwd", password="x")
        project = Project.objects.create(name="CLI 项目", key="CLICWD", owner=user)
        code_dir = os.path.join(self.tmp.name, "repo")
        os.makedirs(code_dir)
        ProjectKnowledge.objects.create(project=project, version=1,
                                        sources={"code_path": code_dir})
        out = self.driver.run(_mock_case(project), {"command": "pwd"}, 0)
        self.assertTrue(out["passed"], out["output"])
        self.assertEqual(out["evidence"]["cwd"], os.path.abspath(code_dir))
        self.assertEqual(out["evidence"]["cwd_source"], "knowledge.code_path")
        self.assertFalse(out["evidence"]["cwd_removed"])


class CLIRoutingTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("cli-route", password="x")
        self.project = Project.objects.create(name="CLI 路由项目", key="CLIR", owner=self.user)

    def test_driver_registered_for_cli(self):
        self.assertIsInstance(driver_for("cli"), CLIDriver)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_run_platform_routes_to_cli(self):
        case = CaseModel.objects.create(project=self.project, code="TC-CLI-1",
                                        title="CLI · echo · 通过", kind="api",
                                        current_version=1, tags=["platform:cli"])
        TestCaseVersion.objects.create(
            testcase=case, version_no=1, steps=[],
            test_data={"platform_run": {"command": "echo cli-routed",
                                        "expect_stdout": "cli-routed"}})
        resp = Client().post(f"/api/testcases/{case.id}/run-platform",
                             data=json.dumps({}), content_type="application/json")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertEqual(data["status"], "passed", data)
        self.assertEqual(data["engine"], "cli-shlex")
        self.assertEqual(data["platform"], "cli")
        self.assertIn("cli-routed", data["output"])
