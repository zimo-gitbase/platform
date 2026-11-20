"""备份恢复演练：restore_backup 命令的前置备份、完整性校验与回滚。

覆盖：无 --confirm 拒绝、恢复成功且 integrity_check=ok、原目标内容被 .bak 保存、
非 SQLite 拒绝、integrity 失败回滚。
"""
import sqlite3
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.executions.management.commands import restore_backup


def _make_db(path: Path, marker: str) -> Path:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE t (v TEXT)")
        conn.execute("INSERT INTO t (v) VALUES (?)", (marker,))
        conn.commit()
    finally:
        conn.close()
    return path


def _read_marker(path: Path) -> str:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT v FROM t").fetchone()[0]
    finally:
        conn.close()


class RestoreBackupTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = _make_db(self.root / "backup.sqlite3", "source-new")
        self.target = _make_db(self.root / "target.sqlite3", "target-old")

    def _run(self, **kwargs):
        out = StringIO()
        call_command("restore_backup", stdout=out, **kwargs)
        return out.getvalue()

    def test_requires_confirm(self):
        with self.assertRaises(CommandError) as ctx:
            self._run(file=str(self.source), target=str(self.target))
        self.assertIn("--confirm", str(ctx.exception))
        self.assertEqual(_read_marker(self.target), "target-old")
        self.assertEqual(list(self.root.glob("target.sqlite3.bak.*")), [])

    def test_restore_success_keeps_backup(self):
        text = self._run(file=str(self.source), target=str(self.target), confirm=True)
        self.assertEqual(_read_marker(self.target), "source-new")
        self.assertEqual(restore_backup.integrity_check(self.target), "ok")
        self.assertIn("完整性", text)
        self.assertIn("恢复完成", text)

        backups = list(self.root.glob("target.sqlite3.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(_read_marker(backups[0]), "target-old")

    def test_backup_name_has_utc_stamp(self):
        self._run(file=str(self.source), target=str(self.target), confirm=True)
        stamp = next(self.root.glob("target.sqlite3.bak.*")).name.split(".bak.")[1]
        self.assertRegex(stamp, r"^\d{8}T\d{6}Z$")

    def test_rejects_non_sqlite_source(self):
        fake = self.root / "fake-backup.sqlite3"
        fake.write_bytes(b"not a database")
        with self.assertRaises(CommandError) as ctx:
            self._run(file=str(fake), target=str(self.target), confirm=True)
        self.assertIn("SQLite", str(ctx.exception))
        self.assertEqual(_read_marker(self.target), "target-old")

    def test_rejects_non_sqlite_target(self):
        text_file = self.root / "notes.txt"
        text_file.write_text("keep me", encoding="utf-8")
        with self.assertRaises(CommandError):
            self._run(file=str(self.source), target=str(text_file), confirm=True)
        self.assertEqual(text_file.read_text(encoding="utf-8"), "keep me")

    def test_missing_source(self):
        with self.assertRaises(CommandError):
            self._run(file=str(self.root / "nope.sqlite3"), target=str(self.target), confirm=True)

    def test_integrity_failure_rolls_back(self):
        with mock.patch.object(restore_backup, "integrity_check",
                               return_value="*** in database main *** corruption"):
            with self.assertRaises(CommandError) as ctx:
                self._run(file=str(self.source), target=str(self.target), confirm=True)
        self.assertIn("已回滚", str(ctx.exception))
        self.assertEqual(_read_marker(self.target), "target-old")
        self.assertEqual(restore_backup.integrity_check(self.target), "ok")
        self.assertEqual(len(list(self.root.glob("target.sqlite3.bak.*"))), 1)
        self.assertEqual(list(self.root.glob("*.restore-tmp-*")), [])

    def test_restore_into_new_path(self):
        fresh = self.root / "sub" / "fresh.sqlite3"
        self._run(file=str(self.source), target=str(fresh), confirm=True)
        self.assertEqual(_read_marker(fresh), "source-new")
        self.assertEqual(list(self.root.glob("**/*.bak.*")), [])
