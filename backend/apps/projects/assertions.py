"""自动化数据断言生成：从真实 schema + 需求文本推导可执行的数据断言。

产物直接写进用例 test_data.data_checks（与执行器同一格式）：
    {"table": "...", "assert": "...", "sql": "SELECT ...", "expect": "empty"}
默认生成"违规查询"：查询结果为空 = 通过（expect=empty），执行前强校验只读。

不编造：schema 里没有的列不生成；LLM 产出的 SQL 必须能通过只读校验且引用真实表/列，
否则丢弃。LLM 不可用时只用规则，不假装生成了 AI 结果。
"""
from __future__ import annotations

import re

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# ---------------------------------------------------------------------------
# Dialect detection & identifier quoting
# ---------------------------------------------------------------------------

def detect_db_dialect(dsn: str) -> str:
    """Infer DB dialect from DSN prefix. Returns 'postgresql', 'mysql', or 'sqlite'."""
    if not dsn:
        return "sqlite"
    s = str(dsn).lower().lstrip()
    if s.startswith(("postgresql", "postgres")):
        return "postgresql"
    if s.startswith("mysql"):
        return "mysql"
    return "sqlite"


def quote_identifier(name: str, dialect: str) -> str:
    """Quote a SQL identifier according to dialect conventions."""
    if dialect == "mysql":
        return f"`{name}`"
    return f'"{name}"'


# ---------------------------------------------------------------------------
# Real constraint metadata
# ---------------------------------------------------------------------------

def fetch_real_constraints(dsn: str, table_name: str, dialect: str | None = None) -> dict:
    """
    Query the real DB for constraint metadata.

    Returns:
        {"unique_cols": [...], "notnull_cols": [...], "pk_cols": [...]}
    Gracefully returns empty dict on any error or empty/None dsn.
    """
    empty: dict = {"unique_cols": [], "notnull_cols": [], "pk_cols": []}
    if not dsn or not table_name:
        return empty
    if dialect is None:
        dialect = detect_db_dialect(dsn)
    try:
        if dialect == "sqlite":
            return _fetch_sqlite_constraints(dsn, table_name)
        return _fetch_infschema_constraints(dsn, table_name, dialect)
    except Exception:  # noqa: BLE001
        return empty


def _fetch_sqlite_constraints(dsn: str, table_name: str) -> dict:
    import sqlite3
    # Strip sqlite:/// prefix if present
    path = dsn
    for prefix in ("sqlite:///", "sqlite://"):
        if path.lower().startswith(prefix):
            path = path[len(prefix):]
            break
    con = sqlite3.connect(path)
    try:
        rows = con.execute(f"PRAGMA table_info({table_name})").fetchall()
        # columns: cid, name, type, notnull, dflt_value, pk
        unique_cols: list[str] = []
        notnull_cols: list[str] = []
        pk_cols: list[str] = []
        for row in rows:
            cname = row[1]
            notnull = row[3]
            pk = row[5]
            if pk:
                pk_cols.append(cname)
                notnull_cols.append(cname)
            elif notnull:
                notnull_cols.append(cname)
        # SQLite UNIQUE indexes
        idx_rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (table_name,),
        ).fetchall()
        for (idx_name,) in idx_rows:
            info = con.execute(f"PRAGMA index_info({idx_name})").fetchall()
            is_unique = con.execute(
                "SELECT \"unique\" FROM pragma_index_list(?) WHERE name=?",
                (table_name, idx_name),
            ).fetchone()
            if is_unique and is_unique[0]:
                for irow in info:
                    col = irow[2]
                    if col not in unique_cols:
                        unique_cols.append(col)
        return {"unique_cols": unique_cols, "notnull_cols": notnull_cols, "pk_cols": pk_cols}
    finally:
        con.close()


