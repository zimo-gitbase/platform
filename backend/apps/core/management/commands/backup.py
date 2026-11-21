"""数据库备份 + 保留策略：python manage.py backup [--keep 7] [--dry-run] [--media] [--checksum] [--schedule]。"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _write_sha256(file_path: Path) -> tuple[str, Path]:
    digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    sha_path = Path(f"{file_path}.sha256")
    sha_path.write_text(f"{digest}  {file_path.name}\n", encoding="utf-8")
    return digest, sha_path


def backup_media_evidence(dest_dir: Path, timestamp: str | None = None, dry_run: bool = False) -> str | None:
    media_root = Path(getattr(settings, "MEDIA_ROOT", Path(settings.BASE_DIR) / "media"))
    evidence_dir = media_root / "evidence" if (media_root / "evidence").exists() else media_root
    if not evidence_dir.exists():
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    ts = timestamp or time.strftime("%Y%m%d-%H%M%S")
    tar_path = dest_dir / f"platform-media-{ts}.tar.gz"
    if not dry_run:
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(evidence_dir, arcname=evidence_dir.name)
    return str(tar_path)


def backup_sqlite(
    src: str,
    dest_dir: Path,
    keep: int = 7,
    dry_run: bool = False,
    include_media: bool = False,
    checksum: bool = True,
) -> dict:
    src_path = Path(src)
    if not src_path.exists():
        raise CommandError(f"数据库文件不存在：{src}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"platform-{ts}.sqlite3"
    dest = dest_dir / name
    sha256_hex = ""
    sha_path_str = ""
    if not dry_run:
        shutil.copy2(src_path, dest)
        if checksum:
            sha256_hex, sha_path = _write_sha256(dest)
            sha_path_str = str(sha_path)
    media_backup = backup_media_evidence(dest_dir, timestamp=ts, dry_run=dry_run) if include_media else None
    backups = sorted(dest_dir.glob("platform-*.sqlite3"))
    expired = backups[:-keep] if keep > 0 else []
    if not dry_run:
        for old in expired:
            old.unlink(missing_ok=True)
            Path(f"{old}.sha256").unlink(missing_ok=True)
    return {
        "path": str(dest),
        "size": src_path.stat().st_size,
        "sha256": sha256_hex,
        "checksum_path": sha_path_str,
        "media_backup": media_backup,
        "expired": [p.name for p in expired],
        "dry_run": dry_run,
    }


class Command(BaseCommand):
    help = "备份数据库并按保留份数清理旧备份（支持校验和、媒体证据打包与定时 cron 输出）"

    def add_arguments(self, parser):
        parser.add_argument("--keep", type=int, default=7, help="保留最近几份（默认 7）")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--media", action="store_true", help="同时备份媒体证据目录")
        parser.add_argument("--checksum", action="store_true", default=True, help="生成 SHA-256 校验文件")
        parser.add_argument("--schedule", action="store_true", help="输出定时备份 crontab 配置命令")

    def handle(self, *args, **options):
        if options.get("schedule"):
            base_dir = Path(settings.BASE_DIR)
            cron_line = f"0 3 * * * cd {base_dir} && python manage.py backup --media --checksum --keep {options['keep']}"
            self.stdout.write(cron_line)
            return
        db = settings.DATABASES["default"]
        dest_dir = Path(getattr(settings, "PLATFORM_BACKUP_DIR", Path(settings.BASE_DIR) / "backups"))
        keep = int(options["keep"])
        if db["ENGINE"].endswith("sqlite3"):
            out = backup_sqlite(
                db["NAME"],
                dest_dir,
                keep=keep,
                dry_run=options["dry_run"],
                include_media=bool(options.get("media")),
                checksum=bool(options.get("checksum", True)),
            )
            self.stdout.write(
                f"备份：{out['path']}（{out['size']} bytes）"
                + (f"；SHA256={out['sha256'][:12]}..." if out.get("sha256") else "")
                + (f"；媒体={out['media_backup']}" if out.get("media_backup") else "")
                + (f"；清理 {len(out['expired'])} 份" if out["expired"] else "")
            )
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
