"""Jira 缺陷同步：push / pull / 双向。

用法（在 backend 目录）：

    python manage.py sync_jira --project PLAT                 # push 后 pull
    python manage.py sync_jira --project PLAT --direction push
    python manage.py sync_jira --project PLAT --direction pull --days 14
    python manage.py sync_jira --project PLAT --dry-run       # 只打印，不联网不写库

配置见 docs/jira-sync.md（JIRA_URL / JIRA_EMAIL / JIRA_API_TOKEN / JIRA_PROJECT_KEY）。

安全边界：
- 只碰 --project 指定的本地项目；
- pull 不覆盖本地已 closed / verified 的缺陷；
- 单条失败不中断整批：push 逐条记录错误，pull 逐条跳过并计数；
- --dry-run 不调用 Jira、不写数据库。
"""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.defects.jira import (
    JiraClient,
    JiraConfig,
    JiraConfigError,
    JiraError,
    map_status,
)
from apps.defects.models import Defect, DefectVersion
from apps.projects.models import Project

# 不推：Jira 里已经有一份的不重复建单；已关闭的本地缺陷不再推送。
PUSH_SKIP_STATUS = ("closed",)
# 不拉：本地已经终态的缺陷不被远端状态覆盖。
PULL_PROTECTED_STATUS = ("closed", "verified")


def _latest_version(defect: Defect) -> DefectVersion | None:
    return defect.versions.order_by("-version_no").first()


def _issue_summary(defect: Defect) -> str:
    """Jira summary：缺陷编号 + 标题（Jira 限 255 字符，客户端会截断）。"""
    return f"[{defect.code}] {defect.title}".strip()


def _issue_description(defect: Defect) -> str:
    """Jira 描述：最近一版 DefectVersion 的描述，附上复现步骤与元信息。"""
    version = _latest_version(defect)
    lines = [version.description if version else defect.title]
    steps = list(getattr(version, "reproduce_steps", None) or [])
    if steps:
        lines.append("复现步骤：")
        lines.extend(f"{i}. {step}" for i, step in enumerate(steps, 1))
    lines.append(f"严重程度：{defect.severity}｜本地状态：{defect.status}"
                 f"｜本地编号：{defect.code}（v{defect.current_version}）")
    return "\n".join(lines)


def _push_payload(defect: Defect, config: JiraConfig, issue_type: str | None = None) -> dict:
    return {
        "project": {"key": config.project_key},
        "issuetype": {"name": issue_type or config.issue_type},
        "summary": _issue_summary(defect)[:255],
        "description": _issue_description(defect),
    }