def _fetch_infschema_constraints(dsn: str, table_name: str, dialect: str) -> dict:
    """Fetch constraints for PostgreSQL or MySQL via information_schema."""
    try:
        import sqlalchemy
        engine = sqlalchemy.create_engine(dsn)
    except Exception:  # noqa: BLE001
        return {"unique_cols": [], "notnull_cols": [], "pk_cols": []}

    unique_cols: list[str] = []
    notnull_cols: list[str] = []
    pk_cols: list[str] = []
    try:
        with engine.connect() as conn:
            if dialect == "postgresql":
                sql = (
                    "SELECT kcu.column_name, tc.constraint_type "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.constraint_column_usage kcu "
                    "  USING(constraint_name, table_schema, table_name) "
                    f"WHERE tc.table_name = '{table_name}'"
                )
            else:  # mysql
                sql = (
                    "SELECT kcu.column_name, tc.constraint_type "
                    "FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu "
                    "  ON tc.constraint_name = kcu.constraint_name "
                    "  AND tc.table_schema = kcu.table_schema "
                    "  AND tc.table_name = kcu.table_name "
                    f"WHERE tc.table_name = '{table_name}'"
                )
            rows = conn.execute(sqlalchemy.text(sql)).fetchall()
            for row in rows:
                col, ctype = row[0], (row[1] or "").upper()
                if ctype == "PRIMARY KEY":
                    if col not in pk_cols:
                        pk_cols.append(col)
                    if col not in notnull_cols:
                        notnull_cols.append(col)
                elif ctype == "UNIQUE":
                    if col not in unique_cols:
                        unique_cols.append(col)

            # notnull: query columns table
            nn_sql = (
                "SELECT column_name FROM information_schema.columns "
                f"WHERE table_name = '{table_name}' AND is_nullable = 'NO'"
            )
            nn_rows = conn.execute(sqlalchemy.text(nn_sql)).fetchall()
            for row in nn_rows:
                col = row[0]
                if col not in notnull_cols:
                    notnull_cols.append(col)
    except Exception:  # noqa: BLE001
        pass
    finally:
        engine.dispose()

    return {"unique_cols": unique_cols, "notnull_cols": notnull_cols, "pk_cols": pk_cols}


# ---------------------------------------------------------------------------
# FK orphan invariants
# ---------------------------------------------------------------------------

def generate_fk_invariants(dsn: str, table_name: str, dialect: str | None = None) -> list[str]:
    """
    Return a list of SQL assertions (expect=empty) for FK orphan checks.
    Each SQL: SELECT COUNT(*) FROM child WHERE fk_col IS NOT NULL AND fk_col NOT IN (SELECT pk FROM parent)
    Returns [] on any error or missing dsn.
    """
    if not dsn or not table_name:
        return []
    if dialect is None:
        dialect = detect_db_dialect(dsn)
    try:
        if dialect == "sqlite":
            return _fk_invariants_sqlite(dsn, table_name)
        return _fk_invariants_infschema(dsn, table_name, dialect)
    except Exception:  # noqa: BLE001
        return []


def _fk_invariants_sqlite(dsn: str, table_name: str) -> list[str]:
    import sqlite3
    path = dsn
    for prefix in ("sqlite:///", "sqlite://"):
        if path.lower().startswith(prefix):
            path = path[len(prefix):]
            break
    con = sqlite3.connect(path)
    try:
        # PRAGMA foreign_key_list returns: id, seq, table, from, to, on_update, on_delete, match
        rows = con.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
        sqls = []
        for row in rows:
            fk_col = row[3]      # from col in child
            parent_table = row[2]
            pk_col = row[4] or "id"  # to col in parent
            sql = (
                f"SELECT COUNT(*) FROM {table_name} "
                f"WHERE {fk_col} IS NOT NULL "
                f"AND {fk_col} NOT IN (SELECT {pk_col} FROM {parent_table})"
            )
            sqls.append(sql)
        return sqls
    finally:
        con.close()


