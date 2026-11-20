"""门禁调度 + 任务/队列断言。"""
import json
import os
import socket
import sqlite3
import tempfile
import threading
from datetime import timedelta

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.projects.models import Project, TaskCheck, ReleaseDecision
from apps.projects import gatesched
from apps.executions import taskcheck
from apps.defects.models import Defect


class GateScheduleTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("gs", password="x")
        self.project = Project.objects.create(name="门禁项目", key="GATE", owner=self.user)

    def test_due_and_run(self):
        self.project.gate_enabled = True
        self.project.gate_interval_hours = 24
        self.project.last_gate_at = timezone.now() - timedelta(hours=25)
        self.project.save()
        out = gatesched.run_due_gates()
        self.assertEqual(out[0]["project"], "GATE")
        self.assertEqual(ReleaseDecision.objects.filter(project=self.project, source="scheduled").count(), 1)
        self.assertEqual(ReleaseDecision.objects.filter(project=self.project).count(), 1)
        self.project.refresh_from_db()
        out2 = gatesched.run_due_gates()
        self.assertEqual(out2, [])

    def test_not_due(self):
        self.project.gate_enabled = True
        self.project.last_gate_at = timezone.now()
        self.project.save()
        self.assertEqual(gatesched.due_projects(), [])

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_config_api(self):
        client = Client()
        r = client.post(f"/api/projects/{self.project.id}/gate-schedule",
                        data=json.dumps({"enabled": True, "interval_hours": 6, "min_coverage": 0.9}),
                        content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.project.refresh_from_db()
        self.assertTrue(self.project.gate_enabled)
        self.assertEqual(self.project.gate_interval_hours, 6)
        self.assertAlmostEqual(self.project.gate_min_coverage, 0.9)

    def test_command_continues_when_plans_fail(self):
        self.project.gate_enabled = True
        self.project.last_gate_at = None
        self.project.save()
        from unittest import mock
        from django.core.management import call_command
        from io import StringIO
        from apps.executions.models import SchedulerHeartbeat
        with mock.patch("apps.executions.management.commands.run_due_plans.run_due_plans",
                        side_effect=RuntimeError("db down")):
            call_command("run_due_plans", stdout=StringIO())
        self.assertTrue(ReleaseDecision.objects.filter(project=self.project).exists())
        hb = SchedulerHeartbeat.objects.get(id=1)
        self.assertIn("db down", hb.last_error)

    def test_command_runs_due_gates(self):
        self.project.gate_enabled = True
        self.project.last_gate_at = None
        self.project.save()
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command("run_due_plans", stdout=out)
        self.assertIn("gate GATE", out.getvalue())
        self.assertTrue(ReleaseDecision.objects.filter(project=self.project).exists())


class TaskCheckTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tc", password="x")
        self.project = Project.objects.create(name="任务项目", key="TASK", owner=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "sut.sqlite3")
        con = sqlite3.connect(self.db)
        con.execute("create table jobs (id integer primary key, status text)")
        con.commit(); con.close()
        self.project.db_url = f"sqlite:///{self.db}"
        self.project.save()

    def _check(self, **kw):
        return TaskCheck.objects.create(project=self.project, name=kw.pop("name", "积压检查"),
                                        kind=kw.pop("kind", "sql_absent"),
                                        config=kw.pop("config", {"sql": "select * from jobs where status='pending'"}),
                                        **kw)

    def test_sql_absent_pass(self):
        check = self._check()
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "pass")
        check.refresh_from_db()
        self.assertEqual(check.last_status, "pass")

    def test_sql_absent_fail_creates_defect_once(self):
        con = sqlite3.connect(self.db)
        con.execute("insert into jobs (status) values ('pending')")
        con.commit(); con.close()
        check = self._check()
        taskcheck.run_check(check)
        taskcheck.run_check(check)
        self.assertEqual(Defect.objects.filter(project=self.project, title="任务断言失败：积压检查").count(), 1)
        check.refresh_from_db()
        self.assertEqual(check.last_status, "fail")

    def test_sql_write_rejected(self):
        check = self._check(config={"sql": "delete from jobs"})
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_redis_len_with_fake_server(self):
        port_box = {}

        def serve():
            srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0)); srv.listen(1)
            port_box["port"] = srv.getsockname()[1]
            conn, _ = srv.accept()
            conn.recv(4096)
            conn.sendall(b":7\r\n")
            conn.close(); srv.close()

        t = threading.Thread(target=serve, daemon=True); t.start()
        import time
        for _ in range(20):
            if "port" in port_box: break
            time.sleep(0.01)
        check = TaskCheck.objects.create(project=self.project, name="队列积压", kind="redis_len",
                                         config={"host": "127.0.0.1", "port": port_box["port"],
                                                 "queue": "jobs", "max": 5})
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "fail")
        self.assertEqual(out["result"]["length"], 7)

    def test_redis_unreachable_is_error_not_defect(self):
        check = TaskCheck.objects.create(project=self.project, name="队列不可达", kind="redis_len",
                                         config={"host": "127.0.0.1", "port": 1, "queue": "jobs", "max": 5})
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "error")
        self.assertFalse(Defect.objects.exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api_crud_and_run(self):
        client = Client()
        r = client.post(f"/api/projects/{self.project.id}/task-checks",
                        data=json.dumps({"name": "API 检查", "kind": "sql_absent",
                                         "config": {"sql": "select * from jobs"}}),
                        content_type="application/json")
        self.assertEqual(r.status_code, 201)
        cid = r.json()["id"]
        r = client.post(f"/api/task-checks/{cid}/run", data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "pass")
        r = client.get(f"/api/projects/{self.project.id}/task-checks")
        self.assertEqual(len(r.json()["checks"]), 1)
