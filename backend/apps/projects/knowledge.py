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


def build(project, *, code_path: str = "", db_path: str = "", user=None):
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
    tables = introspect_sqlite(db_path) if db_path else []
    sources["schema_from"] = "sqlite" if tables else ("code" if code_path else "none")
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
    total_requirements = Requirement.objects.filter(project=project).count()
    total_apis = project.discovered_apis.count()
    sources["truncated"] = {
        "requirements": max(0, total_requirements - len(sections["requirements"])),
        "apis": max(0, total_apis - len(sections["apis"])),
    }

    with transaction.atomic():
        version = (ProjectKnowledge.objects.filter(project=project)
                   .order_by("-version").values_list("version", flat=True).first() or 0) + 1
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