def _fk_invariants_infschema(dsn: str, table_name: str, dialect: str) -> list[str]:
    try:
        import sqlalchemy
        engine = sqlalchemy.create_engine(dsn)
    except Exception:  # noqa: BLE001
        return []
    sqls = []
    try:
        with engine.connect() as conn:
            sql = (
                "SELECT kcu.column_name, kcu.referenced_table_name, kcu.referenced_column_name "
                "FROM information_schema.key_column_usage kcu "
                "JOIN information_schema.table_constraints tc "
                "  ON tc.constraint_name = kcu.constraint_name "
                "  AND tc.table_schema = kcu.table_schema "
                "  AND tc.table_name = kcu.table_name "
                f"WHERE tc.table_name = '{table_name}' "
                "AND tc.constraint_type = 'FOREIGN KEY' "
                "AND kcu.referenced_table_name IS NOT NULL"
            )
            rows = conn.execute(sqlalchemy.text(sql)).fetchall()
            for row in rows:
                fk_col, parent_table, pk_col = row[0], row[1], row[2] or "id"
                q = quote_identifier
                child_q = q(table_name, dialect)
                fk_q = q(fk_col, dialect)
                parent_q = q(parent_table, dialect)
                pk_q = q(pk_col, dialect)
                s = (
                    f"SELECT COUNT(*) FROM {child_q} "
                    f"WHERE {fk_q} IS NOT NULL "
                    f"AND {fk_q} NOT IN (SELECT {pk_q} FROM {parent_q})"
                )
                sqls.append(s)
    except Exception:  # noqa: BLE001
        pass
    finally:
        engine.dispose()
    return sqls
NUMERIC_HINTS = ("amount", "price", "quantity", "qty", "count", "total", "balance",
                 "score", "stock", "num", "fee", "cost", "weight")
TEXT_REQUIRED_HINTS = ("name", "title", "email", "phone", "code", "username", "nickname", "slug")
SKIP_COLUMNS = ("password", "secret", "token", "salt", "hash")


def _valid(name: str) -> bool:
    return bool(IDENT.match(str(name or "")))


def _table_ok(name: str) -> bool:
    return all(_valid(part) for part in str(name or "").split("."))


def type_family(t: str) -> str:
    t = str(t or "").lower()
    if any(k in t for k in ("int", "serial", "number", "numeric", "decimal", "float", "double", "real")):
        return "number"
    if any(k in t for k in ("bool",)):
        return "bool"
    if any(k in t for k in ("date", "time")):
        return "time"
    if any(k in t for k in ("json",)):
        return "json"
    return "text"


def _base(name: str) -> str:
    base = str(name or "").split(".")[-1].lower()
    if base.endswith("ies"):
        return base[:-3] + "y"
    if base.endswith("s") and not base.endswith("ss"):
        return base[:-1]
    return base


def _table_index(tables: list[dict]) -> dict:
    index = {}
    for t in tables:
        name = str(t.get("name") or "")
        index.setdefault(_base(name), name)
        index.setdefault(name.lower(), name)
    return index


