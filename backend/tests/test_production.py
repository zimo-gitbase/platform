"""生产化：凭据加密、项目隔离、调度锁、备份/清理、效果基准。"""
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone

from apps.projects.models import Project, ProjectMember
from apps.testcases.models import TestCase, TestCaseVersion
from apps.defects.models import Defect
from apps.traceability.models import CaseDefectLink


class CryptoTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("crypto", password="x")
        self.project = Project.objects.create(name="加密", key="CRY", owner=self.user,
                                              db_url="postgresql://alice:secret@db.local/app")

    def test_db_url_encrypted_at_rest_and_roundtrip(self):
        raw = connection.cursor().execute(
            "select db_url from projects_project where id=%s", [self.project.id]).fetchone()[0]
        self.assertTrue(str(raw).startswith("enc:v1:"))
        self.assertNotIn("secret", str(raw))
        self.project.refresh_from_db()
        self.assertIn("secret@db.local", self.project.db_url)
        from apps.core.crypto import mask
        masked = mask(self.project.db_url)
        self.assertNotIn("secret", masked)
        self.assertIn("***@", masked)
        from apps.executions.dbcheck import dsn_for
        self.assertIn("secret@db.local", dsn_for(self.project))


class IsolationTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("own", password="x")
        self.other = get_user_model().objects.create_user("oth", password="x")
        self.project = Project.objects.create(name="隔离", key="ISO", owner=self.owner)
        ProjectMember.objects.create(project=self.project, user=self.owner, role="owner")
        self.case = TestCase.objects.create(project=self.project, code="TC-ISO", title="隔离用例",
                                            kind="api", current_version=1)
        TestCaseVersion.objects.create(testcase=self.case, version_no=1, steps=[], test_data={})

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_non_member_403_member_200(self):
        c = Client()
        c.force_login(self.other)
        with patch.dict(os.environ, {"PLATFORM_ENFORCE_PROJECT_ISOLATION": "1"}):
            r = c.get(f"/api/testcases/{self.case.id}/")
            self.assertEqual(r.status_code, 403)
            ProjectMember.objects.create(project=self.project, user=self.other, role="tester")
            r = c.get(f"/api/testcases/{self.case.id}/")
            self.assertEqual(r.status_code, 200)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_project_list_filtered(self):
        c = Client()
        c.force_login(self.other)
        with patch.dict(os.environ, {"PLATFORM_ENFORCE_PROJECT_ISOLATION": "1"}):
            ids = [p["id"] for p in c.get("/api/projects/").json()["projects"]]
        self.assertNotIn(self.project.id, ids)


class LockTest(DjangoTestCase):
    def test_acquire_exclusive_and_expiry(self):
        from apps.executions.locks import acquire, release
        from apps.executions.models import SchedulerLock
        self.assertTrue(acquire("scheduler", "a", ttl=60))
        self.assertFalse(acquire("scheduler", "b", ttl=60))
        self.assertTrue(release("scheduler", "a"))
        self.assertTrue(acquire("scheduler", "b", ttl=60))
        SchedulerLock.objects.filter(name="scheduler").update(
            expires_at=timezone.now() - timedelta(seconds=1))
        self.assertTrue(acquire("scheduler", "c", ttl=60))


class BackupPruneTest(DjangoTestCase):
    def test_backup_retention(self):
        from apps.core.management.commands.backup import backup_sqlite
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.sqlite3"
            src.write_bytes(b"sqlite-bytes")
            dest = Path(tmp) / "backups"
            for i in range(3):
                target = dest / f"platform-2026010{i + 1}-000000.sqlite3"
                dest.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"old")
            out = backup_sqlite(str(src), dest, keep=2)
            files = sorted(p.name for p in dest.glob("platform-*.sqlite3"))
            self.assertEqual(len(files), 2)
            self.assertIn(Path(out["path"]).name, files)

    def test_prune_runs(self):
        from apps.executions.management.commands.prune_runs import prune_older_than
        from apps.executions.models import ExecutionRun, TestPlan
        user = get_user_model().objects.create_user("prune", password="x")
        project = Project.objects.create(name="清理", key="PRN", owner=user)
        plan = TestPlan.objects.create(project=project, name="p", snapshot={})
        old = ExecutionRun.objects.create(plan=plan, status="finished")
        new = ExecutionRun.objects.create(plan=plan, status="finished")
        ExecutionRun.objects.filter(id=old.id).update(created_at=timezone.now() - timedelta(days=90))
        out = prune_older_than(30)
        self.assertEqual(out["runs"], 1)
        self.assertFalse(ExecutionRun.objects.filter(id=old.id).exists())
        self.assertTrue(ExecutionRun.objects.filter(id=new.id).exists())


class BenchmarkTest(DjangoTestCase):
    def test_recall_proxy(self):
        from apps.projects.benchmark import historical_defect_recall
        user = get_user_model().objects.create_user("bm", password="x")
        project = Project.objects.create(name="基准", key="BMK", owner=user)
        case = TestCase.objects.create(project=project, code="TC-BM", title="基准用例",
                                       kind="api", current_version=1)
        TestCaseVersion.objects.create(testcase=case, version_no=1, steps=[],
                                       test_data={"data_checks": [{"sql": "select 1", "table": "t"}]})
        good = Defect.objects.create(project=project, code="BUG-BM1", title="执行失败",
                                     severity="critical")
        CaseDefectLink.objects.create(testcase=case, defect=good, testcase_version=1)
        Defect.objects.create(project=project, code="BUG-BM2", title="[安全] 未关联",
                              severity="critical")
        out = historical_defect_recall(project)
        self.assertEqual(out["summary"]["total"], 2)
        self.assertEqual(out["summary"]["with_case"], 1)
        self.assertEqual(out["summary"]["proxy_detected"], 1)
        self.assertEqual(out["summary"]["proxy_recall"], 50.0)
        self.assertEqual(out["gap_total"], 1)
