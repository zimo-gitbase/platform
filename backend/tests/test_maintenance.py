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