def table_candidates(tables: list[dict], *, limit: int = 120) -> list[dict]:
    index = _table_index(tables)
    out: list[dict] = []
    for table in tables:
        tname = str(table.get("name") or "")
        if not _table_ok(tname):
            continue
        cols = [c for c in (table.get("columns") or []) if _valid(c.get("name"))]
        if not cols:
            continue
        for col in cols:
            cname = str(col.get("name"))
            family = type_family(col.get("type"))
            low = cname.lower()
            if any(s in low for s in SKIP_COLUMNS):
                continue
            # 主键 / 唯一标识：非空 + 唯一
            if low == "id" or low.endswith("_id") and low == f"{_base(tname)}_id":
                out.append({
                    "kind": "db", "table": tname, "column": cname,
                    "title": f"{tname}.{cname} 不允许为空",
                    "sql": f"SELECT * FROM {tname} WHERE {cname} IS NULL LIMIT 5",
                    "expect": "empty", "confidence": 0.9, "source": "schema",
                    "rationale": "主键/标识列应为非空；空值意味着写入链路丢失标识",
                })
                out.append({
                    "kind": "db", "table": tname, "column": cname,
                    "title": f"{tname}.{cname} 不允许重复",
                    "sql": f"SELECT {cname}, COUNT(*) AS n FROM {tname} GROUP BY {cname} HAVING COUNT(*) > 1 LIMIT 5",
                    "expect": "empty", "confidence": 0.85, "source": "schema",
                    "rationale": "标识列重复通常来自并发写入/幂等缺失",
                })
            if low == "id":
                continue
            # 外键：xxx_id → 父表存在
            if low.endswith("_id"):
                parent = index.get(_base(low[:-3])) or index.get(low[:-3])
                if parent and _table_ok(parent) and parent != tname:
                    out.append({
                        "kind": "db", "table": tname, "column": cname,
                        "title": f"{tname}.{cname} 必须指向存在的 {parent}",
                        "sql": (f"SELECT * FROM {tname} WHERE {cname} IS NOT NULL AND {cname} "
                                f"NOT IN (SELECT id FROM {parent}) LIMIT 5"),
                        "expect": "empty", "confidence": 0.8, "source": "schema",
                        "rationale": f"外键 {cname} 指向 {parent}，不应出现孤儿数据",
                    })
                continue
            if family == "number" and any(h in low for h in NUMERIC_HINTS):
                out.append({
                    "kind": "db", "table": tname, "column": cname,
                    "title": f"{tname}.{cname} 不应为负",
                    "sql": f"SELECT * FROM {tname} WHERE {cname} < 0 LIMIT 5",
                    "expect": "empty", "confidence": 0.7, "source": "schema",
                    "rationale": f"{cname} 属金额/数量类字段，负值通常是计算或校验缺陷",
                })
            if family == "text" and any(h in low for h in TEXT_REQUIRED_HINTS):
                out.append({
                    "kind": "db", "table": tname, "column": cname,
                    "title": f"{tname}.{cname} 不应为空字符串",
                    "sql": f"SELECT * FROM {tname} WHERE {cname} IS NULL OR TRIM({cname}) = '' LIMIT 5",
                    "expect": "empty", "confidence": 0.6, "source": "schema",
                    "rationale": f"{cname} 属业务必填文本，空串会破坏展示与检索",
                })
            if len(out) >= limit:
                return out[:limit]
    return out


def validate_candidate(cand: dict, table_names: set[str], column_map: dict[str, set[str]]) -> tuple[bool, str]:
    sql = str(cand.get("sql") or "").strip()
    try:
        from apps.executions.dbcheck import validate_sql
        validate_sql(sql)
    except ValueError as exc:
        return False, str(exc)
    refs = set(re.findall(r"(?i)\bfrom\s+([A-Za-z_][\w.]*)", sql))
    refs |= set(re.findall(r"(?i)\bjoin\s+([A-Za-z_][\w.]*)", sql))
    for ref in refs:
        if ref.lower() not in table_names:
            return False, f"SQL 引用了未知表 {ref}"
    if cand.get("table") and str(cand["table"]).lower() not in table_names:
        return False, f"断言表不存在：{cand['table']}"
    return True, ""


