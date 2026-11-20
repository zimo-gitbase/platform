"""平台直接执行 SUT 自身单元/集成测试（sut-run）：白名单、落库、端点、计划证据。"""
import os
import shutil
import tempfile
import textwrap

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectKnowledge
from apps.projects.standards import build_test_plan
from apps.executions.models import TestLevelRun
from apps.executions import suttests

PYTEST_OK = """
def test_platform_runs_sut():
    assert 1 + 1 == 2
"""

PYTEST_FAIL = """
def test_broken_assertion():
    assert 1 == 2
"""

# 2 条用例：1 通过 1 失败 —— 用来验证 junit_path 解析出的计数与原始输出分开落库
JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="unit-suite">
  <testsuite name="tests.Sut" tests="2" failures="1" errors="0" skipped="0" time="0.30">
    <testcase classname="tests.Sut" name="test_ok" time="0.10"/>
    <testcase classname="tests.Sut" name="test_bad" time="0.20">
      <failure message="assert 1 == 2" type="AssertionError">traceback ...</failure>
    </testcase>
  </testsuite>
</testsuites>"""


def _write(root: str, name: str, body: str) -> str:
    path = os.path.join(root, name)
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(textwrap.dedent(body))
    return path


class SutRunBase(DjangoTestCase):
    """每个用例在临时目录里造一个假 SUT（只有 pytest 用例文件），知识库指向它。"""

    def setUp(self):
        self.user = get_user_model().objects.create_user("sut", password="x")
        self.project = Project.objects.create(name="SUT 项目", key="SUT1", owner=self.user)
        self._dirs: list[str] = []

    def tearDown(self):
        for path in self._dirs:
            shutil.rmtree(path, ignore_errors=True)

    def make_sut(self, files: dict, code_path: bool = True) -> str:
        root = tempfile.mkdtemp(prefix="sut-run-")
        self._dirs.append(root)
        for name, body in files.items():
            _write(root, name, body)
        ProjectKnowledge.objects.filter(project=self.project).delete()   # 保证 latest() 不吃到旧快照
        ProjectKnowledge.objects.create(
            project=self.project, status="ready", sections={},
            sources={"code_path": root if code_path else "", "db_path": ""},
        )
        return root


class SutRunExecuteTest(SutRunBase):
    def test_pass_creates_sut_run(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        out = suttests.run_sut_tests(self.project, "unit", "pytest -q", user=self.user)
        self.assertTrue(out["passed"], out["output"])
        self.assertEqual(out["exit_code"], 0)
        self.assertEqual(out["command"], "pytest -q")
        self.assertIsInstance(out["duration_ms"], int)
        self.assertLessEqual(len(out["output"]), suttests.MAX_OUTPUT)
        run = TestLevelRun.objects.get(id=out["run_id"])
        self.assertEqual(run.source, "sut-run")
        self.assertEqual(run.level, "unit")
        self.assertEqual(run.total, 0)      # 无 junit：不臆造用例数
        self.assertEqual(run.passed, 0)
        self.assertEqual(run.created_by, self.user)
        self.assertEqual(run.report["exit_code"], 0)
        self.assertEqual(run.report["command"], "pytest -q")
        self.assertIn("output", run.report)
        self.assertIn("1 passed", out["output"])

    def test_failing_case_is_not_passed(self):
        self.make_sut({"test_bad.py": PYTEST_FAIL})
        out = suttests.run_sut_tests(self.project, "integration", "pytest -q")
        self.assertFalse(out["passed"])
        self.assertNotEqual(out["exit_code"], 0)
        run = TestLevelRun.objects.get(id=out["run_id"])
        self.assertEqual(run.level, "integration")
        self.assertEqual(run.source, "sut-run")

    def test_junit_path_parsed_into_run(self):
        self.make_sut({"test_ok.py": PYTEST_OK, "reports/junit.xml": JUNIT})
        out = suttests.run_sut_tests(self.project, "unit", "pytest -q",
                                     junit_path="reports/junit.xml")
        self.assertTrue(out["junit_parsed"])
        self.assertEqual(out["total"], 2)
        self.assertFalse(out["passed"])        # JUnit 有失败 → 整体失败
        run = TestLevelRun.objects.get(id=out["run_id"])
        self.assertEqual(run.source, "sut-run")
        self.assertEqual((run.total, run.passed, run.failed), (2, 1, 1))
        self.assertEqual(run.duration_ms, 300)
        self.assertEqual(run.report["case_count"], 2)
        self.assertEqual(run.report["source"], "sut-run")
        self.assertEqual(run.report["exit_code"], 0)
        self.assertTrue(run.report["junit_path"].endswith("junit.xml"))

    def test_missing_junit_falls_back_to_raw_output(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        out = suttests.run_sut_tests(self.project, "unit", "pytest -q", junit_path="nope.xml")
        self.assertFalse(out["junit_parsed"])
        run = TestLevelRun.objects.get(id=out["run_id"])
        self.assertEqual(run.total, 0)
        self.assertIn("exit_code", run.report)

    def test_metachar_command_rejected(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        for bad in ("pytest; rm -rf /", "pytest | tee x", "pytest && rm -rf /",
                    "pytest > out.txt", "pytest $(whoami)", "pytest `id`"):
            with self.assertRaises(ValueError, msg=bad) as ctx:
                suttests.run_sut_tests(self.project, "unit", bad)
            self.assertIn("元字符", str(ctx.exception))
        self.assertEqual(TestLevelRun.objects.count(), 0)

    def test_command_not_in_whitelist_rejected(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "unit", "bash -c pytest")
        self.assertIn("不在允许列表", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "unit", "curl http://127.0.0.1")
        self.assertIn("不在允许列表", str(ctx.exception))

    def test_empty_command_rejected(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        with self.assertRaises(ValueError):
            suttests.run_sut_tests(self.project, "unit", "   ")

    def test_unknown_level_rejected(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "system", "pytest -q")
        self.assertIn("未知测试级别", str(ctx.exception))

    def test_timeout_normalization(self):
        self.assertEqual(suttests.DEFAULT_TIMEOUT, 600)
        self.assertEqual(suttests.normalize_timeout(None), 600)
        self.assertEqual(suttests.normalize_timeout(30), 30)
        self.assertEqual(suttests.normalize_timeout(5000), 900)   # 上限 900
        with self.assertRaises(ValueError):
            suttests.normalize_timeout("abc")
        with self.assertRaises(ValueError):
            suttests.normalize_timeout(0)


class SutRunPreconditionTest(SutRunBase):
    def test_empty_code_path_raises(self):
        self.make_sut({"test_ok.py": PYTEST_OK}, code_path=False)
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "unit", "pytest -q")
        self.assertIn("未配置代码路径", str(ctx.exception))
        self.assertEqual(TestLevelRun.objects.count(), 0)

    def test_no_knowledge_snapshot_raises(self):
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "unit", "pytest -q")
        self.assertIn("未配置代码路径", str(ctx.exception))

    def test_code_path_not_a_dir_raises(self):
        missing = os.path.join(tempfile.mkdtemp(prefix="sut-gone-"), "nope")
        self._dirs.append(os.path.dirname(missing))
        ProjectKnowledge.objects.create(project=self.project, status="ready", sections={},
                                       sources={"code_path": missing, "db_path": ""})
        with self.assertRaises(ValueError) as ctx:
            suttests.run_sut_tests(self.project, "unit", "pytest -q")
        self.assertIn("代码路径不存在", str(ctx.exception))


class SutRunPlanEvidenceTest(SutRunBase):
    def test_plan_evidence_uses_sut_command(self):
        self.make_sut({"test_ok.py": PYTEST_OK, "junit.xml": JUNIT})
        out = suttests.run_sut_tests(self.project, "unit", "pytest -q", junit_path="junit.xml")
        self.assertEqual(out["passed_cases"], 1)
        plan = build_test_plan(self.project)
        unit = [lv for lv in plan["levels"] if lv["level"] == "单元测试"][0]
        self.assertTrue(unit["covered"])
        self.assertEqual(unit["evidence"], "平台执行命令 pytest -q，1 条通过")
        self.assertIn("平台执行命令 pytest -q", plan["markdown"])

    def test_junit_evidence_text_unchanged(self):
        from apps.executions.testlevels import import_report
        import_report(self.project, "unit", JUNIT)
        plan = build_test_plan(self.project)
        unit = [lv for lv in plan["levels"] if lv["level"] == "单元测试"][0]
        self.assertEqual(unit["evidence"], "导入 2 条 JUnit，通过 1/失败 1")


class SutRunEndpointTest(SutRunBase):
    def _run_url(self, project=None):
        return f"/api/projects/{(project or self.project).id}/test-levels/run"

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_post_run_returns_200(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        r = Client().post(self._run_url(),
                          data={"level": "unit", "command": "pytest -q"},
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertEqual(body["status"], "passed")
        self.assertEqual(body["exit_code"], 0)
        self.assertEqual(body["level"], "unit")
        self.assertEqual(body["command"], "pytest -q")
        self.assertIn("duration_ms", body)
        self.assertIn("output", body)
        self.assertTrue(TestLevelRun.objects.filter(id=body["run_id"], source="sut-run").exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_post_failure_returns_200_failed_status(self):
        self.make_sut({"test_bad.py": PYTEST_FAIL})
        r = Client().post(self._run_url(),
                          data={"level": "integration", "command": "pytest -q"},
                          content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["status"], "failed")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_post_without_code_path_400(self):
        r = Client().post(self._run_url(),
                          data={"level": "unit", "command": "pytest -q"},
                          content_type="application/json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("未配置代码路径", r.json()["error"])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_post_illegal_command_400(self):
        self.make_sut({"test_ok.py": PYTEST_OK})
        c = Client()
        cases = [
            {"level": "unit", "command": "pytest; rm -rf /"},
            {"level": "unit", "command": "bash -c pytest"},
            {"level": "smoke", "command": "pytest -q"},
            {"level": "unit"},
            {"level": "unit", "command": 123},
            {"level": "unit", "command": "pytest -q", "junit_path": 5},
            {"level": "unit", "command": "pytest -q", "timeout": "abc"},
        ]
        for payload in cases:
            r = c.post(self._run_url(), data=payload, content_type="application/json")
            self.assertEqual(r.status_code, 400, f"{payload} -> {r.status_code} {r.content}")
        self.assertEqual(TestLevelRun.objects.count(), 0)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_get_not_allowed_405(self):
        r = Client().get(self._run_url())
        self.assertEqual(r.status_code, 405, r.content)
