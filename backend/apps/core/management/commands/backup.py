"""数据库备份 + 保留策略：python manage.py backup [--keep 7] [--dry-run]。"""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def backup_sqlite(src: str, dest_dir: Path, keep: int = 7, dry_run: bool = False) -> dict:
    src_path = Path(src)
    if not src_path.exists():
        raise CommandError(f"数据库文件不存在：{src}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = f"platform-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
    dest = dest_dir / name
    if not dry_run:
        shutil.copy2(src_path, dest)
    backups = sorted(dest_dir.glob("platform-*.sqlite3"))
    expired = backups[:-keep] if keep > 0 else []
    if not dry_run:
        for old in expired:
            old.unlink(missing_ok=True)
    return {"path": str(dest), "size": src_path.stat().st_size,
            "expired": [p.name for p in expired], "dry_run": dry_run}


class Command(BaseCommand):
    help = "备份数据库并按保留份数清理旧备份"

    def add_arguments(self, parser):
        parser.add_argument("--keep", type=int, default=7, help="保留最近几份（默认 7）")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        db = settings.DATABASES["default"]
        dest_dir = Path(getattr(settings, "PLATFORM_BACKUP_DIR", Path(settings.BASE_DIR) / "backups"))
        keep = int(options["keep"])
        if db["ENGINE"].endswith("sqlite3"):
            out = backup_sqlite(db["NAME"], dest_dir, keep=keep, dry_run=options["dry_run"])
            self.stdout.write(f"备份：{out['path']}（{out['size']} bytes）"
                              + (f"；清理 {len(out['expired'])} 份" if out["expired"] else ""))
            return
        if options["dry_run"]:
            self.stdout.write("dry-run：将执行 pg_dump/mysqldump")
            return
        tool = "pg_dump" if "postgres" in db["ENGINE"] else "mysqldump"
        if shutil.which(tool) is None:
            raise CommandError(f"未找到 {tool}，无法备份 {db['ENGINE']}")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"platform-{time.strftime('%Y%m%d-%H%M%S')}.sql"
        with open(dest, "wb") as fh:
            proc = subprocess.run([tool, db["NAME"]], stdout=fh, stderr=subprocess.PIPE)
        if proc.returncode != 0:
            raise CommandError(f"{tool} 失败：{proc.stderr[:300]}")
        self.stdout.write(f"备份：{dest}")
