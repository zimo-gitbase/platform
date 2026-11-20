"""SQL 查询计数中间件 + N+1 审计工具（平台自身性能观测）。

两块能力：

1. ``QueryCountMiddleware``：统计每个请求执行的 SQL 条数，写响应头 ``X-Query-Count``；
   条数超过阈值（默认 30）时用 WARNING 日志打出 method/path/条数/热点表。
   只在 ``DEBUG=True`` 或 ``PLATFORM_LOG_QUERY_COUNT=1`` 时生效，生产默认零开销。
   阈值可用 ``PLATFORM_QUERY_COUNT_THRESHOLD`` 覆盖。

   注册方式（在 ``config/settings.py`` 的 ``MIDDLEWARE`` 末尾加一行即可）::

       MIDDLEWARE += ["apps.core.querycount.QueryCountMiddleware"]

2. ``audit_querysets(project)``：用 ``CaptureQueriesContext`` 真跑一遍报告构建，
   返回 SQL 总条数、热点表、重复 SQL 模式（N+1 的典型特征）与最慢 SQL；
   管理命令 ``python manage.py find_n_plus_one`` 用的就是它。
"""
from __future__ import annotations

import logging
import os
import re
from collections import Counter

from django.conf import settings
from django.db import connection
from django.test.utils import CaptureQueriesContext

logger = logging.getLogger("platform.querycount")

QUERY_COUNT_HEADER = "X-Query-Count"
DEFAULT_THRESHOLD = 30

# 只取 SQL 里第一个 FROM/JOIN/UPDATE 的目标表，足够做热点归因
_TABLE_RE = re.compile(r'\b(?:FROM|JOIN|INTO|UPDATE)\s+"?([A-Za-z_][A-Za-z0-9_]*)"?',
                       re.IGNORECASE)
# 把字面量抹掉，让「同一模板不同 id」的重复查询能聚成一类 → N+1 特征
_LITERAL_RE = re.compile(r"(?:=\s*-?\d+(?:\.\d+)?|IN\s*\([^)]{0,400}\))", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


def query_count_enabled() -> bool:
    """DEBUG 或显式环境变量开启；每次调用都现读，便于测试与线上临时开启。"""
    if getattr(settings, "DEBUG", False):
        return True
    return os.environ.get("PLATFORM_LOG_QUERY_COUNT", "") == "1"


def query_count_threshold() -> int:
    try:
        return max(0, int(os.environ.get("PLATFORM_QUERY_COUNT_THRESHOLD", DEFAULT_THRESHOLD)))
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD


def table_of(sql: str) -> str:
    """从 SQL 里猜出主表名；猜不出返回 ``?``。"""
    match = _TABLE_RE.search(sql or "")
    return match.group(1) if match else "?"


def normalize_sql(sql: str) -> str:
    """抹掉字面量并压空白，得到「查询模板」，用于识别重复执行。"""
    text = _LITERAL_RE.sub("= ?", sql or "")
    return _WS_RE.sub(" ", text).strip()


def top_tables(queries, limit: int = 5) -> dict[str, int]:
    counter = Counter(table_of(q.get("sql", "")) for q in queries)
    return dict(counter.most_common(limit))


class QueryCountMiddleware:
    """请求级 SQL 计数：响应头 + 超阈值告警。仅在 DEBUG/环境变量开启时工作。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not query_count_enabled():
            return self.get_response(request)
        with CaptureQueriesContext(connection) as captured:
            response = self.get_response(request)
        count = len(captured.captured_queries)
        try:
            response[QUERY_COUNT_HEADER] = str(count)
        except Exception:  # 流式响应等不可加头的情况：不因为观测而打断业务
            pass
        threshold = query_count_threshold()
        if count > threshold:
            logger.warning("SQL 查询 %d 条 > 阈值 %d：%s %s；热点表 %s",
                           count, threshold, request.method, request.path,
                           top_tables(captured.captured_queries, limit=3))
        return response


def _default_builders():
    """默认审计对象：标准报告 +（能找到时）执行报告。"""
    from apps.projects.standards import build_report

    builders = [("standards.build_report",
                 lambda project: build_report(project, use_cache=False))]
    try:
        from apps.executions.reports import build_project_report
    except Exception:  # 执行域被剥离时不影响审计
        pass
    else:
        builders.append(("executions.build_project_report", build_project_report))
    return builders


def summarize_queries(label: str, queries, limit: int = 10) -> dict:
    """把捕获到的 SQL 列表压成「总数 / 热点表 / 重复模式 / 最慢」摘要。"""
    patterns = Counter(normalize_sql(q.get("sql", "")) for q in queries)
    by_table = Counter(table_of(q.get("sql", "")) for q in queries)
    slowest = sorted(queries, key=lambda q: float(q.get("time") or 0), reverse=True)[:limit]
    return {
        "name": label,
        "total": len(queries),
        "by_table": dict(by_table.most_common()),
        "repeated": [{"count": n, "pattern": p[:240]}
                     for p, n in patterns.most_common(limit) if n > 1],
        "slowest": [{"ms": round(float(q.get("time") or 0) * 1000, 2),
                     "table": table_of(q.get("sql", "")),
                     "sql": _WS_RE.sub(" ", (q.get("sql") or "")).strip()[:200]}
                    for q in slowest],
    }


def audit_querysets(project, *, limit: int = 10, builders=None) -> dict:
    """审计「报告构建」的 ORM 查询数：总数、热点表、重复 SQL（N+1）与最慢 SQL。

    参数
    ----
    project: 项目实例。
    limit:   重复模式 / 最慢 SQL 各保留多少条。
    builders: [(标签, callable(project))]，默认审计标准报告与执行报告。

    返回
    ----
    {"project": {"id","key","name"}, "audits": [{...summarize_queries...}]}
    """
    builders = _default_builders() if builders is None else builders
    audits = []
    for label, builder in builders:
        with CaptureQueriesContext(connection) as captured:
            builder(project)
        audits.append(summarize_queries(label, captured.captured_queries, limit=limit))
    return {"project": {"id": project.pk, "key": project.key, "name": project.name},
            "audits": audits}
