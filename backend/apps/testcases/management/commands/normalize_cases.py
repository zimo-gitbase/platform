"""把历史用例修正为平台书写规范（默认只预览，--apply 才写入）。

规范：标题三段式、步骤含操作+预期、必须有前置条件与优先级。
只改「不合规」的部分；已是三段式且步骤完整的用例不动。
"""
from django.core.management.base import BaseCommand

import re

from apps.testcases.models import TestCase, TestCaseVersion
from apps.testcases import standard


def _code_info(case) -> tuple[str, str]:
    """返回 (method, path)，取自最近一版生成代码；读不到返回 ("", "")。"""
    artifact = case.code_artifacts.first()
    if not artifact:
        return "", ""
    version = artifact.versions.order_by("-version_no").first()
    content = version.content if version else ""
    m = re.search(r"request\.request\(\s*[\"'](\w+)[\"']\s*,\s*f?[\"'][^\"']*?\{base_url\}([^\"'?]+)", content)
    if m:
        return m.group(1).upper(), m.group(2)
    m = re.search(r"request\.fetch\(\s*BASE_URL\s*\+\s*[\"']([^\"'?]+)[\"']\s*,\s*\{\s*method:\s*[\"'](\w+)[\"']", content)
    if m:
        return m.group(2).upper(), m.group(1)
    return "", ""


def _subject_from_code(case) -> str:
    method, path = _code_info(case)
    return f"接口 {method} {path}" if method and path else ""


class Command(BaseCommand):
    help = "规范化历史用例（标题/步骤/前置条件/优先级）"

    def add_arguments(self, parser):
        parser.add_argument("--project", default="", help="项目 key，缺省=全部项目")
        parser.add_argument("--apply", action="store_true", help="真正写入；缺省只预览")
        parser.add_argument("--limit", type=int, default=0, help="最多处理多少条（0=全部）")

    def handle(self, *args, **opts):
        qs = TestCase.objects.select_related("project").order_by("id")
        if opts["project"]:
            qs = qs.filter(project__key=opts["project"])
        if opts["limit"]:
            qs = qs[: opts["limit"]]
        changed_title = changed_version = 0
        samples = []
        for case in qs:
            version = case.versions.order_by("-version_no").first()
            steps = version.steps if version else []
            preconds = version.preconditions if version else ""
            subject = ""
            if case.kind == "api" and "·" not in case.title:
                subject = _subject_from_code(case) or (
                    case.title if case.title.startswith("接口") else f"接口 {case.title}")
            elif "·" not in case.title:
                subject = f"{'页面' if case.kind == 'ui' else '流程'} {case.title}"
            method, path = _code_info(case)
            if case.kind == "api" and method and path and (
                    not steps or any("按用例标题描述" in str(x.get("action", x.get("step", ""))) for x in steps
                                     if isinstance(x, dict))):
                steps = [
                    {"action": f"以 base_url + {path} 发起 {method} 请求", "expected": "请求完成并返回响应"},
                    {"action": "校验状态码与响应结构", "expected": "状态码符合契约、JSON 字段与类型正确"},
                ]
            norm = standard.normalize_case(case.title, case.kind, steps=steps,
                                           preconditions=preconds, priority=case.priority,
                                           subject=subject)
            title_changed = norm["title"] != case.title
            steps_changed = norm["steps"] != (version.steps if version else [])
            pre_changed = norm["preconditions"] != preconds
            priority_changed = norm["priority"] != case.priority
            if not (title_changed or steps_changed or pre_changed or priority_changed):
                continue
            if title_changed:
                changed_title += 1
            if steps_changed or pre_changed:
                changed_version += 1
            if len(samples) < 12:
                samples.append(f"{case.code}: {case.title[:40]}  ->  {norm['title'][:70]}")
            if opts["apply"]:
                fields = []
                if title_changed:
                    case.title = norm["title"]; fields.append("title")
                if priority_changed:
                    case.priority = norm["priority"]; fields.append("priority")
                if fields:
                    case.save(update_fields=fields)
                if steps_changed or pre_changed:
                    new_no = case.current_version + 1
                    TestCaseVersion.objects.create(
                        testcase=case, version_no=new_no,
                        preconditions=norm["preconditions"], steps=norm["steps"],
                        source="normalized", created_by=None,
                        change_note="规范化：补齐步骤/前置条件")
                    case.current_version = new_no
                    case.save(update_fields=["current_version"])
        self.stdout.write("样例：")
        for s in samples:
            self.stdout.write("  " + s)
        self.stdout.write(f"需改标题 {changed_title} 条，需改版本 {changed_version} 条，"
                          f"{'已写入' if opts['apply'] else '预览模式（加 --apply 写入）'}")