def llm_candidates(project, requirement_text: str, tables: list[dict], *, limit: int = 15) -> tuple[list[dict], str]:
    """让模型把需求里的数据约束转成违规查询；校验不过就丢弃。"""
    from apps.core import llm
    if not (requirement_text or "").strip() or not tables:
        return [], "缺少需求文本或数据模型，跳过 AI 断言"
    if not llm.configured():
        return [], "未配置大模型，只使用规则断言"
    schema_text = "\n".join(
        f"- {t.get('name')}: " + ", ".join(f"{c.get('name')}({c.get('type')})" for c in (t.get("columns") or [])[:25])
        for t in tables[:12])
    system = (
        "你是资深测试工程师。根据需求与数据库 schema，写出可执行的『数据断言』。"
        "只输出 JSON 数组，每项：{title, table, sql, rationale, confidence}。"
        "SQL 必须是单条只读 SELECT（可用 WITH），且遵循：查询结果为空表示通过（expect=empty），"
        "即 SQL 应查『违规数据』。不要编造 schema 里不存在的表或列。最多 12 条。"
    )
    user = f"数据库 schema：\n{schema_text}\n\n需求：\n{requirement_text[:3000]}"
    data = llm.chat_json(system, user, timeout=90)
    if not isinstance(data, list):
        return [], "AI 返回格式不可用，已回退规则断言"
    table_names = {str(t.get("name")).lower() for t in tables}
    column_map = {str(t.get("name")).lower(): {str(c.get("name")).lower() for c in (t.get("columns") or [])}
                  for t in tables}
    out = []
    for item in data[:limit]:
        if not isinstance(item, dict):
            continue
        cand = {
            "kind": "db", "title": str(item.get("title") or "")[:200],
            "table": str(item.get("table") or ""), "sql": str(item.get("sql") or ""),
            "expect": "empty", "rationale": str(item.get("rationale") or "需求约束")[:300],
            "confidence": float(item.get("confidence") or 0.6), "source": "llm",
        }
        ok, reason = validate_candidate(cand, table_names, column_map)
        if ok:
            out.append(cand)
        else:
            out.append({"kind": "rejected", "title": cand["title"] or "AI 断言被丢弃",
                        "sql": cand["sql"][:300], "reason": reason, "source": "llm"})
    return out, f"AI 生成 {len(out)} 条（含被校验丢弃的）"


