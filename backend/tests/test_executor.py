"""阶段 3 执行器：数据断言执行、并发幂等探测、失败归因。"""
import json
import os
import sqlite3
import tempfile
from unittest import mock

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project
from apps.testcases.models import TestCase as CaseModel, TestCaseVersion
from apps.executions import dbcheck, concurrency
from apps.executions.models import ExecutionResult


class ExecutorTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("exec", password="x")
        self.project = Project.objects.create(name="执行项目", key="EXE", owner=self.user)

    def _sqlite(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "sut.sqlite3")
        con = sqlite3.connect(path)
        con.execute("create table users (id integer primary key, email text)")
        con.execute("insert into users (email) values ('a@x')")
        con.commit(); con.close()
        self.project.db_url = f"sqlite:///{path}"
        self.project.save(update_fields=["db_url"])
        return path

    def test_sql_guard(self):
        self.assertEqual(dbcheck.validate_sql("select 1;"), "select 1")
        for bad in ("delete from users", "select 1; drop table users", "update users set email='x'"):
            with self.assertRaises(ValueError):
                dbcheck.validate_sql(bad)

    def test_run_checks_pass_and_fail(self):
        self._sqlite()
        checks = [
            {"table": "users", "assert": "至少一行", "sql": "select * from users", "expect_rows_min": 1},
            {"table": "users", "assert": "两行", "sql": "select * from users", "expect_rows_min": 2},
        ]
        out = dbcheck.run_checks(self.project, checks)
        self.assertTrue(out[0]["passed"])
        self.assertFalse(out[1]["passed"])
        self.assertEqual(out[0]["row_count"], 1)

    def test_data_check_failure_marks_run_failed(self):
        self._sqlite()
        case = CaseModel.objects.create(project=self.project, code="TC-001", title="数据 · 落库 · 失败",
                                       kind="api", current_version=1, status="active")
        version = TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[{"action": "x", "expected": "y"}],
                                                test_data={"data_checks": [
                                                    {"table": "users", "assert": "应有两行",
                                                     "sql": "select * from users", "expect_rows_min": 2}]})
        from apps.codegen.models import TestCodeArtifact, CodeVersion
        art = TestCodeArtifact.objects.create(testcase=case, kind="api", language="py", file_path="generated/t.py",
                                          current_version=1, status="fresh")
        CodeVersion.objects.create(artifact=art, version_no=1, content="def test_x(): pass",
                                   based_on_testcase_version=1, source="manual_edit")
        client = Client()
        with mock.patch("apps.executions.services.run_artifact_code",
                        return_value={"passed": True, "output": "ok", "engine": "pytest", "exit_code": 0}), \
             self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.post(f"/api/testcases/{case.id}/run", data=json.dumps({}),
                            content_type="application/json")
        self.assertEqual(r.status_code, 200)
        result = ExecutionResult.objects.get(id=r.json()["result_id"])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.attribution.get("category"), "data")
        self.assertIn("data_checks", result.evidence)

    def test_log_check_failure_marks_run_failed(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.enterContext(mock.patch.dict(os.environ, PLATFORM_LOG_DIRS=tmp.name))
        log_path = os.path.join(tmp.name, "app.log")
        open(log_path, "w").write("ok\nERROR boom\n")
        case = CaseModel.objects.create(project=self.project, code="TC-003", title="日志 · 错误 · 失败",
                                       kind="api", current_version=1, status="active")
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[{"action": "x", "expected": "y"}],
                                       test_data={"log_checks": [{"path": log_path, "patterns": ["ERROR"]}]})
        from apps.codegen.models import TestCodeArtifact, CodeVersion
        art = TestCodeArtifact.objects.create(testcase=case, kind="api", language="py", file_path="g.py",
                                              current_version=1)
        CodeVersion.objects.create(artifact=art, version_no=1, based_on_testcase_version=1,
                                   source="manual_edit", content="x")
        client = Client()
        with mock.patch("apps.executions.services.run_artifact_code",
                        return_value={"passed": True, "output": "ok", "engine": "pytest", "exit_code": 0}), \
             self.settings(PLATFORM_AUTH_REQUIRED=False):
            r = client.post(f"/api/testcases/{case.id}/run", data=json.dumps({}),
                            content_type="application/json")
        result = ExecutionResult.objects.get(id=r.json()["result_id"])
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.attribution.get("category"), "product")
        self.assertIn("log_checks", result.evidence)

    def test_concurrency_signals(self):
        case = CaseModel.objects.create(project=self.project, code="TC-002", title="并发 · 写 · 检测",
                                       kind="api", current_version=1, status="active")
        from apps.codegen.models import TestCodeArtifact, CodeVersion
        art = TestCodeArtifact.objects.create(testcase=case, kind="api", language="py", file_path="g.py", current_version=1)
        CodeVersion.objects.create(artifact=art, version_no=1, based_on_testcase_version=1, content=(
            "base_url='x'\nresp = requests.request('POST', f'{base_url}/api/x')\n"), source="manual_edit")

        class FakeResp:
            def __init__(self, code, text): self.status_code, self.text = code, text
        calls = {"n": 0}
        def fake_request(method, url, timeout=20):
            calls["n"] += 1
            return FakeResp(200, f"result-{calls['n'] % 2}")
        with mock.patch("requests.request", side_effect=fake_request):
            out = concurrency.run_concurrent(case, "http://x", n=4)
        self.assertEqual(out["statuses"], [200])
        self.assertGreater(out["distinct_bodies"], 1)
        self.assertTrue(any("非幂等" in s for s in out["signals"]))


class LogCheckTest(TestCase):
    def test_find_errors_in_tail(self):
        from apps.executions.logcheck import check_log
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "app.log")
        open(path, "w").write("ok\nTypeError: Invalid URL\nok\n")
        out = check_log(path, ["TypeError", "notfound"])
        self.assertEqual(out["results"][0]["count"], 1)
        self.assertIn("Invalid URL", out["results"][0]["hits"][0]["text"])
        self.assertEqual(out["results"][1]["count"], 0)
        with self.assertRaises(ValueError):
            check_log("/no/such.log", ["x"])