class Command(BaseCommand):
    help = "同步本地缺陷与 Jira（push 建单 / pull 回写状态 / 双向）"

    def add_arguments(self, parser):
        parser.add_argument("--project", required=True,
                            help="本地项目 key（如 PLAT）或数字 id")
        parser.add_argument("--direction", choices=["push", "pull", "both"], default="both",
                            help="push=本地→Jira，pull=Jira→本地，both=先 push 再 pull（默认）")
        parser.add_argument("--dry-run", action="store_true",
                            help="只打印将要做什么，不调用 Jira、不写数据库")
        parser.add_argument("--jql", default=None,
                            help="自定义 JQL（默认 project=KEY AND updated >= -7d）")
        parser.add_argument("--days", type=int, default=7,
                            help="默认 JQL 的回看天数（默认 7）")
        parser.add_argument("--limit", type=int, default=100,
                            help="pull 最多拉取的 issue 数（默认 100）")
        parser.add_argument("--issue-type", default=None,
                            help="覆盖 JIRA_ISSUE_TYPE（默认 Bug）")
        parser.add_argument("--no-snapshot", action="store_true",
                            help="pull 回写状态时不新增 DefectVersion 快照")
        parser.add_argument("--json", action="store_true",
                            help="在标准输出末尾追加一行 JSON 汇总（给 CI/脚本解析）")

    # ---------- 入口 ----------
    def handle(self, *args, **options):
        try:
            config = JiraConfig.from_env()
        except JiraConfigError as exc:
            raise CommandError(str(exc))

        project = self._resolve_project(options["project"])
        direction = options["direction"]
        dry_run = options["dry_run"]
        result = {
            "project": project.key, "direction": direction, "dry_run": dry_run,
            "push": {"candidate": 0, "created": 0, "failed": 0, "planned": 0},
            "pull": {"found": 0, "updated": 0, "unchanged": 0,
                     "skipped": 0, "unknown": 0, "orphan": 0},
            "errors": [],
        }

        self.stdout.write(f"Jira：{config.url}｜项目 {config.project_key}｜类型 {config.issue_type}"
                          + ("｜dry-run（不联网、不写库）" if dry_run else ""))

        client = None if dry_run else JiraClient(config)
        try:
            if direction in ("push", "both"):
                result["push"] = self._push(project, config, client, result["errors"],
                                            dry_run=dry_run,
                                            issue_type=options["issue_type"])
            if direction in ("pull", "both"):
                result["pull"] = self._pull(project, config, client, result["errors"],
                                            dry_run=dry_run,
                                            jql=options["jql"], days=options["days"],
                                            limit=options["limit"],
                                            snapshot=not options["no_snapshot"])
            if direction == "both" and dry_run:
                self.stdout.write("（pull 的 dry-run 预演不查询远端；去掉 --dry-run 查看真实差异）")
        finally:
            if client is not None:
                client.close()

        self._report(result, direction)
        if options.get("json"):
            self.stdout.write(json.dumps(result, ensure_ascii=False))
        return None

    def _resolve_project(self, ref: str) -> Project:
        raw = (ref or "").strip()
        project = Project.objects.filter(key=raw).first()
        if project is None and raw.isdigit():
            project = Project.objects.filter(id=int(raw)).first()
        if project is None:
            raise CommandError(f"项目不存在：{raw}")
        return project

    # ---------- push ----------
    def _push(self, project: Project, config: JiraConfig, client: JiraClient | None,
              errors: list[dict], *, dry_run: bool, issue_type: str | None) -> dict:
        candidates = list(
            Defect.objects.filter(project=project, external_id="")
            .exclude(status__in=PUSH_SKIP_STATUS)
            .order_by("id"))
        stats = {"candidate": len(candidates), "created": 0, "failed": 0, "planned": 0}

        for defect in candidates:
            payload = _push_payload(defect, config, issue_type)
            if dry_run:
                self.stdout.write(f"[dry-run] 将建单 {defect.code}（{defect.status}）："
                                  f"{payload['summary']}")
                self.stdout.write("           fields=" + json.dumps(
                    {k: payload[k] for k in ("project", "issuetype")}, ensure_ascii=False))
                stats["planned"] += 1
                continue
            try:
                key = client.create_issue(
                    summary=payload["summary"],
                    description=_issue_description(defect),
                    issue_type=payload["issuetype"]["name"],
                    project_key=payload["project"]["key"])
            except JiraError as exc:
                stats["failed"] += 1
                errors.append({"direction": "push", "code": defect.code, "error": str(exc)})
                self.stderr.write(f"  ✗ {defect.code} 推送失败：{exc}")
                continue
            Defect.objects.filter(pk=defect.pk).update(
                external_system="jira", external_id=key, updated_at=timezone.now())
            defect.external_system, defect.external_id = "jira", key
            stats["created"] += 1
            self.stdout.write(f"  ✓ {defect.code} → {key}")

        self.stdout.write(f"push：候选 {stats['candidate']}，成功 {stats['created']}，"
                          f"失败 {stats['failed']}，dry-run 计划 {stats['planned']}")
        return stats

    # ---------- pull ----------
    def _pull(self, project: Project, config: JiraConfig, client: JiraClient | None,
              errors: list[dict], *, dry_run: bool, jql: str | None, days: int,
              limit: int, snapshot: bool) -> dict:
        query = jql or f"project={config.project_key} AND updated >= -{max(1, days)}d"
        stats = {"found": 0, "updated": 0, "unchanged": 0,
                 "skipped": 0, "unknown": 0, "orphan": 0}
        if dry_run:
            self.stdout.write(f"[dry-run] 将执行 JQL：{query}（limit={limit}）")
            self.stdout.write(f"[dry-run] 按 external_id 匹配本地缺陷并回写状态"
                              f"{'' if snapshot else '（不写 DefectVersion 快照）'}")
            return stats

        try:
            issues = client.search(query, limit=max(1, limit))
        except JiraError as exc:
            errors.append({"direction": "pull", "error": str(exc)})
            self.stderr.write(f"  ✗ 搜索失败：{exc}")
            self.stdout.write(f"pull：远程 0，更新 0，未变 0，跳过 0，未知状态 0，未关联 0")
            return stats

        stats["found"] = len(issues)
        keys = [str(issue.get("key") or "") for issue in issues if issue.get("key")]
        local = {d.external_id: d for d in Defect.objects.filter(
            project=project, external_id__in=keys).order_by("id")}
        stats["orphan"] = len(set(keys) - set(local))

        for issue in issues:
            key = str(issue.get("key") or "").strip()
            defect = local.get(key)
            if defect is None:
                continue
            jira_status = JiraClient.issue_status(issue)
            mapped = map_status(jira_status)
            if mapped is None:
                stats["unknown"] += 1
                self.stdout.write(f"  ? {defect.code}：无法识别 Jira 状态 {jira_status!r}，保持不变")
                continue
            if defect.status in PULL_PROTECTED_STATUS:
                stats["skipped"] += 1
                self.stdout.write(f"  - {defect.code}：本地已 {defect.status}，不覆盖（Jira {key}={jira_status}）")
                continue
            if mapped == defect.status:
                stats["unchanged"] += 1
                continue
            self._apply_status(defect, mapped, jira_status, key, snapshot, stats)
            self.stdout.write(f"  ✓ {defect.code}：{defect.status} ← Jira {key} {jira_status}")

        self.stdout.write(f"pull：远程 {stats['found']}，更新 {stats['updated']}，"
                          f"未变 {stats['unchanged']}，跳过 {stats['skipped']}，"
                          f"未知状态 {stats['unknown']}，未关联 {stats['orphan']}（JQL：{query}）")
        return stats

    @transaction.atomic
    def _apply_status(self, defect: Defect, mapped: str, jira_status: str, key: str,
                      snapshot: bool, stats: dict) -> None:
        previous = defect.status
        defect.status = mapped
        if snapshot:
            next_no = (DefectVersion.objects.filter(defect=defect)
                       .aggregate(top=Max("version_no"))["top"] or 0) + 1
            defect.current_version = next_no
            defect.save(update_fields=["status", "current_version", "updated_at"])
            latest = _latest_version(defect)
            DefectVersion.objects.create(
                defect=defect, version_no=next_no,
                description=(latest.description if latest else defect.title),
                reproduce_steps=list(getattr(latest, "reproduce_steps", None) or []),
                status_snapshot=mapped,
                change_note=f"Jira {key}：{jira_status} → {mapped}（原 {previous}）")
        else:
            defect.save(update_fields=["status", "updated_at"])
        stats["updated"] += 1

    # ---------- 汇总 ----------
    def _report(self, result: dict, direction: str) -> None:
        if result["errors"]:
            self.stderr.write(f"错误 {len(result['errors'])} 条：")
            for item in result["errors"]:
                where = item.get("code") or item.get("direction") or "-"
                self.stderr.write(f"  ✗ {where}：{item['error']}")
        parts = []
        if direction in ("push", "both"):
            push = result["push"]
            parts.append(f"push 成功 {push['created']} / 失败 {push['failed']}"
                         + (f" / 计划 {push['planned']}" if result["dry_run"] else ""))
        if direction in ("pull", "both"):
            pull = result["pull"]
            parts.append(f"pull 更新 {pull['updated']} / 跳过 {pull['skipped']}"
                         + (f" / 远程 {pull['found']}" if not result["dry_run"] else ""))
        self.stdout.write("同步结束（项目 %s）：%s%s" % (
            result["project"], "；".join(parts),
            "；有错误，见上" if result["errors"] else ""))
