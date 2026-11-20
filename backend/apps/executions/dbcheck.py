"""数据断言执行：只读 SELECT，跑在被测库上；SQL 由设计阶段给出，执行前强校验。"""
from __future__ import annotations

import os
import re

def jsonable(value):
    """DB 驱动可能返回 Decimal/date/datetime/bytes；证据必须可 JSON 序列化。"""
    import datetime
    import decimal
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.hex()[:200]
    return value


FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|attach|pragma\s+write)\b", re.I)


def _dsn(project) -> str:
    from apps.projects.models import ProjectKnowledge
    if project.db_url:
        return project.db_url
    snap = ProjectKnowledge.objects.filter(project=project).first()
    raw = ((snap.sources or {}).get("db_path") if snap else "") or ""
    from apps.core.crypto import decrypt
    return decrypt(raw)


def dsn_for(project) -> str:
    return _dsn(project)


def validate_sql(sql: str) -> str:
    text = (sql or "").strip()
    if not text:
        raise ValueError("SQL 为空")
    if not re.match(r"^(select|with)\b", text, re.I):
        raise ValueError("只允许 SELECT/WITH 查询")
    if FORBIDDEN.search(text):
        raise ValueError("包含禁止的写操作关键字")
    if ";" in text.rstrip(";"):
        raise ValueError("只允许单条语句")
    return text.rstrip(";")


def _run_sql(dsn: str, sql: str) -> list[list]:
    dsn = (dsn or "").strip()
    if not dsn:
        raise ValueError("未配置被测数据库（项目 db_url 或知识库 db_path）")
    if dsn.startswith("sqlite:///"):
        dsn = dsn[len("sqlite:///"):]
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]
    if dsn.startswith("postgresql://"):
        import pg8000.native as pg
        from urllib.parse import urlparse
        u = urlparse(dsn)
        con = pg.Connection(user=u.username or "", password=u.password or "",
                            host=u.hostname or "127.0.0.1", port=u.port or 5432,
                            database=(u.path or "/postgres").lstrip("/"))
        try:
            return con.run(sql)
        finally:
            con.close()
    if dsn.startswith(("mysql://", "mysql+pymysql://")):
        import pymysql
        from urllib.parse import urlparse
        u = urlparse(dsn.replace("mysql+pymysql://", "mysql://"))
        con = pymysql.connect(host=u.hostname or "127.0.0.1", port=u.port or 3306,
                              user=u.username or "", password=u.password or "",
                              database=(u.path or "/").lstrip("/"), connect_timeout=5)
        try:
            with con.cursor() as cur:
                cur.execute(sql)
                return list(cur.fetchall())
        finally:
            con.close()
    if not os.path.isfile(dsn):
        raise ValueError(f"数据库不存在：{dsn}")
    import sqlite3
    con = sqlite3.connect(f"file:{dsn}?mode=ro", uri=True)
    try:
        return [list(r) for r in con.execute(sql).fetchall()]
    finally:
        con.close()


def run_checks(project, checks: list[dict]) -> list[dict]:
    """执行数据断言；返回每项结果（不含 SQL 里的凭据）。"""
    dsn = _dsn(project)
    out = []
    for chk in checks or []:
        if not isinstance(chk, dict):
            continue
        sql = chk.get("sql") or ""
        row = {"table": chk.get("table", ""), "assert": chk.get("assert", "")[:200]}
        try:
            clean = validate_sql(sql)
            rows = _run_sql(dsn, clean)
            expect = str(chk.get("expect") or "").strip().lower()
            min_rows = int(chk.get("expect_rows_min") or 0)
            if expect == "empty":
                passed = len(rows) == 0
            elif expect == "non_empty":
                passed = len(rows) > 0
            else:
                passed = len(rows) >= min_rows
            row.update({"passed": passed, "row_count": len(rows),
                        "expect": expect or "min_rows",
                        "expect_rows_min": min_rows,
                        "sample": [[jsonable(v) for v in r] for r in rows[:3]]})
        except Exception as exc:
            row.update({"passed": False, "error": str(exc)[:300]})
        out.append(row)
    return out
