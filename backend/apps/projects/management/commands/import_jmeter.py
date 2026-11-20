"""导入 JMeter .jmx：python manage.py import_jmeter --project 2 --file plan.jmx"""
from django.core.management.base import BaseCommand, CommandError

from apps.projects import discovery
from apps.projects.models import DiscoveredApi, Project


class Command(BaseCommand):
    help = "导入 JMeter JMX 中的 HTTP 采样器为接口"

    def add_arguments(self, parser):
        parser.add_argument("--project", type=int, required=True)
        parser.add_argument("--file", required=True)

    def handle(self, *args, **options):
        try:
            project = Project.objects.get(id=options["project"])
        except Project.DoesNotExist:
            raise CommandError(f"项目不存在：{options['project']}")
        try:
            text = open(options["file"], encoding="utf-8", errors="replace").read()
        except OSError as exc:
            raise CommandError(f"读取失败：{exc}")
        try:
            rows = discovery.parse_jmx(text)
        except ValueError as exc:
            raise CommandError(str(exc))
        saved = 0
        for row in rows:
            DiscoveredApi.objects.update_or_create(
                project=project, fingerprint=discovery._fp(row["method"], row["path"]),
                defaults={"method": row["method"], "path": row["path"],
                          "summary": row["summary"], "source": "manual"})
            saved += 1
        self.stdout.write(f"导入 {saved} 个接口（项目 {project.key}）")
