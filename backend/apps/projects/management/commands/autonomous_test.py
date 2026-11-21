"""端到端全自动自主测试 CLI 命令。

一键启动项目自主测试闭环：
自省感知与建模 -> 缺陷学习反哺 -> 用例与代码补全 -> 自主执行 -> 自动归因 -> 门禁裁决与主管简报。

用法：
  python manage.py autonomous_test --project-id 2 [--code-dir <dir>] [--base-url <url>]
"""
from django.core.management.base import BaseCommand
from apps.projects.models import Project
from apps.projects.autonomous import run_autonomous_cycle


class Command(BaseCommand):
    help = "执行项目端到端自主测试循环（对齐概念图纸 L3 自主测试目标）"

    def add_arguments(self, parser):
        parser.add_argument("--project-id", type=int, default=2, help="项目 ID（默认 2）")
        parser.add_argument("--code-dir", type=str, default="", help="被测源码目录（用于架构与接口扫描）")
        parser.add_argument("--base-url", type=str, default="", help="被测服务基地址")
        parser.add_argument("--no-code", action="store_true", help="禁用自动化代码生成")
        parser.add_argument("--max-defensive-cases", type=int, default=5, help="最多合成的缺陷防御用例数")

    def handle(self, *args, **options):
        project_id = options.get("project_id")
        project = Project.objects.filter(id=project_id).first()
        if not project:
            self.stderr.write(f"未找到项目 ID: {project_id}")
            return

        code_dir = options.get("code_dir")
        base_url = options.get("base_url")
        auto_code = not options.get("no_code")
        max_cases = options.get("max_defensive_cases", 5)

        self.stdout.write(f"🚀 开始对项目 [{project.name}] (ID: {project.id}) 启动全自主测试巡检...")

        try:
            res = run_autonomous_cycle(
                project=project,
                code_dir=code_dir,
                base_url=base_url,
                auto_code=auto_code,
                max_defensive_cases=max_cases
            )
        except Exception as exc:
            self.stderr.write(f"自主测试巡检失败: {exc}")
            import traceback
            traceback.print_exc()
            return

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write(self.style.SUCCESS(f"✅ 自主测试闭环完成！PipelineRun ID: #{res['pipeline_run_id']}"))
        self.stdout.write(f"裁决结论: {res['verdict'].upper()}")
        if res['verdict_reasons']:
            self.stdout.write(f"决策原因: {'; '.join(res['verdict_reasons'])}")
        self.stdout.write("=" * 60)
        self.stdout.write("\n" + res["brief"])
