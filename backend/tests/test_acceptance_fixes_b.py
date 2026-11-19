"""验收 B 组修复（2026-11-19 验收 R62 / 改进 4 / R63）：
- 引擎统一查找 find_engine：含后端 venv/bin，不再只依赖 PATH；
- run_fuzz 子进程启动失败记 error 不留 running 僵尸，未预料异常兜底后重抛；
- cancel_fuzz_run：running → cancelled，终态不变；
- 调度器心跳：run_due_plans 跑完写心跳，status 视图无心跳时 running=false。
"""
import json
import os
import stat
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase as DjangoTestCase
from django.utils import timezone

from apps.core import engines
from apps.core.models import AuditLog
from apps.executions.models import SchedulerHeartbeat
from apps.executions.views import scheduler_status_view
from apps.projects import fuzz
from apps.projects.models import ApiFuzzRun, ApiSpecSnapshot, Project

SPEC = json.dumps({
    "openapi": "3.0.0", "info": {"title": "t", "version": "1"},
    "paths": {"/api/health/": {"get": {"responses": {"200": {"description": "ok"}}}}}})


def _write_executable(path: Path, content: str = "#!/bin/sh\necho hi\n") -> str:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


class FindEngineTest(DjangoTestCase):
    def test_finds_executable_in_backend_venv_bin_outside_path(self):
        """venv/bin 下的可执行文件能被找到，即使它不在 PATH 里。"""
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td) / "backend" / ".venv" / "bin"
            bindir.mkdir(parents=True)
            exe = _write_executable(bindir / "my-engine")
            with mock.patch.object(engines, "_project_root", return_value=Path(td)):
                with mock.patch.dict(os.environ, {"PATH": td}, clear=False):
                    found = engines.find_engine(None, "my-engine", "my-engine")
            self.assertEqual(found, exe)

    def test_env_var_is_authoritative(self):
        """环境变量设置了就以它为准：指到不存在的路径 → 未找到，不回退。"""
        with mock.patch.dict(os.environ, {"SCHEMATHESIS_BIN": "/tmp/definitely-missing-xyz/schemathesis"}):
            self.assertIsNone(fuzz.find_schemathesis())

    def test_env_var_pointing_at_real_executable(self):
        with tempfile.TemporaryDirectory() as td:
            exe = _write_executable(Path(td) / "schemathesis")
            with mock.patch.dict(os.environ, {"SCHEMATHESIS_BIN": exe}):
                self.assertEqual(fuzz.find_schemathesis(), exe)


class RunFuzzErrorTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="accb-owner")
        self.project = Project.objects.create(name="验收B", key="ACCB", owner=self.owner)
        ApiSpecSnapshot.objects.create(project=self.project, version_no=1,
                                       spec_hash="abc", raw_spec=SPEC, endpoints=[])

    def test_missing_binary_returns_error_no_zombie(self):
        """二进制路径不存在：返回 error 而非抛异常，库里不留 running 僵尸。"""
        with mock.patch.object(fuzz, "find_schemathesis",
                               return_value="/tmp/no-such-dir-xyz/schemathesis"):
            run = fuzz.run_fuzz(self.project, base_url="http://127.0.0.1:9000",
                                user=self.owner)
        self.assertEqual(run.status, "error")
        self.assertIn("启动失败", run.note)
        self.assertIn("/tmp/no-such-dir-xyz/schemathesis", run.note)
        self.assertFalse(ApiFuzzRun.objects.filter(status="running").exists())
        self.assertTrue(AuditLog.objects.filter(action="fuzz.run_error",
                                                object_id=str(run.id)).exists())

    def test_unexpected_exception_marks_error_then_reraises(self):
        """未预料的异常：先把僵尸置 error 写 note，再往上抛（视图仍返回 500）。"""
        with mock.patch.object(fuzz, "find_schemathesis", return_value="/bin/true"):
            with mock.patch.object(fuzz.subprocess, "run", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    fuzz.run_fuzz(self.project, base_url="http://127.0.0.1:9000",
                                  user=self.owner)
        run = ApiFuzzRun.objects.get(project=self.project)
        self.assertEqual(run.status, "error")
        self.assertIn("boom", run.note)


class CancelFuzzTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="accb-owner2")
        self.project = Project.objects.create(name="验收B2", key="ACCB2", owner=self.owner)

    def test_cancel_running(self):
        run = ApiFuzzRun.objects.create(project=self.project, base_url="http://127.0.0.1:9000",
                                        status="running")
        out = fuzz.cancel_fuzz_run(run.id, user=self.owner)
        self.assertEqual(out.status, "cancelled")
        self.assertEqual(out.note, "已由用户取消")
        self.assertTrue(AuditLog.objects.filter(action="fuzz.cancelled",
                                                object_id=str(run.id)).exists())

    def test_cancel_terminal_state_unchanged(self):
        run = ApiFuzzRun.objects.create(project=self.project, base_url="http://127.0.0.1:9000",
                                        status="passed")
        out = fuzz.cancel_fuzz_run(run.id, user=self.owner)
        self.assertEqual(out.status, "passed")


class SchedulerHeartbeatTest(DjangoTestCase):
    def test_status_without_heartbeat_is_not_running(self):
        resp = scheduler_status_view(RequestFactory().get("/api/scheduler/status"))
        data = json.loads(resp.content)
        self.assertFalse(data["running"])
        self.assertIsNone(data["last_check_at"])
        self.assertIn("调度器未运行", data["message"])

    def test_run_due_plans_writes_heartbeat_and_status_running(self):
        call_command("run_due_plans")
        hb = SchedulerHeartbeat.objects.get(id=1)
        self.assertLess((timezone.now() - hb.last_check_at).total_seconds(), 60)
        self.assertEqual(hb.last_run_count, 0)
        self.assertEqual(hb.last_error, "")
        resp = scheduler_status_view(RequestFactory().get("/api/scheduler/status"))
        data = json.loads(resp.content)
        self.assertTrue(data["running"])
        self.assertEqual(data["last_run_count"], 0)
        self.assertEqual(data["overdue"], 0)