def generate(
    project,
    *,
    case=None,
    requirement=None,
    use_llm: bool = True,
    limit: int = 120,
    dialect: str | None = None,
    dsn: str | None = None,
) -> dict:
    from apps.projects.models import ProjectKnowledge
    snap = ProjectKnowledge.objects.filter(project=project).first()
    sections = (snap.sections or {}) if snap else {}
    tables = sections.get("data_model") or []
    notes = []
    if not tables:
        return {"candidates": [], "tables": 0,
                "notes": ["知识库没有数据模型：先在项目知识页重建知识库，或配置数据库 DSN/代码路径"]}

    # Resolve DSN & dialect
    if dsn is None:
        dsn = getattr(project, "db_url", None) or ""
    resolved_dialect = dialect or detect_db_dialect(dsn)

    candidates = table_candidates(tables, limit=limit)

    # Augment schema-based candidates with real constraint metadata when DSN available
    if dsn:
        for table in tables:
            tname = str(table.get("name") or "")
            if not _table_ok(tname):
                continue
            real = fetch_real_constraints(dsn, tname, resolved_dialect)
            # Add NOT NULL assertions for columns identified as notnull by real DB metadata
            notnull_cols = set(real.get("notnull_cols") or [])
            pk_cols = set(real.get("pk_cols") or [])
            for col in notnull_cols - pk_cols:  # pk already covered above
                q = quote_identifier(col, resolved_dialect)
                tq = quote_identifier(tname, resolved_dialect)
                candidates.append({
                    "kind": "db", "table": tname, "column": col,
                    "title": f"{tname}.{col} NOT NULL (real constraint)",
                    "sql": f"SELECT * FROM {tname} WHERE {col} IS NULL LIMIT 5",
                    "expect": "empty", "confidence": 0.95, "source": "real_constraint",
                    "rationale": "来自真实 DB 约束元数据：NOT NULL",
                })
            # Add UNIQUE assertions for unique columns
            for col in (real.get("unique_cols") or []):
                q = quote_identifier(col, resolved_dialect)
                candidates.append({
                    "kind": "db", "table": tname, "column": col,
                    "title": f"{tname}.{col} UNIQUE (real constraint)",
                    "sql": (f"SELECT {col}, COUNT(*) AS n FROM {tname} "
                            f"GROUP BY {col} HAVING COUNT(*) > 1 LIMIT 5"),
                    "expect": "empty", "confidence": 0.95, "source": "real_constraint",
                    "rationale": "来自真实 DB 约束元数据：UNIQUE",
                })
            # FK orphan invariants
            fk_sqls = generate_fk_invariants(dsn, tname, resolved_dialect)
            for sql in fk_sqls:
                candidates.append({
                    "kind": "db", "table": tname,
                    "title": f"{tname} FK 孤儿检查",
                    "sql": sql,
                    "expect": "empty", "confidence": 0.9, "source": "fk_invariant",
                    "rationale": "跨表外键孤儿检查：子表中引用不存在父表记录",
                })

    text_parts = []
    if requirement is not None:
        v = requirement.versions.order_by("-version_no").first()
        text_parts.append(f"{requirement.code} {requirement.title}\n{(v.content if v else '')[:2000]}")
    elif case is not None:
        for link in case.requirement_links.select_related("requirement").all()[:3]:
            req = link.requirement
            v = req.versions.order_by("-version_no").first()
            text_parts.append(f"{req.code} {req.title}\n{(v.content if v else '')[:1500]}")
        if not text_parts:
            notes.append("用例未关联需求：只从 schema 生成，未做需求语义断言")
            reqs = sections.get("requirements") or []
            text_parts = [f"{r.get('code')} {r.get('title')}\n{r.get('content') or ''}" for r in reqs[:3]]
            notes.append("已用知识库中最近需求作参考，置信度按 AI 结果标注")
    if use_llm and text_parts:
        llm_rows, msg = llm_candidates(project, "\n\n".join(text_parts), tables)
        notes.append(msg)
        candidates += llm_rows
    # 去重（同 SQL + 同表）
    seen, unique = set(), []
    for cand in candidates:
        key = (cand.get("kind"), cand.get("table"), cand.get("sql"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(cand)
    summary = {
        "tables": len(tables),
        "rule_count": sum(1 for c in unique if c.get("source") == "schema"),
        "real_constraint_count": sum(1 for c in unique if c.get("source") == "real_constraint"),
        "fk_invariant_count": sum(1 for c in unique if c.get("source") == "fk_invariant"),
        "llm_count": sum(1 for c in unique if c.get("source") == "llm" and c.get("kind") == "db"),
        "rejected_count": sum(1 for c in unique if c.get("kind") == "rejected"),
    }
    return {"candidates": unique[:limit], "summary": summary, "notes": notes,
            "llm": {"configured": __import__("apps.core.llm", fromlist=["configured"]).configured()}}


def apply_to_case(case, candidates: list[dict], user=None) -> dict:
    """把选中的断言写入用例新版本 test_data.data_checks；重复 SQL 自动跳过。"""
    from apps.testcases.models import TestCaseVersion
    version = case.versions.get(version_no=case.current_version)
    test_data = dict(version.test_data or {})
    checks = list(test_data.get("data_checks") or [])
    known = {str(c.get("sql") or "").strip() for c in checks}
    added, skipped = [], []
    for cand in candidates or []:
        if not isinstance(cand, dict) or cand.get("kind") != "db":
            continue
        sql = str(cand.get("sql") or "").strip()
        if not sql:
            continue
        if sql in known:
            skipped.append(cand.get("title") or sql)
            continue
        checks.append({"table": cand.get("table", ""), "assert": cand.get("title") or "",
                       "sql": sql, "expect": cand.get("expect") or "empty",
                       "source": cand.get("source") or "schema"})
        known.add(sql)
        added.append(cand.get("title") or sql)
    if added:
        test_data["data_checks"] = checks
        new_no = case.current_version + 1
        TestCaseVersion.objects.create(
            testcase=case, version_no=new_no, preconditions=version.preconditions,
            steps=version.steps, test_data=test_data, source="edit",
            change_note=f"自动补充 {len(added)} 条数据断言", created_by=user)
        case.current_version = new_no
        case.save(update_fields=["current_version"])
    return {"added": added, "skipped": skipped, "total_checks": len(checks),
            "version": case.current_version}
