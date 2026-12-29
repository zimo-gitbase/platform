"""任务/队列断言：定时验证“该消费的消费了、该跑的跑了”。

两类检查，均只读：
- sql_absent：用 SQL 找“不该存在的行”（积压/超时/失败重试超限），0 行通过
- redis_len：Redis 列表长度不超过阈值（原生 RESP，无需额外依赖）
- 协议类：grpc_health / rabbit_depth / kafka_topics / sqs_depth / celery_queue /
  graphql_query / ws_check / kafka_lag（见 apps/executions/protocols.py）
失败建缺陷（同标题未关闭去重）；连接失败记 error 不建缺陷（环境类）。
"""
from __future__ import annotations

import socket
from datetime import timedelta

from django.utils import timezone

# 走 protocols.ADAPTERS 的 kind；连接类异常 → error，断言不通过 → fail
_PROTOCOL_KINDS = ("grpc_health", "rabbit_depth", "kafka_topics", "sqs_depth", "celery_queue",
                   "graphql_query", "ws_check", "kafka_lag")


def _dsn(project, config: dict) -> str:
    from apps.projects.models import ProjectKnowledge
    if config.get("dsn"):
        return config["dsn"]
    if project.db_url:
        return project.db_url
    snap = ProjectKnowledge.objects.filter(project=project).first()
    return ((snap.sources or {}).get("db_path") if snap else "") or ""


def _redis_command(host: str, port: int, db: int, password: str, args: list[str], timeout: float = 3.0):
    def encode(parts):
        out = f"*{len(parts)}\r\n".encode()
        for p in parts:
            b = str(p).encode()
            out += f"${len(b)}\r\n".encode() + b + b"\r\n"
        return out

    def read_line(f):
        line = f.readline()
        if not line:
            raise ValueError("Redis 连接被关闭")
        return line[:-2].decode()

    def read_reply(f):
        line = read_line(f)
        prefix, body = line[:1], line[1:]
        if prefix == "+":
            return body
        if prefix == "-":
            raise ValueError(body)
        if prefix == ":":
            return int(body)
        if prefix == "$":
            n = int(body)
            if n == -1:
                return None
            data = f.read(n)
            f.read(2)
            return data.decode(errors="replace")
        if prefix == "*":
            n = int(body)
            return [read_reply(f) for _ in range(n)]
        raise ValueError(f"Redis 响应无法解析：{line[:40]}")

    with socket.create_connection((host, port), timeout=timeout) as sock:
        f = sock.makefile("rb")
        if password:
            sock.sendall(encode(["AUTH", password]))
            read_reply(f)
        if db:
            sock.sendall(encode(["SELECT", str(db)]))
            read_reply(f)
        sock.sendall(encode(args))
        return read_reply(f)


def run_check(check) -> dict:
    from apps.projects.models import TaskCheck
    from apps.executions import dbcheck

    now = timezone.now()
    status, result = "pass", {}
    try:
        if check.kind == "i18n_locale":
            from .localization import check_locales
            cfg = check.config or {}
            out = check_locales(cfg.get("dir") or "", cfg.get("source") or "zh",
                                cfg.get("target") or "en")
            result = out["detail"]
            status = "pass" if out["passed"] else "fail"
        elif check.kind == "sql_absent":
            cfg = check.config or {}
            sql = cfg.get("sql") or ""
            rows = dbcheck._run_sql(_dsn(check.project, cfg), dbcheck.validate_sql(sql))
            result = {"row_count": len(rows), "sample": rows[:3]}
            status = "pass" if len(rows) == 0 else "fail"
            if status == "fail":
                result["message"] = "存在不该出现的行（积压/超时/重试超限）"
        elif check.kind in _PROTOCOL_KINDS:
            from apps.executions import protocols
            out = protocols.run(check.kind, check.config or {})
            result = dict(out.get("detail") or {})
            if out.get("error"):
                status = "error"
                result["error"] = str(out["error"])[:300]
            elif out.get("passed"):
                status = "pass"
            else:
                status = "fail"
                result["message"] = f"{check.kind} 断言未通过"
        elif check.kind == "package_verify":
            from .packages import verify_package
            cfg = check.config or {}
            out = verify_package(cfg.get("path") or "", cfg.get("expected_sha256") or None,
                                 bool(cfg.get("check_codesign", False)))
            result = dict(out.get("detail") or {})
            if out.get("error"):
                status = "error"
                result["error"] = str(out["error"])[:300]
            elif out.get("passed"):
                status = "pass"
            else:
                status = "fail"
                result["message"] = out.get("message") or "安装包校验未通过"
        elif check.kind == "redis_len":
            cfg = check.config or {}
            length = _redis_command(cfg.get("host", "127.0.0.1"), int(cfg.get("port", 6379)),
                                    int(cfg.get("db", 0)), cfg.get("password", ""),
                                    ["LLEN", cfg.get("queue", "default")])
            maximum = int(cfg.get("max", 0))
            result = {"queue": cfg.get("queue", "default"), "length": length, "max": maximum}
            status = "pass" if int(length) <= maximum else "fail"
            if status == "fail":
                result["message"] = f"队列积压 {length} 条，超过阈值 {maximum}"
        else:
            raise ValueError(f"未知检查类型：{check.kind}")
    except Exception as exc:
        status, result = "error", {"error": str(exc)[:300]}

    check.last_run_at = now
    check.last_status = status
    check.last_result = result
    check.save(update_fields=["last_run_at", "last_status", "last_result", "updated_at"])

    if status == "fail":
        _create_defect(check, result)
    return {"id": check.id, "name": check.name, "status": status, "result": result}


def _create_defect(check, result: dict):
    from apps.defects.models import Defect, DefectVersion
    from apps.defects.services import _next_code
    title = f"任务断言失败：{check.name}"
    existing = Defect.objects.filter(project=check.project, title=title) \
        .exclude(status__in=["closed", "verified"]).first()
    if existing:
        return existing
    defect = Defect.objects.create(project=check.project, code=_next_code(check.project),
                                   title=title, severity="major", current_version=1,
                                   source="taskcheck")
    DefectVersion.objects.create(defect=defect, version_no=1, status_snapshot="new",
                                 description=f"定时任务/队列检查未通过：{result}",
                                 reproduce_steps=[f"运行任务断言 {check.name}", "查看 last_result"],
                                 created_by=None)
    return defect


def run_due_task_checks(now=None) -> list[dict]:
    from apps.projects.models import TaskCheck
    now = now or timezone.now()
    out = []
    for check in TaskCheck.objects.filter(enabled=True).select_related("project"):
        if not TaskCheck.objects.filter(pk=check.pk,enabled=True).exists():continue
        if check.last_run_at and (now - check.last_run_at) < timedelta(minutes=check.interval_minutes):
            continue
        try:
            out.append(run_check(check))
        except Exception as exc:
            out.append({"id": check.id, "name": check.name, "status": "error",
                        "result": {"error": str(exc)[:300]}})
    return out
