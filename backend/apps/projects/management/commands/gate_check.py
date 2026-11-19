"""定时门禁：对项目跑一次门禁，block/review 时写 ReleaseDecision 并返回非零退出码。"""
from django.core.management.base import BaseCommand

from apps.projects.models import Project
from apps.projects.loop import gate
from apps.projects.models import ReleaseDecision


class Command(BaseCommand):
    help = "运行发布门禁（可用于 cron/CI）"

    def add_arguments(self, parser):
        parser.add_argument("--project", required=True, help="项目 key")
        parser.add_argument("--min-coverage", type=float, default=0.8)

    def handle(self, *args, **opts):
        project = Project.objects.filter(key=opts["project"]).first()
        if not project:
            self.stderr.write(f"项目不存在：{opts['project']}")
            return
        out = gate(project, min_coverage=opts["min_coverage"])
        ReleaseDecision.objects.create(project=project, verdict=out["verdict"],
                                       reasons=out["blockers"] + out["warnings"],
                                       evidence=out["evidence"], summary="", source="rule")
        self.stdout.write(f"gate: {'PASS' if out['passed'] else 'FAIL'} verdict={out['verdict']} "
                          f"coverage={out['coverage']['rate']:.2%}")
        if out["blockers"]:
            self.stdout.write("blockers: " + "；".join(out["blockers"]))
