"""被测对象盘点：源码根目录解析、源码分块、接口/数据表/页面清单与覆盖率核对（不调用大模型）。"""
from __future__ import annotations

import os
import re
from pathlib import Path

from apps.projects import archscan, knowledge

SOURCE_EXT = set(archscan.LANG_BY_EXT) | {".html", ".htm", ".sql", ".prisma", ".graphql", ".dart", ".swift"}
FRONTEND_EXT = {".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx", ".js", ".ts", ".mjs", ".dart", ".swift"}
SKIP_DIRS = archscan.IGNORE_DIRS | {
    "test", "tests", "__tests__", "e2e", "spec", "fixtures", "migrations", "node_modules", "site-packages", "Pods",
}
SKIP_FILE = re.compile(
    r"(\.min\.\w+$|\.d\.ts$|\.(test|spec)\.\w+$|_test\.\w+$|^tests\.py$|^(verify|e2e|mock|check|test|cdp)[-_.]"
    r"|\.config\.\w+$|secret|credential)", re.I)
MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_LINE_CHARS = 1200
CHUNK_CHARS = 22000
VARIANT_RATIO = 0.85
API_CALL = re.compile(
    r"\b(?:\$?fetch|useFetch|request|req|axios|http|api|client|\$http)(?:\.(get|post|put|patch|delete))?"
    r"\s*(?:<[^>()]*>)?\(\s*[\x60'\"](/[^\x60'\"\s]*|\$\{[^}]+\}/[^\x60'\"\s]*)[\x60'\"]", re.I)
API_LITERAL = re.compile(r"[\x60'\"](/(?:api|v\d+)/[^\x60'\"\s]+)[\x60'\"]")


