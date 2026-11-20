"""TaskCheck 基础路由：redis_len / 未知 kind / 到期调度 / 缺陷去重。

（GraphQL/WebSocket/Kafka lag 的路由在 tests/test_protocols_extra.py。）
"""
import socket
import threading
import time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.defects.models import Defect
from apps.executions import taskcheck
from apps.projects.models import Project, TaskCheck


def _serve_redis(reply: bytes):
    box = {}

    def serve():
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        box["port"] = srv.getsockname()[1]
        conn, _ = srv.accept()
        try:
            conn.recv(4096)
            conn.sendall(reply)
        finally:
            conn.close()
            srv.close()

    threading.Thread(target=serve, daemon=True).start()
    for _ in range(100):
        if "port" in box:
            break
        time.sleep(0.01)
    return box["port"]


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TaskCheckBase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("tc", password="x")
        self.project = Project.objects.create(name="断言项目", key="TC", owner=self.user)

    def _check(self, kind="redis_len", config=None, name="检查", **extra):
        return TaskCheck.objects.create(project=self.project, name=name, kind=kind,
                                        config=config or {}, **extra)


class RedisLenTest(TaskCheckBase):
    def test_pass_and_fail(self):
        port = _serve_redis(b":3\r\n")
        res = taskcheck.run_check(self._check(config={"port": port, "queue": "celery", "max": 5}))
        self.assertEqual(res["status"], "pass")
        self.assertFalse(Defect.objects.exists())

        port = _serve_redis(b":9\r\n")
        res = taskcheck.run_check(self._check(config={"port": port, "queue": "celery", "max": 5}))
        self.assertEqual(res["status"], "fail")
        self.assertEqual(Defect.objects.count(), 1)

    def test_unreachable_is_error(self):
        res = taskcheck.run_check(self._check(config={"port": _closed_port(), "queue": "q", "max": 5}))
        self.assertEqual(res["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_unknown_kind_is_error(self):
        check = self._check(kind="redis_len")
        check.kind = "no_such_kind"
        check.save(update_fields=["kind"])
        res = taskcheck.run_check(check)
        self.assertEqual(res["status"], "error")
        self.assertIn("未知检查类型", res["result"]["error"])


class RunDueTest(TaskCheckBase):
    def test_skips_recent_runs_due(self):
        recent = self._check(name="刚跑过", last_run_at=timezone.now())
        due = self._check(name="该跑了")
        port = _serve_redis(b":1\r\n")
        due.config = {"port": port, "queue": "q", "max": 5}
        due.save(update_fields=["config"])

        out = taskcheck.run_due_task_checks()
        self.assertEqual([row["name"] for row in out], ["该跑了"])
        recent.refresh_from_db()
        self.assertEqual(recent.last_status, "")
        due.refresh_from_db()
        self.assertEqual(due.last_status, "pass")

    def test_defect_not_duplicated(self):
        port = _serve_redis(b":9\r\n")
        check = self._check(config={"port": port, "queue": "q", "max": 4})
        taskcheck.run_check(check)
        port2 = _serve_redis(b":9\r\n")
        check.config = {"port": port2, "queue": "q", "max": 4}
        check.save(update_fields=["config"])
        taskcheck.run_check(check)
        self.assertEqual(Defect.objects.count(), 1)
