"""备份恢复演练：把一份 SQLite 备份恢复到目标路径，带前置备份 + integrity_check + 回滚。

用法::

    python manage.py restore_backup --file backup.sqlite3 --target db.sqlite3 --confirm

安全边界：
- 只接受 SQLite 文件（校验 ``SQLite format 3\\0`` 魔数），其它格式直接拒绝；
- 缺 ``--confirm`` 一律拒绝（危险操作）；
- 覆盖前把 target 复制为 ``<target>.bak.<utc>``（连同 -wal/-shm 一起挪走），
  恢复后跑 ``PRAGMA integrity_check``，不 ok 就回滚并报错；
- 覆盖目标是"非 SQLite 文件"时拒绝，避免误毁无关文件。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

SQLITE_MAGIC = b"SQLite format 3\x00"
SIDECARS = ("-wal", "-shm")


def _utc_stamp(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return stamp.strftime("%Y%m%dT%H%M%SZ")


def _is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
    except OSError:
        return False


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def integrity_check(path: Path) -> str:
    """打开并跑 PRAGMA integrity_check，返回首行结果（正常为 ok）。"""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
    finally:
        conn.close()
    return "; ".join(str(row[0]) for row in rows) if rows else ""


def restore_sqlite_backup(source: str | Path, target: str | Path,
                          now: datetime | None = None) -> dict:
    """执行恢复；成功返回摘要 dict，失败抛 CommandError（已回滚）。"""
    src = Path(source)
    dst = Path(target)

    if not src.exists():
        raise CommandError(f"备份文件不存在：{src}")
    if not src.is_file():
        raise CommandError(f"备份路径不是文件：{src}")
    if not _is_sqlite(src):
        raise CommandError(f"只支持 SQLite 备份文件（未识别到 SQLite 文件头）：{src}")

    if dst.exists():
        if not dst.is_file():
            raise CommandError(f"目标路径不是文件：{dst}")
        if not _is_sqlite(dst):
            raise CommandError(f"目标不是 SQLite 文件，拒绝覆盖（避免误毁）：{dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    stamp = _utc_stamp(now)
    backup = dst.with_name(f"{dst.name}.bak.{stamp}")
    moved_sidecars: list[tuple[Path, Path]] = []
    tmp = dst.with_name(f"{dst.name}.restore-tmp-{os.getpid()}")

    if dst.exists():
        shutil.copy2(dst, backup)
        for suffix in SIDECARS:
            side = dst.with_name(dst.name + suffix)
            if side.exists():
                side_backup = backup.with_name(backup.name + suffix)
                shutil.move(str(side), str(side_backup))
                moved_sidecars.append((side_backup, side))

    def _rollback(reason: str) -> None:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        if backup.exists():
            shutil.copy2(backup, dst)
        elif dst.exists():
            dst.unlink(missing_ok=True)  # 目标原本不存在：删掉写入失败的副本
        for side_backup, side in moved_sidecars:
            if side_backup.exists():
                shutil.move(str(side_backup), str(side))
        raise CommandError(f"恢复失败，已回滚：{reason}")

    try:
        shutil.copy2(src, tmp)
        if _sha256(tmp) != _sha256(src):
            _rollback("临时副本校验和不一致（磁盘写入异常）")
        os.replace(tmp, dst)
    except CommandError:
        raise
    except OSError as exc:
        _rollback(f"复制过程出错：{exc}")

    try:
        check = integrity_check(dst)
    except sqlite3.Error as exc:
        _rollback(f"打开恢复后的数据库失败：{exc}")
        raise  # 不会到达，_rollback 已抛 CommandError

    if check.strip().lower() != "ok":
        _rollback(f"PRAGMA integrity_check 未通过：{check[:300]}")

    return {
        "source": str(src),
        "source_size": src.stat().st_size,
        "source_sha256": _sha256(src),
        "target": str(dst),
        "target_size": dst.stat().st_size,
        "backup": str(backup) if backup.exists() else "",
        "sidecar_backups": [str(path) for path, _ in moved_sidecars],
        "integrity": check,
        "restored_at": stamp,
    }


class Command(BaseCommand):
    help = "从 SQLite 备份恢复数据库（演练/灾难恢复），恢复前自动备份目标并校验完整性"

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="SQLite 备份文件路径")
        parser.add_argument("--target", required=True, help="恢复到的目标 SQLite 路径")
        parser.add_argument("--confirm", action="store_true",
                            help="确认执行（危险操作，必须显式提供）")

    def handle(self, *args, **options):
        if not options.get("confirm"):
            raise CommandError("恢复会覆盖目标数据库，属危险操作；确认后请加 --confirm 重跑")

        out = restore_sqlite_backup(options["file"], options["target"])

        self.stdout.write("恢复摘要")
        self.stdout.write(f"  源备份   : {out['source']}（{out['source_size']} 字节）")
        self.stdout.write(f"  sha256   : {out['source_sha256']}")
        self.stdout.write(f"  目标     : {out['target']}（{out['target_size']} 字节）")
        self.stdout.write(f"  原文件备份: {out['backup'] or '（目标原本不存在，无需备份）'}")
        for path in out["sidecar_backups"]:
            self.stdout.write(f"  WAL 备份 : {path}")
        self.stdout.write(f"  完整性   : {out['integrity']}")
        self.stdout.write(f"  时间戳   : {out['restored_at']}")
        self.stdout.write(self.style.SUCCESS("恢复完成；如需回退，把上面的备份文件复制回目标路径即可。"))
