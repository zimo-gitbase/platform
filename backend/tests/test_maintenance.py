"""运维接口：备份/列表/清理预览。"""
import tempfile
from pathlib import Path

from django.test import TestCase as DjangoTestCase, Client, override_settings


class MaintenanceTest(DjangoTestCase):
    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_backup_and_prune_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.settings(PLATFORM_BACKUP_DIR=Path(tmp)):
                c = Client()
                r = c.get("/api/maintenance")
                self.assertEqual(r.status_code, 200, r.content)
                self.assertIn("backups", r.json())
                r = c.post("/api/maintenance", data='{"action":"backup","keep":3}',
                           content_type="application/json")
                # 测试库是内存库：明确 409，而不是假成功
                self.assertEqual(r.status_code, 409, r.content)
                self.assertIn("备份失败", r.json()["error"])
                r = c.post("/api/maintenance", data='{"action":"prune","days":30}',
                           content_type="application/json")
                self.assertEqual(r.status_code, 200)
                self.assertTrue(r.json()["dry_run"])

    def test_backup_creates_checksum_and_media_and_schedule(self):
        from io import StringIO
        from django.core.management import call_command
        from apps.core.management.commands.backup import backup_sqlite
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_db = tmp_path / "source.sqlite3"
            fake_db.write_bytes(b"sqlite3-dummy-bytes")
            fake_media = tmp_path / "media" / "evidence"
            fake_media.mkdir(parents=True)
            (fake_media / "shot.png").write_bytes(b"PNGDATA")
            backup_dir = tmp_path / "backups"
            with self.settings(MEDIA_ROOT=tmp_path / "media", PLATFORM_BACKUP_DIR=backup_dir):
                res = backup_sqlite(str(fake_db), backup_dir, keep=3, include_media=True, checksum=True)
                self.assertTrue(Path(res["path"]).exists())
                self.assertTrue(Path(res["checksum_path"]).exists())
                self.assertEqual(len(res["sha256"]), 64)
                self.assertTrue(Path(res["media_backup"]).exists())
                out = StringIO()
                call_command("backup", "--schedule", stdout=out)
                self.assertIn("python manage.py backup --media --checksum", out.getvalue())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_missed_run_audit_and_endpoint(self):
        from datetime import timedelta
        from io import StringIO
        from django.core.management import call_command
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from apps.projects.models import Project
        from apps.executions.models import TestPlan, SchedulerHeartbeat
        from apps.core.models import AuditLog

        user = get_user_model().objects.create_user("sched_u", password="x")
        project = Project.objects.create(name="调度漏跑测试", key="MISSED", owner=user)
        plan = TestPlan.objects.create(
            project=project,
            name="每小时回归",
            snapshot={"cases": []},
            schedule_enabled=True,
            schedule_type="interval",
            interval_hours=1,
            next_run_at=timezone.now() - timedelta(hours=4),
        )
        call_command("run_due_plans", stdout=StringIO())
        self.assertTrue(
            AuditLog.objects.filter(action="missed_run", object_type="TestPlan", object_id=str(plan.id)).exists()
        )
        hb = SchedulerHeartbeat.objects.get(id=1)
        self.assertGreaterEqual(hb.missed_run_count, 1)

        c = Client()
        r = c.get("/api/scheduler/missed-runs")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertGreaterEqual(len(body["missed_runs"]), 1)
        self.assertEqual(body["missed_runs"][0]["plan_id"], plan.id)
