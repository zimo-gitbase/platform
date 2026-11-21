"""对抗性输入（第四批）：调度/任务检查/趋势/日志断言。"""
import json
from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model
from apps.projects.models import Project


class BadInput4Test(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("adv4", password="x")
        self.project = Project.objects.create(name="对抗4", key="ADV4", owner=self.user)

    def post(self, url, body):
        return Client().post(url, data=json.dumps(body), content_type="application/json")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_gate_schedule_bad_interval(self):
        r = self.post(f"/api/projects/{self.project.id}/gate-schedule", {"interval_hours": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_task_check_bad_interval_and_config(self):
        r = self.post(f"/api/projects/{self.project.id}/task-checks",
                      {"name": "c", "kind": "redis_len", "interval_minutes": "abc",
                       "config": {"queue": "q"}})
        self.assertEqual(r.status_code, 400, r.content)
        r = self.post(f"/api/projects/{self.project.id}/task-checks",
                      {"name": "c", "kind": "redis_len", "config": "not-a-dict"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_trend_bad_days(self):
        r = Client().get(f"/api/projects/{self.project.id}/trend?days=abc")
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_log_check_bad_patterns(self):
        r = self.post(f"/api/projects/{self.project.id}/log-check", {"path": "/tmp/x", "patterns": "abc"})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_limit_days_coverage_bounds(self):
        r = Client().get(f"/api/projects/{self.project.id}/risk-ranking?limit=abc")
        self.assertEqual(r.status_code, 400)
        r = Client().get(f"/api/projects/{self.project.id}/trend?days=99999")
        self.assertEqual(r.status_code, 200)
        r = Client().get(f"/api/projects/{self.project.id}/gate?min_coverage=2")
        self.assertEqual(r.status_code, 400)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_log_check_blocks_arbitrary_file(self):
        r = self.post(f"/api/projects/{self.project.id}/log-check",
                      {"path": "/etc/passwd", "patterns": [".*"]})
        self.assertEqual(r.status_code, 400, r.content)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_log_check_allows_configured_dir(self):
        import os, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "app.log"; p.write_text("INFO ok\n", encoding="utf-8")
            os.environ["PLATFORM_LOG_DIRS"] = tmp
            try:
                r = self.post(f"/api/projects/{self.project.id}/log-check",
                              {"path": str(p), "patterns": ["INFO"]})
                self.assertEqual(r.status_code, 200, r.content)
            finally:
                os.environ.pop("PLATFORM_LOG_DIRS", None)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_assistant_tool_bad_args(self):
        r = self.post(f"/api/projects/{self.project.id}/assistant/tool",
                      {"tool": "risk_ranking", "args": "abc"})
        self.assertEqual(r.status_code, 400, r.content)
        r = self.post(f"/api/projects/{self.project.id}/assistant/tool",
                      {"tool": "risk_ranking", "args": {"limit": "abc"}})
        self.assertEqual(r.status_code, 400, r.content)
