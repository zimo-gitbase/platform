"""定时门禁与 CI/CD 质量门禁命令：
- 传入 --project KEY 时：对指定项目跑一次发布门禁，写 ReleaseDecision；
- 未传 --project 时：执行 CI/CD 系统级门禁（django check + migrations check + secrets check + 可选 --project-id）。
"""
from __future__ import annotations

from io import StringIO

from django.core.management import BaseCommand, CommandError, call_command

from apps.projects.loop import gate
from apps.projects.models import Project, ReleaseDecision


def run_gate_checks(strict_secrets: bool = False, project_id: int | None = None) -> dict:
    checks: list[dict] = []
    passed = True

    try:
        call_command("check", stdout=StringIO(), stderr=StringIO())
        checks.append({"name": "django_check", "status": "PASS", "detail": "System check identified no issues"})
    except Exception as exc:  # noqa: BLE001
        passed = False
        checks.append({"name": "django_check", "status": "FAIL", "detail": str(exc)})

    try:
        call_command("makemigrations", "--check", "--dry-run", stdout=StringIO(), stderr=StringIO())
        checks.append({"name": "migrations_check", "status": "PASS", "detail": "No unapplied model changes"})
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        passed = False
        checks.append({"name": "migrations_check", "status": "FAIL", "detail": f"Missing migrations: {exc}"})

    from apps.core.secrets import validate_secrets

    warnings = validate_secrets()
    if warnings and strict_secrets:
        passed = False
        checks.append({"name": "secrets_check", "status": "FAIL", "detail": "; ".join(warnings)})
    else:
        checks.append({
            "name": "secrets_check",
            "status": "PASS" if not warnings else "WARN",
            "detail": "All secrets strong" if not warnings else "; ".join(warnings),
        })

    if project_id is not None:
        project = Project.objects.filter(id=project_id).first()
        if project is None:
            passed = False
            checks.append({"name": "project_release_gate", "status": "FAIL", "detail": f"Project {project_id} not found"})
        else:
            out = gate(project)
            verdict = out.get("verdict", "FAIL")
            if not out.get("passed"):
                passed = False
            checks.append({
                "name": "project_release_gate",
                "status": "PASS" if out.get("passed") else "FAIL",
                "detail": f"Project {project.key} verdict={verdict}",
            })

    return {"passed": passed, "checks": checks}


class Command(BaseCommand):
    help = "运行发布门禁与 CI/CD 质量门禁（可用于 cron/CI）"

    def add_arguments(self, parser):
        parser.add_argument("--project", required=False, default="", help="项目 key（指定时运行项目发布门禁）")
        parser.add_argument("--min-coverage", type=float, default=0.8)
        parser.add_argument("--strict-secrets", action="store_true", help="将弱密钥警告视为门禁失败")
        parser.add_argument("--project-id", type=int, default=None, help="可选：按项目 ID 检查发布门禁")

    def handle(self, *args, **opts):
        project_key = (opts.get("project") or "").strip()
        if project_key:
            project = Project.objects.filter(key=project_key).first()
            if not project:
                self.stderr.write(f"项目不存在：{project_key}")
                return
            out = gate(project, min_coverage=opts["min_coverage"])
            ReleaseDecision.objects.create(
                project=project,
                verdict=out["verdict"],
                reasons=out["blockers"] + out["warnings"],
                evidence=out["evidence"],
                summary="",
                source="rule",
            )
            self.stdout.write(
                f"gate: {'PASS' if out['passed'] else 'FAIL'} verdict={out['verdict']} "
                f"coverage={out['coverage']['rate']:.2%}"
            )
            if out["blockers"]:
                self.stdout.write("blockers: " + "；".join(out["blockers"]))
            return

        result = run_gate_checks(
            strict_secrets=bool(opts.get("strict_secrets")),
            project_id=opts.get("project_id"),
        )
        for item in result["checks"]:
            self.stdout.write(f"[{item['status']}] {item['name']}: {item['detail']}")
        if not result["passed"]:
            raise CommandError("CI/CD gate_check 未通过")
        self.stdout.write("GATE CHECK PASSED")
