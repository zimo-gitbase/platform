"""清理过期执行记录与证据：python manage.py prune_runs --days 30 [--dry-run]。"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.executions.models import ExecutionRun


def prune_older_than(days: int, dry_run: bool = False) -> dict:
    cutoff = timezone.now() - timedelta(days=days)
    runs = ExecutionRun.objects.filter(created_at__lt=cutoff)
    ids = list(runs.values_list("id", flat=True))
    evidence_root = Path(getattr(settings, "MEDIA_ROOT", "media")) / "evidence"
    removed_dirs = 0
    for run_id in ids:
        folder = evidence_root / f"run-{run_id}"
        if folder.exists():
            removed_dirs += 1
            if not dry_run:
                import shutil
                shutil.rmtree(folder, ignore_errors=True)
    if not dry_run:
        runs.delete()
    return {"runs": len(ids), "evidence_dirs": removed_dirs, "days": days, "dry_run": dry_run}


class Command(BaseCommand):
    help = "删除过期执行记录与对应证据目录"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        out = prune_older_than(int(options["days"]), dry_run=options["dry_run"])
        self.stdout.write(f"{'将' if out['dry_run'] else '已'}清理执行记录 {out['runs']} 条、"
                          f"证据目录 {out['evidence_dirs']} 个（保留 {out['days']} 天）")
