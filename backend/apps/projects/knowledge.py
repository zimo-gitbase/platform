"""项目世界模型：把「被测对象是什么」变成可查询、可追溯的快照。

阶段 1 目标：让 AI 与生成器不再只看到需求正文，而是能看到——
需求图谱 / 接口契约 / 数据模型 / 代码地图 / 页面元素 / 历史执行与缺陷。
所有内容都带来源（文件:行、表名、实体编号），查不到就留空，不臆造。
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter

from django.db import transaction
from django.utils import timezone

MAX_REQUIREMENTS = 400
MAX_APIS = 500
MAX_TABLES = 200

IGNORE_DIRS = {".git", "node_modules", "dist", "build", ".next", ".venv", "venv", "__pycache__",
               ".rivet", ".web-dist", "coverage", "test-results", "playwright-report"}


# ---------------------------------------------------------------- schema 提取
def _extract_prisma(text: str, rel: str) -> list[dict]:
    tables = []
    for m in re.finditer(r"model\s+(\w+)\s*\{([^}]*)\}", text):
        name, body = m.group(1), m.group(2)
        cols = []
        for line in body.splitlines():
            line = line.strip()
            if not line or line.startswith("//") or line.startswith("@@"):
                continue
            parts = line.split()
            if len(parts) >= 2 and re.match(r"^\w+$", parts[0]):
                cols.append({"name": parts[0], "type": parts[1][:40]})
        tables.append({"name": name, "columns": cols[:60], "source": f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"})
    return tables


def _extract_sql(text: str, rel: str) -> list[dict]:
    tables = []
    for m in re.finditer(r"create\s+table(?:\s+if\s+not\s+exists)?\s+([`\"\[]?[\w.]+[`\"\]]?)\s*\(([^;]*)\)", text, re.I):
        name, body = m.group(1).strip('`"[]'), m.group(2)
        cols = []
        for part in body.split(","):
            part = part.strip()
            if not part or part.upper().startswith(("PRIMARY", "FOREIGN", "UNIQUE", "KEY", "CONSTRAINT", "INDEX")):
                continue
            bits = part.split()
            if len(bits) >= 2:
                cols.append({"name": bits[0].strip('`"'), "type": bits[1][:40]})
        tables.append({"name": name, "columns": cols[:60], "source": f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"})
    return tables


def _extract_django(text: str, rel: str) -> list[dict]:
    tables = []
    for m in re.finditer(r"class\s+(\w+)\s*\(\s*models\.Model\s*\)\s*:([\s\S]*?)(?=\nclass\s|\Z)", text):
        name, body = m.group(1), m.group(2)
        cols = []
        for line in body.splitlines():
            fm = re.match(r"\s*(\w+)\s*=\s*models\.(\w+Field)", line)
            if fm:
                cols.append({"name": fm.group(1), "type": fm.group(2)})
        if cols:
            tables.append({"name": name, "columns": cols[:60], "source": f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"})
    return tables


def extract_data_model(root: str) -> list[dict]:
    """从代码里提取数据模型：Prisma schema、SQL DDL、Django models。"""
    if not root or not os.path.isdir(root):
        return []
    tables: list[dict] = []
    seen = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for name in filenames:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, root)
            try:
                if os.path.getsize(path) > 512 * 1024:
                    continue
                text = open(path, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            found: list[dict] = []
            if name.endswith(".prisma"):
                found = _extract_prisma(text, rel)
            elif name.endswith(".sql"):
                found = _extract_sql(text, rel)
            elif name == "models.py" or name.endswith("models.py"):
                found = _extract_django(text, rel)
            for t in found:
                key = t["name"].lower()
                if key in seen:
                    continue
                seen.add(key)
                tables.append(t)
                if len(tables) >= MAX_TABLES:
                    return tables
    return tables


def _group_columns(rows) -> list[dict]:
    """rows: [(table, column, type)] -> [{name, columns, source}]"""
    tables: dict[str, dict] = {}
    for table, column, ctype in rows:
        item = tables.setdefault(str(table), {"name": str(table), "columns": [], "source": "db"})
        item["columns"].append({"name": str(column), "type": str(ctype or "")[:40]})
    return list(tables.values())


def introspect_database(dsn: str) -> list[dict]:
    """按 DSN 读真实 schema：sqlite 文件 / postgres / mysql。

    连不上或没装驱动时抛出 ValueError（由调用方转成明确错误），绝不静默返回空表。
    """
    dsn = (dsn or "").strip()
    if not dsn:
        return []
    if dsn.startswith("sqlite:///"):
        dsn = dsn[len("sqlite:///"):]
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]

    if dsn.startswith("postgresql://"):
        from urllib.parse import urlparse
        try:
            import pg8000.native  # noqa: F401
        except ImportError as exc:
            raise ValueError("缺少 Postgres 驱动：pip install pg8000") from exc
        u = urlparse(dsn)
        try:
            import pg8000.native as pg
            con = pg.Connection(user=u.username or "", password=u.password or "",
                                host=u.hostname or "127.0.0.1", port=u.port or 5432,
                                database=(u.path or "/postgres").lstrip("/"))
            rows = con.run("""
                select table_schema || '.' || table_name as t, column_name, data_type
                from information_schema.columns
                where table_schema not in ('pg_catalog','information_schema')
                order by table_schema, table_name, ordinal_position
            """)
            con.close()
            return _group_columns(rows)
        except Exception as exc:
            raise ValueError(f"Postgres 连接失败：{exc}") from exc

    if dsn.startswith("mysql://") or dsn.startswith("mysql+pymysql://"):
        from urllib.parse import urlparse
        try:
            import pymysql  # noqa: F401
        except ImportError as exc:
            raise ValueError("缺少 MySQL 驱动：pip install pymysql") from exc
        u = urlparse(dsn.replace("mysql+pymysql://", "mysql://"))
        try:
            import pymysql
            con = pymysql.connect(host=u.hostname or "127.0.0.1", port=u.port or 3306,
                                  user=u.username or "", password=u.password or "",
                                  database=(u.path or "/").lstrip("/"), connect_timeout=5)
            with con.cursor() as cur:
                cur.execute("""select table_name, column_name, column_type
                               from information_schema.columns where table_schema = database()
                               order by table_name, ordinal_position""")
                rows = cur.fetchall()
            con.close()
            return _group_columns(rows)
        except Exception as exc:
            raise ValueError(f"MySQL 连接失败：{exc}") from exc

    # 兜底：当作 SQLite 文件路径
    return introspect_sqlite(dsn)


def introspect_sqlite(db_path: str) -> list[dict]:
    """显式给了 SQLite 路径时，读真实 schema（比读代码更可信）。"""
    import sqlite3
    if not db_path or not os.path.isfile(db_path):
        return []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'").fetchall()
        tables = []
        for (name,) in rows[:MAX_TABLES]:
            cols = con.execute(f"pragma table_info('{name}')").fetchall()
            tables.append({"name": name, "columns": [{"name": c[1], "type": c[2] or ""} for c in cols],
                           "source": f"sqlite:{os.path.basename(db_path)}"})
        con.close()
        return tables
    except Exception:
        return []


# ---------------------------------------------------------------- 调用链
PY_DEF = re.compile(r"^[ \t]*(?:async\s+)?def\s+(\w+)\s*\(", re.M)
JS_FUNC = re.compile(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+(\w+)|(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:function|\()", re.M)
SQL_TABLE = re.compile(r"(?:from|into|update|join)\s+[`\"']?([a-zA-Z_][\w.]*)[`\"']?", re.I)
SUPABASE_FROM = re.compile(r"\.from\(\s*[`\"']([a-zA-Z_][\w]*)[`\"']\s*\)")
SKIP_TABLES = {"node", "http", "https", "fs", "path", "url", "crypto", "os", "events", "stream", "util"}
MODEL_CALL = re.compile(r"\b([A-Z][A-Za-z0-9_]+)\.objects\b|\bmodels\.([A-Z][A-Za-z0-9_]+)\b|\b([A-Z][A-Za-z0-9_]+)\.query\b")


def _tables_in(text: str, known_tables: dict) -> set[str]:
    """从一段代码里找表：SQL 语句里的表名 + Supabase `.from('x')` + ORM 模型名。"""
    found: set[str] = set()
    for line in (text or "").splitlines():
        if re.search(r"\b(select|insert|update|delete)\b", line, re.I):
            for t in SQL_TABLE.findall(line):
                name = t.split(".")[-1]
                if name.lower() in SKIP_TABLES or len(name) < 2:
                    continue
                found.add(known_tables.get(name, t))
        for t in SUPABASE_FROM.findall(line):
            if t.lower() not in SKIP_TABLES:
                found.add(known_tables.get(t, t))
    for m in MODEL_CALL.finditer(text or ""):
        model = m.group(1) or m.group(2) or m.group(3)
        for short, full in known_tables.items():
            if short.lower() == (model or "").lower():
                found.add(full)
    return found


def _read_file(path: str) -> str:
    try:
        if os.path.getsize(path) > 512 * 1024:
            return ""
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def _enclosing_function(lines: list[str], line_no: int) -> tuple[str, int, int]:
    """向上找最近的 def/function，返回 (name, start_idx, end_idx)。"""
    for i in range(min(line_no - 1, len(lines) - 1), -1, -1):
        m = PY_DEF.match(lines[i])
        if m:
            indent = len(lines[i]) - len(lines[i].lstrip())
            end = i + 1
            while end < len(lines):
                ln = lines[end]
                if ln.strip() and (len(ln) - len(ln.lstrip())) <= indent and (
                        ln.lstrip().startswith("def ") or ln.lstrip().startswith("class ")):
                    break
                end += 1
            return m.group(1), i, end
    return "", 0, 0


def _js_block_body(lines: list[str], start_idx: int) -> str:
    """从路由所在行开始，按花括号配对截取处理块（最多 200 行）。"""
    chunk = "\n".join(lines[start_idx:start_idx + 200])
    start = chunk.find("{")
    if start < 0:
        return "\n".join(lines[start_idx:start_idx + 40])
    depth = 0
    for i, ch in enumerate(chunk[start:], start=start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return chunk[:i + 1]
    return chunk


def _js_function_span(text: str, name: str) -> tuple[int, int]:
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if re.search(rf"function\s+{re.escape(name)}\b", ln) or \
                re.search(rf"(?:const|let|var)\s+{re.escape(name)}\s*=", ln):
            depth = ln.count("{") - ln.count("}")
            end = i + 1
            while end < len(lines) and depth > 0:
                depth += lines[end].count("{") - lines[end].count("}")
                end += 1
            return i, end if end > i + 1 else min(len(lines), i + 40)
    return 0, 0


def extract_call_graph(root: str, apis: list[dict], tables: list[dict]) -> dict:
    """路由 → 处理函数 → 被调函数 → 涉及表（启发式，带置信度）。

    只做可达静态推断：同文件/同仓库的 def/function 调用，深度 2；SQL 字符串里的表名直接采用。
    """
    if not root or not os.path.isdir(root):
        return {"chains": [], "stats": {"chains": 0}}
    known_tables = {str(t.get("name", "")).split(".")[-1]: t.get("name") for t in tables}
    func_index: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for name in filenames:
            if not name.endswith((".py", ".js", ".mjs", ".ts")):
                continue
            path = os.path.join(dirpath, name)
            text = _read_file(path)
            for m in PY_DEF.finditer(text):
                func_index.setdefault(m.group(1), path)
            for m in JS_FUNC.finditer(text):
                fn = m.group(1) or m.group(2) or m.group(3)
                if fn:
                    func_index.setdefault(fn, path)

    def _resolve_file(fn: str) -> str:
        if fn in func_index:
            return func_index[fn]
        for rel in (f"api/{fn}.js", f"api/{fn}.mjs", f"lib/{fn}.js", f"lib/{fn}.mjs"):
            path = os.path.join(root, rel)
            if os.path.isfile(path):
                return path
        return ""

    chains = []
    for api in apis[:60]:
        loc = api.get("location") or ""
        if ":" not in loc:
            continue
        rel, _, line_s = loc.rpartition(":")
        try:
            line_no = int(line_s.split("-")[0])
        except ValueError:
            continue
        path = os.path.join(root, rel)
        text = _read_file(path)
        if not text:
            continue
        lines = text.splitlines()
        handler = ""
        calls: list[str] = []
        involved: set[str] = set()

        if path.endswith(".py"):
            handler, start, end = _enclosing_function(lines, line_no)
            if not handler or handler == "urlpatterns":
                route_line = lines[line_no - 1] if line_no - 1 < len(lines) else ""
                m = re.search(r"path\([^,]+,\s*([A-Za-z_]\w*)", route_line)
                if m and m.group(1) in func_index:
                    handler = m.group(1)
                    fpath = func_index[handler]
                    text2 = _read_file(fpath)
                    if text2:
                        lines2 = text2.splitlines()
                        # 在目标文件里重新定位函数体
                        for i, ln in enumerate(lines2):
                            if re.match(rf"\s*(?:async\s+)?def\s+{re.escape(handler)}\b", ln):
                                handler, start, end = _enclosing_function(lines2, i + 1)
                                body = "\n".join(lines2[start:end])
                                path = fpath
                                break
                        else:
                            body = ""
                    else:
                        body = ""
                else:
                    body = "\n".join(lines[start:end]) if handler else ""
            else:
                body = "\n".join(lines[start:end])
            involved |= _tables_in(body, known_tables)
            for m in re.finditer(r"\b([a-z_]\w*)\s*\(", body):
                fn = m.group(1)
                if fn != handler and fn not in calls and fn not in ("print", "len", "str") and _resolve_file(fn):
                    calls.append(fn)
        else:
            # JS：路由行里取 handler 名
            route_line = lines[line_no - 1] if line_no - 1 < len(lines) else ""
            m = re.search(r",\s*([A-Za-z_$][\w$]*)\s*\)?\s*;?\s*$", route_line.strip())
            if m:
                handler = m.group(1)
            if handler:
                start, end = _js_function_span(text, handler)
                body = "\n".join(lines[start:end]) if end else ""
            else:
                # 原生 http：路径判断后的花括号块就是处理逻辑
                body = _js_block_body(lines, max(0, line_no - 1))
            if body:
                involved |= _tables_in(body, known_tables)
                for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\(", body):
                    fn = m.group(1)
                    if fn != handler and fn not in calls and _resolve_file(fn):
                        calls.append(fn)
        # 深度 2：被调函数里的表
        for fn in calls[:6]:
            fp = _resolve_file(fn)
            if not fp:
                continue
            ftext = _read_file(fp)
            involved |= _tables_in(ftext, known_tables)

        chains.append({
            "endpoint": f"{api.get('method')} {api.get('path')}",
            "handler": handler or "未识别（内联处理）",
            "file": rel,
            "line": line_no,
            "tables": sorted(involved)[:12],
            "calls": calls[:8],
            "confidence": 0.8 if handler else 0.4,
        })
    return {"chains": chains, "stats": {"chains": len(chains),
                                       "with_tables": sum(1 for c in chains if c["tables"])}}


# ---------------------------------------------------------------- 组装
def _json_excerpt(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    return text[:limit]


def fingerprints(project) -> dict:
    """轻量指纹：用于判断知识库是否过期，不必重建全量。"""
    import hashlib
    from apps.requirements_mgmt.models import Requirement, RequirementVersion
    from apps.testcases.models import TestCase
    from apps.defects.models import Defect
    from apps.elements.models import PageObject, UiElement

    def h(rows) -> str:
        return hashlib.sha256(repr(list(rows)).encode()).hexdigest()

    req_versions = RequirementVersion.objects.filter(requirement__project=project) \
        .values_list("requirement_id", "version_no", "created_at")
    return {
        "requirements": h(Requirement.objects.filter(project=project)
                          .values_list("id", "current_version", "status", "updated_at")),
        "requirement_versions": h(req_versions),
        "apis": h(project.discovered_apis.values_list("id", "method", "path", "updated_at")),
        "testcases": h(TestCase.objects.filter(project=project)
                       .values_list("id", "current_version", "status", "updated_at")),
        "defects": h(Defect.objects.filter(project=project)
                     .values_list("id", "status", "severity", "updated_at")),
        "elements": h(PageObject.objects.filter(project=project).values_list("id", "updated_at")) +
                    h(UiElement.objects.filter(page_object__project=project).values_list("id", "updated_at")),
    }


def build(project, *, code_path: str = "", db_path: str = "", user=None, incremental: bool = False):
    from apps.core.crypto import decrypt, encrypt
    db_path = decrypt(db_path or "")
    from .models import ProjectKnowledge
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.defects.models import Defect
    from apps.executions.models import ExecutionResult
    from apps.traceability.models import RequirementCaseLink, CaseDefectLink
    from apps.elements.models import PageObject

    started = time.time()
    sections: dict = {}
    sources: dict = {"code_path": code_path or "", "db_path": encrypt(db_path) if db_path else ""}

    # 需求图谱
    reqs = list(Requirement.objects.filter(project=project).order_by("code")[:MAX_REQUIREMENTS])
    covered_ids = set(RequirementCaseLink.objects.filter(requirement__project=project)
                      .values_list("requirement_id", flat=True))
    case_counts = Counter(RequirementCaseLink.objects.filter(requirement__project=project)
                          .values_list("requirement_id", flat=True))
    defect_counts = Counter()
    from apps.traceability.models import RequirementDefectLink
    for rid in RequirementDefectLink.objects.filter(requirement__project=project).values_list("requirement_id", flat=True):
        defect_counts[rid] += 1
    current_versions = {}
    for req in reqs:
        v = req.versions.order_by("-version_no").first()
        current_versions[req.id] = _json_excerpt(v.content if v else "", 600)
    sections["requirements"] = [{
        "id": r.id, "code": r.code, "title": r.title, "status": r.status,
        "version": r.current_version, "covered": r.id in covered_ids,
        "case_count": case_counts.get(r.id, 0), "defect_count": defect_counts.get(r.id, 0),
        "content": current_versions.get(r.id, ""),
        "truncated": len(current_versions.get(r.id, "")) >= 600,
    } for r in reqs]

    # 接口契约
    apis = list(project.discovered_apis.all()[:MAX_APIS])
    sections["apis"] = [{
        "id": a.id, "method": a.method, "path": a.path, "summary": a.summary,
        "framework": a.framework, "language": a.language, "location": a.location,
        "source": a.source,
        "required": [p.get("name") for p in (a.request_params or {}).get("parameters", [])
                     if isinstance(p, dict) and p.get("name")],
        "response_fields": list((a.response_fields or {}).keys())[:40],
    } for a in apis]

    # 数据模型：优先真实库，其次代码
    tables = introspect_database(db_path) if db_path else []
    if tables:
        d = (db_path or "").lower()
        sources["schema_from"] = "postgres" if d.startswith("postgres") else (
            "mysql" if d.startswith("mysql") else "sqlite")
    else:
        sources["schema_from"] = "code" if code_path else "none"
    if not tables and code_path:
        tables = extract_data_model(code_path)
    sections["data_model"] = tables

    # 代码地图
    if code_path and os.path.isdir(code_path):
        ext_counter, frameworks = Counter(), Counter()
        files = 0
        for dirpath, dirnames, filenames in os.walk(code_path):
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
            for name in filenames:
                files += 1
                ext_counter[os.path.splitext(name)[1].lower() or "(none)"] += 1
        for a in apis:
            if a.framework:
                frameworks[a.framework] += 1
        sections["code_map"] = {
            "root": code_path, "files": files,
            "languages": dict(ext_counter.most_common(10)),
            "frameworks": dict(frameworks),
            "endpoints": len(apis),
            "entrypoints": sorted({a.location.split(":")[0] for a in apis if a.location})[:40],
        }
    else:
        sections["code_map"] = {"root": "", "files": 0, "languages": {}, "frameworks": {},
                                "endpoints": len(apis), "entrypoints": []}

    # 页面/元素
    pages = list(PageObject.objects.filter(project=project)[:200])
    sections["elements"] = {
        "pages": [{"id": p.id, "name": p.name or p.title, "url": p.url_template,
                   "element_count": p.elements.count()} for p in pages],
        "page_count": len(pages),
        "element_count": sum(p.elements.count() for p in pages),
    }

    # 历史
    results = ExecutionResult.objects.filter(testcase__project=project)
    total_results = results.count()
    passed = results.filter(status="passed").count()
    defects = Defect.objects.filter(project=project)
    sev = Counter(defects.values_list("severity", flat=True))
    recent_defects = [{"code": d.code, "title": d.title, "severity": d.severity, "status": d.status}
                      for d in defects.order_by("-id")[:20]]
    sections["history"] = {
        "testcases": TestCase.objects.filter(project=project).count(),
        "executions": total_results,
        "pass_rate": round(passed / total_results, 4) if total_results else 0,
        "defects": {"total": defects.count(),
                    "open": defects.exclude(status__in=["closed", "verified"]).count(),
                    "by_severity": dict(sev)},
        "recent_defects": recent_defects,
        "requirement_case_links": RequirementCaseLink.objects.filter(requirement__project=project).count(),
        "case_defect_links": CaseDefectLink.objects.filter(defect__project=project).count(),
    }

    # 调用链（路由 → 处理 → 被调函数 → 表）
    if code_path and os.path.isdir(code_path):
        sections["call_graph"] = extract_call_graph(code_path, sections["apis"], sections["data_model"])
    else:
        sections["call_graph"] = {"chains": [], "stats": {"chains": 0}}

    if sections.get("data_model") and sections.get("call_graph"):
        refs = {t for c in sections["call_graph"]["chains"] for t in (c.get("tables") or [])}
        if not refs:
            sources.setdefault("warnings", []).append(
                f"数据模型来自 SQL/代码（{len(sections['data_model'])} 张表），但调用链未发现对任何表的引用："
                "可能该 schema 未被当前代码使用，或通过外部服务访问")

    # 技术栈画像与能力矩阵（阶段 1）
    from .stack import build_stack
    from .capabilities import evaluate as evaluate_caps
    profile = build_stack(code_path, frameworks=(sections.get("code_map") or {}).get("frameworks"))
    sections["stack_profile"] = profile
    sections["capability_matrix"] = evaluate_caps(profile)

    # 实体关系与状态候选（阶段 2 设计器地基）
    from .flows import build_entity_graph, state_like_requirements
    sections["entity_graph"] = build_entity_graph(sections["data_model"], sections["apis"])
    sections["state_candidates"] = state_like_requirements(sections["requirements"])

    # 角色 / 术语
    owner = getattr(project, "owner", None)
    sections["roles"] = [{"username": owner.username, "role": "Owner"}] if owner else []
    sections["glossary"] = []

    stats = {
        "stack_gaps": len((sections.get("capability_matrix") or {}).get("gaps") or []),
        "platforms": len((sections.get("stack_profile") or {}).get("platforms") or []),
        "requirements": len(sections["requirements"]),
        "apis": len(sections["apis"]),
        "tables": len(sections["data_model"]),
        "pages": sections["elements"]["page_count"],
        "elements": sections["elements"]["element_count"],
        "testcases": sections["history"]["testcases"],
        "defects": sections["history"]["defects"]["total"],
        "executions": sections["history"]["executions"],
    }
    sources["duration_ms"] = int((time.time() - started) * 1000)
    sources["fingerprints"] = fingerprints(project)
    total_requirements = Requirement.objects.filter(project=project).count()
    total_apis = project.discovered_apis.count()
    sources["truncated"] = {
        "requirements": max(0, total_requirements - len(sections["requirements"])),
        "apis": max(0, total_apis - len(sections["apis"])),
    }

    if incremental:
        prev = ProjectKnowledge.objects.filter(project=project, status="ready").first()
        if prev:
            prev_fp = (prev.sources or {}).get("fingerprints") or {}
            changed = [k for k, v in sources["fingerprints"].items() if prev_fp.get(k) != v]
            if not changed:
                prev.sources = {**(prev.sources or {}), "checked_at": timezone.now().isoformat()}
                prev.save(update_fields=["sources", "updated_at"])
                return prev
            merged = dict(prev.sections or {})
            section_map = {
                "requirements": ["requirements"], "requirement_versions": ["requirements"],
                "apis": ["apis"], "testcases": ["history"], "defects": ["history"],
                "elements": ["elements"],
            }
            rebuild_keys = {k for c in changed for k in section_map.get(c, [])}
            for key in rebuild_keys:
                merged[key] = sections.get(key, merged.get(key))
            # 统计随合并结果重算
            stats = {
                "requirements": len(merged.get("requirements") or []),
                "apis": len(merged.get("apis") or []),
                "tables": len(merged.get("data_model") or []),
                "pages": (merged.get("elements") or {}).get("page_count", 0),
                "elements": (merged.get("elements") or {}).get("element_count", 0),
                "testcases": (merged.get("history") or {}).get("testcases", 0),
                "defects": ((merged.get("history") or {}).get("defects") or {}).get("total", 0),
                "executions": (merged.get("history") or {}).get("executions", 0),
            }
            sections = merged
            sources["incremental"] = {"changed": changed, "reused_from": prev.version}

    with transaction.atomic():
        version = (ProjectKnowledge.objects.filter(project=project)
                   .order_by("-version").values_list("version", flat=True).first() or 0) + 1
        content_hash = __import__("hashlib").sha256(
            __import__("json").dumps(sections, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        sources["content_hash"] = content_hash
        snap = ProjectKnowledge.objects.create(
            project=project, version=version, status="ready", stats=stats,
            sections=sections, sources=sources, built_by=user)
    return snap


# ---------------------------------------------------------------- 检索
def search(snap, query: str, limit: int = 20) -> list[dict]:
    q = (query or "").strip().lower()
    if not q:
        return []
    hits: list[dict] = []

    def walk(node, path):
        if len(hits) >= limit:
            return
        if isinstance(node, dict):
            text = " ".join(str(v) for v in node.values() if isinstance(v, (str, int, float)))
            if q in text.lower():
                hits.append({"path": path, "label": _label(node), "snippet": _snippet(node, q)})
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str) and q in node.lower():
            hits.append({"path": path, "label": node[:60], "snippet": _snippet_str(node, q)})

    walk(snap.sections, "")
    return hits[:limit]


def _label(node: dict) -> str:
    for key in ("code", "name", "path", "title", "username"):
        if node.get(key):
            return str(node[key])[:80]
    return ""


def _snippet(node: dict, q: str) -> str:
    text = " ".join(f"{k}={v}" for k, v in node.items() if isinstance(v, (str, int, float)))
    return _snippet_str(text, q)


def _snippet_str(text: str, q: str) -> str:
    idx = text.lower().find(q)
    if idx < 0:
        return text[:160]
    lo = max(0, idx - 50)
    return text[lo:lo + 160]


STOPWORDS = {"的", "和", "与", "在", "是", "了", "一个", "支持", "可以", "需要", "进行", "通过", "使用",
             "接口", "需求", "功能", "系统", "用户", "数据", "the", "and", "for", "with", "api"}


def _keywords(text: str) -> list[str]:
    raw = re.findall(r"[A-Za-z][A-Za-z0-9_./-]{1,}|[\u4e00-\u9fa5]{2,}", text or "")
    words: list[str] = []
    for chunk in raw:
        low = chunk.lower()
        if low in STOPWORDS or len(chunk) < 2:
            continue
        words.append(low)
        if re.fullmatch(r"[\u4e00-\u9fa5]{4,}", chunk):
            words.extend(chunk[i:i + 2] for i in range(len(chunk) - 1))
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w); out.append(w)
    return out[:24]


def retrieve(project, text: str, *, limit_tables: int = 6, limit_apis: int = 8,
             limit_defects: int = 5, limit_cases: int = 3) -> tuple[str, list[str]]:
    """按一段文本（需求/缺陷/问题）从最新知识库里取相关事实，拼成给模型的参考资料。"""
    snap = latest(project)
    if snap is None:
        return "", []
    sec = snap.sections or {}
    kws = _keywords(text)
    if not kws:
        return "", []
    refs: list[str] = []
    lines: list[str] = [f"【项目知识库 v{snap.version}（只读引用，生成时必须以此为准；没有的不要臆造）】"]

    # 相关表
    tables = []
    for t in sec.get("data_model") or []:
        hay = (t.get("name", "") + " " + " ".join(c.get("name", "") for c in t.get("columns") or [])).lower()
        score = sum(1 for k in kws if k in hay)
        if score:
            tables.append((score, t))
    tables.sort(key=lambda x: -x[0])
    if tables:
        lines.append("【相关数据表】")
        for _, t in tables[:limit_tables]:
            cols = "、".join(f"{c.get('name')}({c.get('type')})" for c in (t.get("columns") or [])[:10])
            lines.append(f"- {t.get('name')}：{cols}｜来源 {t.get('source', '')}")
            refs.append(f"table:{t.get('name')}")
    elif sec.get("data_model"):
        lines.append("【项目数据表概览（未与需求关键词直接匹配，供理解业务实体）】")
        for t in (sec.get("data_model") or [])[:4]:
            lines.append(f"- {t.get('name')}（{len(t.get('columns') or [])} 字段）")
            refs.append(f"table:{t.get('name')}")

    # 相关接口
    apis = []
    for a in sec.get("apis") or []:
        hay = f"{a.get('method')} {a.get('path')} {a.get('summary', '')}".lower()
        score = sum(1 for k in kws if k in hay)
        if score:
            apis.append((score, a))
    apis.sort(key=lambda x: -x[0])
    if apis:
        lines.append("【相关接口】")
        for _, a in apis[:limit_apis]:
            req = "、".join(a.get("required") or []) or "无"
            lines.append(f"- {a.get('method')} {a.get('path')}｜{a.get('summary', '')}｜必填 {req}｜{a.get('location', '')}")
            refs.append(f"api:{a.get('method')} {a.get('path')}")
    elif sec.get("apis"):
        lines.append("【项目接口概览（未直接匹配）】")
        for a in (sec.get("apis") or [])[:5]:
            lines.append(f"- {a.get('method')} {a.get('path')}")
            refs.append(f"api:{a.get('method')} {a.get('path')}")

    # 历史缺陷
    defects = []
    for d in (sec.get("history") or {}).get("recent_defects") or []:
        hay = f"{d.get('code')} {d.get('title')}".lower()
        if any(k in hay for k in kws):
            defects.append(d)
    if defects:
        lines.append("【同类历史缺陷】")
        for d in defects[:limit_defects]:
            lines.append(f"- {d.get('code')}｜{d.get('severity')}｜{d.get('status')}｜{d.get('title')}")
            refs.append(f"defect:{d.get('code')}")

    # 相似用例（风格参考）
    from apps.testcases.models import TestCase
    similar = []
    for c in TestCase.objects.filter(project=project).order_by("-id")[:300]:
        hay = (c.title or "").lower()
        score = sum(1 for k in kws if k in hay)
        if score >= 1:
            similar.append((score, c))
    similar.sort(key=lambda x: -x[0])
    if similar:
        lines.append("【相似已评审用例（参考其标题与步骤风格，不要照抄）】")
        for _, c in similar[:limit_cases]:
            v = c.versions.order_by("-version_no").first()
            step = ""
            if v and v.steps:
                s0 = v.steps[0]
                step = f"｜首步：{s0.get('action') or s0.get('step')} → {s0.get('expected') or s0.get('expect')}"
            lines.append(f"- {c.code}《{c.title}》{step}")
            refs.append(f"case:{c.code}")

    # 被退回的用例：负样本，避免重复同类写法
    try:
        from apps.testcases.models import CaseReview
        rejected = CaseReview.objects.filter(case__project=project, action="reject") \
            .select_related("case").order_by("-id")[:3]
        if rejected:
            lines.append("【被退回的用例（避免重复这些写法）】")
            for rv in rejected:
                lines.append(f"- {rv.case.code}《{rv.case.title[:60]}》原因：{rv.note or '未填写'}")
                refs.append(f"case:{rv.case.code}")
    except Exception:
        pass

    if len(lines) == 1:
        return "", []
    return "\n".join(lines), list(dict.fromkeys(refs))


def serialize(snap, *, include_sections: bool = True, section: str = "") -> dict:
    data = {
        "id": snap.id, "version": snap.version, "status": snap.status,
        "stats": snap.stats or {}, "sources": snap.sources or {},
        "built_at": snap.created_at.isoformat() if snap.created_at else None,
    }
    if section:
        data["section"] = (snap.sections or {}).get(section, [])
    elif include_sections:
        data["sections"] = snap.sections or {}
    return data


def ensure_fresh(project, *, max_age_seconds: int = 60):
    """按需自动刷新：知识过期且距上次构建超过 max_age 秒时，做一次增量重建。

    返回最新快照；没有快照或关闭自动刷新时原样返回。
    """
    import os
    if os.environ.get("PLATFORM_KB_AUTOREFRESH", "1") == "0":
        return latest(project)
    snap = latest(project)
    if snap is None:
        return None
    try:
        stored = (snap.sources or {}).get("fingerprints") or {}
        live = fingerprints(project)
        if all(stored.get(k) == v for k, v in live.items()):
            return snap
        age = (timezone.now() - snap.created_at).total_seconds()
        if age < max_age_seconds:
            return snap
        src = snap.sources or {}
        return build(project, code_path=src.get("code_path", ""), db_path=src.get("db_path", ""),
                     incremental=True)
    except Exception:
        return snap


def latest(project):
    from .models import ProjectKnowledge
    return ProjectKnowledge.objects.filter(project=project).first()
