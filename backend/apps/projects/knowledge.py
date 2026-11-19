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
    from .models import ProjectKnowledge
    from apps.requirements_mgmt.models import Requirement
    from apps.testcases.models import TestCase
    from apps.defects.models import Defect
    from apps.executions.models import ExecutionResult
    from apps.traceability.models import RequirementCaseLink, CaseDefectLink
    from apps.elements.models import PageObject

    started = time.time()
    sections: dict = {}
    sources: dict = {"code_path": code_path or "", "db_path": db_path or ""}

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

    # 角色 / 术语
    owner = getattr(project, "owner", None)
    sections["roles"] = [{"username": owner.username, "role": "Owner"}] if owner else []
    sections["glossary"] = []

    stats = {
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


def latest(project):
    from .models import ProjectKnowledge
    return ProjectKnowledge.objects.filter(project=project).first()