def project_source(project) -> dict:
    """项目当前的被测源码目录与运行地址：最近一次逆向任务 > 本地仓库源 > 项目知识库 > 最近流水线。"""
    from apps.pipeline.models import PipelineRun
    from .models import RequirementReverseJob
    from .repo_sources import validate_local_path

    code_path = base_url = ""
    job = RequirementReverseJob.objects.filter(project=project).order_by("-id").first()
    if job:
        code_path, base_url = job.code_path, job.base_url
    if not code_path:
        source = project.code_sources.filter(enabled=True, source_type="local").first()
        root = validate_local_path(source.local_path, source.subpath)[0] if source else None
        code_path = str(root or "")
    if not code_path:
        snap = knowledge.latest(project)
        code_path = str(((snap.sources if snap else None) or {}).get("code_path") or "")
    if not code_path or not base_url:
        for run in PipelineRun.objects.filter(project=project).order_by("-id")[:10]:
            cfg = run.config or {}
            code_path = code_path or str(cfg.get("code_dir") or "")
            base_url = base_url or str(cfg.get("base_url") or "")
    return {"code_path": code_path, "base_url": base_url}


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _clean(text: str) -> str:
    """去掉对需求没有信息量的大段内容，但保持行号不变。"""
    keep_lines = lambda m: "\n" * m.group(0).count("\n")
    text = re.sub(r"<style[\s\S]*?</style>", keep_lines, text, flags=re.I)
    text = re.sub(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+", "data:…", text)
    return re.sub(r"\bd=\"[Mm][^\"]{60,}\"", 'd="…"', text)


def source_files(root: str) -> tuple[list[dict], list[dict]]:
    """返回 (纳入分析的文件, 跳过的文件)。内容基本相同的副本只保留目录最浅的一份。"""
    paths: list[str] = []
    skipped: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() not in SOURCE_EXT or SKIP_FILE.search(name):
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                continue
            if os.path.getsize(path) > MAX_FILE_BYTES:
                skipped.append({"file": os.path.relpath(path, root), "reason": "文件超过 3MB"})
                continue
            paths.append(path)
    paths.sort(key=lambda p: (os.path.relpath(p, root).count(os.sep), p))

    files: list[dict] = []
    by_name: dict[str, list[tuple[str, set[str]]]] = {}
    for path in paths:
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        try:
            text = _clean(_read(path))
        except OSError as exc:
            skipped.append({"file": rel, "reason": f"读取失败：{exc}"})
            continue
        if not text.strip():
            continue
        lines = {ln.strip() for ln in text.splitlines() if len(ln.strip()) > 8}
        peers = by_name.setdefault(os.path.basename(rel), [])
        twin = next((other for other, seen in peers
                     if lines and len(lines & seen) / len(lines) >= VARIANT_RATIO), None)
        if twin:
            skipped.append({"file": rel, "reason": f"与 {twin} 内容基本相同"})
            continue
        peers.append((rel, lines))
        files.append({"file": rel, "text": text})
    return files, skipped


def chunks(files: list[dict], size: int = CHUNK_CHARS) -> list[dict]:
    """把源码切成带真实行号的块；小文件合并到同一块，减少调用次数。"""
    out: list[dict] = []
    current: list[dict] = []
    used = 0

    def flush() -> None:
        nonlocal current, used
        if current:
            out.append({"parts": current})
        current, used = [], 0

    for f in files:
        start, buf, buf_len = 1, [], 0
        for no, line in enumerate(f["text"].splitlines(), start=1):
            row = f"{no}: {line[:MAX_LINE_CHARS]}" if line.strip() else ""
            if used + buf_len + len(row) > size and (buf or current):
                if buf:
                    current.append({"file": f["file"], "start": start, "end": no - 1, "text": "\n".join(buf)})
                flush()
                start, buf, buf_len = no, [], 0
            if row:
                buf.append(row)
                buf_len += len(row) + 1
        if buf:
            current.append({"file": f["file"], "start": start,
                            "end": f["text"].count("\n") + 1, "text": "\n".join(buf)})
            used += buf_len
    flush()
    return out


def split_chunk(chunk: dict) -> list[dict]:
    rows = [(p["file"], row) for p in chunk["parts"] for row in p["text"].split("\n")]
    if len(rows) < 2:
        return []
    halves = []
    for piece in (rows[:len(rows) // 2], rows[len(rows) // 2:]):
        parts: list[dict] = []
        for file, row in piece:
            no = int(row.split(":", 1)[0])
            if not parts or parts[-1]["file"] != file:
                parts.append({"file": file, "start": no, "end": no, "text": row})
            else:
                parts[-1]["end"] = no
                parts[-1]["text"] += "\n" + row
        halves.append({"parts": parts})
    return halves


def _function_routes(files: list[dict]) -> list[dict]:
    """Cloudflare Pages / Vercel 的文件路由：functions/api/x.js、api/x.js -> /api/x。"""
    out = []
    for f in files:
        m = re.match(r"^(?:functions/(.+)|(api/.+))\.(?:js|ts|mjs)$", f["file"])
        if not m:
            continue
        sub = m.group(1) or m.group(2)
        if any(seg.startswith("_") for seg in sub.split("/")):
            continue
        if not re.search(r"\bexport\b|module\.exports", f["text"]):
            continue
        sub = re.sub(r"(^|/)index$", "", sub)
        path = archscan.normalize_path("/" + re.sub(r"\[+(?:\.\.\.)?([^\]]+)\]+", r"{\1}", sub))
        methods = {x.upper() for x in re.findall(r"onRequest(Get|Post|Put|Patch|Delete)\b", f["text"])}
        methods |= set(re.findall(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b", f["text"]))
        for method in methods or {"ANY"}:
            out.append({"method": method, "path": path, "location": f"{f['file']}:1", "whole_file": True})
    return out


def _same_path(a: str, b: str) -> bool:
    x, y = a.strip("/").split("/"), b.strip("/").split("/")
    return len(x) == len(y) and all(p == q or p.startswith("{") or q.startswith("{") for p, q in zip(x, y))


def _frontend_calls(files: list[dict]) -> list[dict]:
    out, seen = [], set()
    for f in files:
        if os.path.splitext(f["file"])[1].lower() not in FRONTEND_EXT:
            continue
        found = [(m.start(), (m.group(1) or "").upper(), m.group(2)) for m in API_CALL.finditer(f["text"])]
        found += [(m.start(), "", m.group(1)) for m in API_LITERAL.finditer(f["text"])]
        for pos, method, raw in found:
            path = archscan.normalize_path(re.sub(r"^\$\{[^}]+\}", "", raw))
            line = f["text"].count("\n", 0, pos) + 1
            if (f["file"], line, path) not in seen:
                seen.add((f["file"], line, path))
                out.append({"method": method, "path": path, "location": f"{f['file']}:{line}"})
    return out


def build_inventory(root: str) -> dict:
    """盘点被测源码。items 是后续必须被需求覆盖的清单；每项带真实 path:line。"""
    if not os.path.isdir(root):
        raise ValueError(f"源码目录不存在或不是目录：{root}")
    files, skipped = source_files(root)
    kept = {f["file"] for f in files}

    routes: list[dict] = []
    for f in files:
        for ep in archscan.scan_text(f["text"], f["file"]):
            routes.append({**ep.to_dict(), "page": ep.framework == "前端路由"})
    for ep in archscan._file_based_routes(root):
        if ep.location in kept:
            routes.append({**ep.to_dict(), "location": f"{ep.location}:1", "page": False, "whole_file": True})
    routes += [{**r, "page": False} for r in _function_routes(files)]

    grouped: dict[tuple[bool, str], dict] = {}
    for r in routes:
        if r["path"] == "/" and not r["page"]:
            continue
        g = grouped.setdefault((r["page"], r["path"]), {"methods": [], "locations": [], "handlers": []})
        if r["method"] not in g["methods"]:
            g["methods"].append(r["method"])
        if r["location"] not in g["locations"]:
            g["locations"].append(r["location"])
        if r.get("whole_file"):
            g["handlers"].append(r["location"].rsplit(":", 1)[0])

    calls = _frontend_calls(files)
    items: list[dict] = []
    for (is_page, path), g in grouped.items():
        if is_page:
            items.append({"kind": "page", "name": path, "locations": g["locations"]})
            continue
        defined = set(g["locations"])
        callers = [c["location"] for c in calls if _same_path(c["path"], path) and c["location"] not in defined]
        methods = [m for m in g["methods"] if m != "ANY"] or ["ANY"]
        items.append({"kind": "api", "name": path, "methods": methods, "locations": g["locations"],
                      "handlers": g["handlers"], "callers": callers[:12]})
    for f in files:
        if f["file"].lower().endswith((".html", ".htm")):
            title = re.search(r"<title>([^<]*)</title>", f["text"], re.I)
            items.append({"kind": "page", "name": f["file"], "title": (title.group(1).strip() if title else ""),
                          "locations": [f"{f['file']}:1"], "handlers": [f["file"]]})
    for t in knowledge.extract_data_model(root):
        source = str(t.get("source") or "")
        if source.rsplit(":", 1)[0].replace(os.sep, "/") in kept:
            items.append({"kind": "table", "name": t["name"], "locations": [source],
                          "columns": [c["name"] for c in t.get("columns", [])]})
    prefix = {"api": "A", "page": "P", "table": "T"}
    counters: dict[str, int] = {}
    for it in items:
        counters[it["kind"]] = counters.get(it["kind"], 0) + 1
        it["id"] = f"{prefix[it['kind']]}{counters[it['kind']]}"
    return {"items": items, "files": files, "skipped": skipped, "frontend_calls": calls}


def read_line(root: str, file_path: str, line_number) -> str | None:
    """读取证据行原文；路径越界、文件不存在或行号越界返回 None。"""
    try:
        base = Path(root).resolve()
        target = (base / file_path).resolve()
        no = int(line_number)
        if not target.is_relative_to(base) or not target.is_file() or no < 1:
            return None
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[no - 1].strip() if no <= len(lines) else None
    except (OSError, TypeError, ValueError):
        return None


def excerpt(files: list[dict], location: str, before: int = 5, after: int = 60, limit: int = 5000) -> str:
    file, _, line = location.rpartition(":")
    text = next((f["text"] for f in files if f["file"] == file), "")
    if not text or not line.isdigit():
        return ""
    rows = text.splitlines()
    start = max(0, int(line) - 1 - before)
    body = "\n".join(f"{i + 1}: {rows[i][:MAX_LINE_CHARS]}" for i in range(start, min(len(rows), start + before + after)))
    return f"### {file}\n{body[:limit]}"


def fact_tokens(fact: dict) -> set[str]:
    """行为里可以逐字核对的内容：数字、引号里的文案、接口路径。"""
    text = "\n".join(str(x) for key in ("rules", "errors", "outputs") for x in (fact.get(key) or []))
    tokens = set(re.findall(r"(?<![\w.])\d{2,}(?![\w.])", text))
    tokens |= {t.strip() for t in re.findall(r"[「“\"']([^「」“”\"'\n]{2,40})[」”\"']", text)}
    tokens |= set(re.findall(r"(?<!\w)/[A-Za-z][\w/{}-]+", text))
    return tokens


def _mentions(text: str, name: str) -> bool:
    return bool(re.search(rf"(?<![\w/]){re.escape(name)}(?![\w-]|/\w)", text, re.I))


def _covers(item: dict, req: dict) -> bool:
    text = "\n".join(str(req.get(k) or "") for k in ("title", "content", "acceptance_criteria"))
    evidences = req.get("evidences") or []
    if item["kind"] == "behavior":
        if item["id"] not in (req.get("fact_ids") or []):
            return False
        tokens = item.get("tokens") or []
        locations = set(item.get("locations") or [])
        cited = {f"{e.get('file_path')}:{e.get('line_number')}" for e in evidences}
        # Mentioning an id is insufficient, and an error number is not a substring match.
        if not tokens or not locations.intersection(cited):
            return False
        return all(bool(re.search(rf"(?<![\d.]){re.escape(t)}(?![\d.])", text)) if t.isdigit()
                   else t in text for t in tokens)
    if item["kind"] == "view":
        return any(e.get("view_id") == item["id"] for e in evidences)
    if item["kind"] == "api":
        name = item["name"]
        methods = set(item.get("methods", [])) - {"ANY"}
        if not _mentions(text, name) or not evidences:
            return False
        stated = set(re.findall(rf"\b(GET|POST|PUT|DELETE|PATCH|OPTIONS|HEAD)\s+{re.escape(name)}(?![\w/-])",
                                text, re.I))
        if len(methods) > 1 or stated:
            return not methods or methods.issubset({m.upper() for m in stated})
    if not evidences:
        return False
    name = item["name"].split(".")[-1] if item["kind"] == "table" else item["name"]
    return _mentions(text, name)


def coverage(items: list[dict], requirements: list[dict]) -> dict:
    """仅衡量清单线索与需求的文字和引用关联，不判断语义正确性。"""
    by_kind: dict[str, dict] = {}
    missing: list[dict] = []
    for it in items:
        stat = by_kind.setdefault(it["kind"], {"total": 0, "covered": 0})
        stat["total"] += 1
        if any(_covers(it, r) for r in requirements):
            stat["covered"] += 1
        else:
            missing.append(it)
    total = sum(s["total"] for s in by_kind.values())
    covered = total - len(missing)
    return {"total": total, "covered": covered, "rate": round(covered / total, 4) if total else 0,
            "by_kind": by_kind, "missing": missing}
