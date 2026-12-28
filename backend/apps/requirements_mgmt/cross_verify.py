"""对照静态与运行时来源。历史 verified_* 代码仅表示来源组合，不表示业务验收通过。"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import networkx as nx

HUB_STEMS = {
    "index", "main", "app", "server", "utils", "util", "helper", "helpers",
    "common", "shared", "config", "constants", "types", "base", "core", "policy",
    "lib", "init", "__init__", "manage", "settings", "urls", "views", "models",
    "middleware", "errors", "error", "logger", "log",
}

def normalize_endpoint_path(raw: str) -> str:
    """将不同框架与运行时的路由表达式归一化到统一模板。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.startswith("tauri://"):
        return s.lower()
    if s.startswith(("http://", "https://")):
        parsed = urlparse(s)
        s = parsed.path or "/"
    s = s.split("?")[0].split("#")[0].strip()
    if not s.startswith("/"):
        s = "/" + s
    segs: list[str] = []
    for seg in s.split("/"):
        if not seg:
            continue
        if (
            seg.startswith(":")
            or (seg.startswith("<") and seg.endswith(">"))
            or (seg.startswith("{") and seg.endswith("}"))
            or (seg.startswith("[") and seg.endswith("]"))
            or (seg.startswith("${") and seg.endswith("}"))
            or re.fullmatch(r"\d+", seg)
            or re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", seg, re.I)
            or re.fullmatch(r"[A-Z]{2}[0-9][0-9A-Za-z]{7,}", seg)
            or re.fullmatch(r"[0-9a-f]{24,}", seg, re.I)
        ):
            segs.append("{param}")
        else:
            segs.append(seg.lower())
    return "/" + "/".join(segs) if segs else "/"


def _domain_stem(text: str) -> str:
    """仅使用项目中出现的标识符，保留原始词义。"""
    value = str(text or "").strip()
    if value.startswith("tauri://"):
        return value.removeprefix("tauri://")
    if value.startswith("/"):
        path = re.sub(r"^/(?:(?:api|rest)/)?(?:v\d+/)?", "", value)
        return next((part for part in path.split("/") if part and part != "{param}"), "")
    return Path(value).stem


def label_module_from_tokens(tokens: list[str], ui_labels: list[str] | None = None) -> str:
    for label in ui_labels or []:
        text = str(label).strip()
        if 2 <= len(text) <= 32 and "/" not in text and "|" not in text:
            return text
    for token in tokens:
        if token and token.lower() not in HUB_STEMS:
            return token[:80]
    return "未归类"


def _methods_compatible(fe_methods: set[str], be_methods: set[str]) -> bool:
    if not fe_methods or not be_methods:
        return True
    if "ANY" in fe_methods or "ANY" in be_methods:
        return True
    if fe_methods & be_methods:
        return True
    # HEAD 兼容 GET
    if "HEAD" in fe_methods and "GET" in be_methods:
        return True
    return False


def build_cross_verification(repo_graphs: list[dict[str, Any]], runtime_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行前端 × 后端 × 运行时 × 数据库四维交叉映证。"""
    rt = runtime_data or {}
    be_map: dict[tuple[str, str], dict[str, Any]] = {}
    fe_map: dict[tuple[str, str], dict[str, Any]] = {}
    rt_map: dict[tuple[str, str], dict[str, Any]] = {}
    db_tables: dict[str, dict[str, Any]] = {}

    # 1. 聚合白盒后端路由与数据库模型
    for g in repo_graphs:
        rrole = g.get("repo_role") or "backend"
        for route in g.get("backend_routes") or []:
            norm_p = normalize_endpoint_path(route.get("path", ""))
            if not norm_p or norm_p in ("/", "/api", "/api/"):
                continue
            bucket = be_map.setdefault((norm_p, str(route.get("method") or "ANY").upper()), {
                "path": norm_p,
                "methods": set(),
                "implementations": [],
                "query_keys": set(),
                "body_keys": set(),
                "status_codes": set(),
                "has_auth": False,
                "has_validation": False,
                "has_cache": False,
                "has_range": False,
                "has_fallback": False,
                "platforms": set(),
            })
            bucket["methods"].add(str(route.get("method") or "ANY").upper())
            bucket["platforms"].add(str(route.get("platform") or "http"))
            bucket["query_keys"].update(route.get("query_keys") or [])
            bucket["body_keys"].update(route.get("body_keys") or [])
            bucket["status_codes"].update(route.get("status_codes") or [])
            bucket["has_auth"] = bucket["has_auth"] or bool(route.get("has_auth"))
            bucket["has_validation"] = bucket["has_validation"] or bool(route.get("has_validation"))
            bucket["has_cache"] = bucket["has_cache"] or bool(route.get("has_cache"))
            bucket["has_range"] = bucket["has_range"] or bool(route.get("has_range"))
            bucket["has_fallback"] = bucket["has_fallback"] or bool(route.get("has_fallback"))
            bucket["implementations"].append({
                "file_path": route.get("file_path", ""),
                "line_number": route.get("line_number"),
                "method": route.get("method", "ANY"),
                "handler": route.get("handler", ""),
                "platform": route.get("platform", "http"),
                "repo_role": rrole,
                "conditions": route.get("conditions", []),
                "route_declaration": route.get("route_declaration"),
                "method_scope_complete": route.get("method_scope_complete"),
                "source_id": g.get("source_id"),
                "doc_summary": route.get("doc_summary", ""),
                "snippet": route.get("snippet", ""),
            })

        for model in g.get("db_models") or []:
            key = str(model.get("name") or "").lower()
            if not key:
                continue
            db_tables.setdefault(key, {**model, "repo_role": rrole})

        # 2. 聚合白盒前端 API 调用（过滤动态占位与开发态 HMR）
        for call in g.get("frontend_calls") or []:
            norm_p = normalize_endpoint_path(call.get("path", ""))
            if not norm_p or norm_p in ("/", "/api", "/api/", "/rest/v1/{dynamic}", "/rest/v1/{param}"):
                continue
            if norm_p.startswith(("/__hmr", "/__vite", "/__webpack", "/@vite", "/sockjs-node")):
                continue
            # 过滤纯误匹配的通用词（如 sb("foo") 不在真实表名或路由里且不是常见 REST path）
            if norm_p.startswith("/rest/v1/"):
                cand_tbl = norm_p[len("/rest/v1/"):].split("/")[0].lower()
                if cand_tbl not in db_tables and cand_tbl.rstrip("s") not in db_tables and call.get("raw_expr", "").startswith("from("):
                    continue
            bucket = fe_map.setdefault((norm_p, str(call.get("method") or "GET").upper()), {
                "path": norm_p,
                "methods": set(),
                "call_sites": [],
                "kinds": set(),
            })
            bucket["methods"].add(str(call.get("method") or "GET").upper())
            bucket["kinds"].add(str(call.get("kind") or "http"))
            bucket["call_sites"].append({
                "file_path": call.get("file_path", ""),
                "line_number": call.get("line_number"),
                "method": call.get("method", "GET"),
                "kind": call.get("kind", "http"),
                "repo_role": g.get("repo_role") or "frontend",
                "source_id": g.get("source_id"),
                "snippet": call.get("snippet", ""),
            })

    # 3. 聚合运行时网络抓包
    probe_by_path: dict[str, dict[str, Any]] = {}
    for pr in rt.get("probes") or []:
        np = normalize_endpoint_path(pr.get("path", ""))
        if np:
            probe_by_path[np] = pr

    for net in rt.get("network") or []:
        norm_p = normalize_endpoint_path(net.get("path", ""))
        if not norm_p or norm_p == "/":
            continue
        bucket = rt_map.setdefault((norm_p, str(net.get("method") or "GET").upper()), {
            "path": norm_p,
            "methods": set(),
            "statuses": set(),
            "query_keys": set(),
            "body_keys": set(),
            "response_keys": set(),
            "actions": set(),
            "errors": [],
        })
        bucket["methods"].add(str(net.get("method") or "GET").upper())
        st = net.get("status")
        if type(st) is int and 100 <= st <= 599:
            bucket["statuses"].add(st)
        bucket["query_keys"].update(net.get("query_keys") or [])
        bucket["body_keys"].update(net.get("body_keys") or [])
        bucket["response_keys"].update(net.get("response_keys") or [])
        if net.get("action_label"):
            bucket["actions"].add(str(net["action_label"]))
        if net.get("error"):
            bucket["errors"].append(str(net["error"]))

    # 4. 交叉映证前先收集所有已知表名，把模糊 sb()/rest/v1 误入项清理干净
    known_tbl_keys = set(db_tables.keys()) | {k.rstrip("s") for k in db_tables.keys()}
    for k in list(fe_map.keys()):
        if k[0].startswith("/rest/v1/"):
            tbl_seg = k[0][len("/rest/v1/"):].split("/")[0].lower()
            if tbl_seg not in known_tbl_keys and tbl_seg.rstrip("s") not in known_tbl_keys:
                fe_map.pop(k, None)

    all_paths = sorted(set(be_map.keys()) | set(fe_map.keys()) | set(rt_map.keys()))
    endpoints: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    counts = Counter()

    seen_methods = defaultdict(lambda: defaultdict(set))
    for side, groups in (("fe",fe_map), ("be",be_map), ("rt",rt_map)):
        for path, method in groups:
            seen_methods[path][side].add(method)
    for p, method in all_paths:
        be = be_map.get((p,method))
        fe = fe_map.get((p,method))
        rn = rt_map.get((p,method))
        probe = probe_by_path.get(p) if method == "GET" else None

        # Supabase /rest/v1/<table> 特殊对账 SQL 表
        db_match = None
        if p.startswith("/rest/v1/"):
            tbl_name = p[len("/rest/v1/"):].split("/")[0].lower()
            if tbl_name in db_tables:
                db_match = db_tables[tbl_name]
            elif tbl_name.rstrip("s") in db_tables:
                db_match = db_tables[tbl_name.rstrip("s")]

        has_be = bool(be or db_match)
        has_fe = bool(fe)
        has_rt = bool(rn)

        if has_fe and has_be and has_rt:
            status = "verified_triple"
            confidence = "high"
        elif has_fe and has_be:
            status = "verified_fe_be"
            confidence = "medium"
        elif has_be and has_rt:
            status = "verified_be_runtime"
            confidence = "medium"
        elif has_fe and has_rt:
            status = "verified_fe_runtime"
            confidence = "medium"
        elif has_be:
            status = "backend_only"
            confidence = "low"
        elif has_fe:
            status = "frontend_only"
            confidence = "low"
        else:
            status = "runtime_only"
            confidence = "medium"


        fe_methods = fe["methods"] if fe else set()
        be_methods = be["methods"] if be else set()
        rt_methods = rn["methods"] if rn else set()

        issue_notes: list[str] = []
        declared = seen_methods[p]["be"]
        if fe and declared and not _methods_compatible(fe_methods, declared):
            note = f"HTTP 方法不一致：前端调用 {sorted(fe_methods)}，后端声明 {sorted(declared)}"
            issue_notes.append(note)
            mismatches.append({"path": p, "kind": "method_mismatch", "detail": note})
        if rn:
            bad_codes = sorted(c for c in rn["statuses"] if c >= 400)
            if bad_codes:
                note = f"运行时观测到异常 HTTP 状态码：{bad_codes}"
                issue_notes.append(note)
                mismatches.append({"path": p, "kind": "runtime_http_error", "detail": note})
            if rn["errors"]:
                note = f"运行时网络请求失败：{rn['errors'][0]}"
                issue_notes.append(note)
                mismatches.append({"path": p, "kind": "runtime_net_error", "detail": note})
            if be and rn["query_keys"] and be["query_keys"]:
                clean_rt_q = {k.replace("[redacted]", "") for k in rn["query_keys"]}
                unknown_q = sorted(clean_rt_q - be["query_keys"])
                if unknown_q:
                    note = f"运行时传参未在后端静态解析中发现：{unknown_q[:6]}"
                    issue_notes.append(note)
                    mismatches.append({"path": p, "kind": "param_drift", "detail": note})
        if be and len(be["platforms"]) >= 2:
            # 检测多端部署（如 Cloudflare Functions vs Vercel API vs Node server）方法集是否一致
            by_plat: dict[str, set[str]] = defaultdict(set)
            for impl in be["implementations"]:
                by_plat[impl["platform"]].add(impl["method"])
            non_any = {pl: ms for pl, ms in by_plat.items() if "ANY" not in ms}
            if len(non_any) >= 2:
                method_sets = [frozenset(ms) for ms in non_any.values()]
                if len(set(method_sets)) > 1:
                    note = f"多端实现方法存在差异：{ {k: sorted(v) for k, v in non_any.items()} }"
                    issue_notes.append(note)
                    mismatches.append({"path": p, "kind": "multi_runtime_drift", "detail": note})

        # 同路径和不同方法、网络失败均不能计入一致来源。
        if rn and not _methods_compatible(rt_methods, declared or seen_methods[p]["fe"]):
            note = "运行时请求方法与源码不一致"
            issue_notes.append(note)
            mismatches.append({"path": p, "kind": "runtime_method_mismatch", "detail": note})
        if (not rn and seen_methods[p]["rt"] and not _methods_compatible(seen_methods[p]["rt"], declared or fe_methods)):
            issue_notes.append("当前路径的运行方法与声明不匹配")
        if issue_notes:
            status, confidence = "conflict", "low"
        elif method == "ANY" or (rn and not rn["statuses"]):
            status, confidence = "incomplete", "low"
        counts[status] += 1
        endpoints.append({
            "path": p, "method": method,
            "status": status,
            "confidence": confidence,
            "fe_methods": sorted(fe_methods),
            "be_methods": sorted(be_methods),
            "rt_methods": sorted(rt_methods),
            "rt_statuses": sorted(rn["statuses"]) if rn else [],
            "rt_actions": sorted(rn["actions"])[:8] if rn else [],
            "rt_response_keys": sorted(rn["response_keys"])[:12] if rn else [],
            "query_keys": sorted((be["query_keys"] if be else set()) | (rn["query_keys"] if rn else set()))[:12],
            "body_keys": sorted((be["body_keys"] if be else set()) | (rn["body_keys"] if rn else set()))[:12],
            "status_codes": sorted(be["status_codes"])[:10] if be else [],
            "has_auth": bool((be and be["has_auth"]) or (probe and probe.get("auth_required"))),
            "auth_probe": probe,
            "has_validation": bool(be and be["has_validation"]),
            "has_cache": bool(be and be["has_cache"]),
            "has_range": bool(be and be["has_range"]),
            "has_fallback": bool(be and be["has_fallback"]),
            "platforms": sorted(be["platforms"]) if be else (["supabase_sql"] if db_match else []),
            "implementations": (be["implementations"] if be else []) + (
                [{"file_path": db_match["file_path"], "line_number": db_match["line_number"], "method": "SQL", "handler": db_match["name"], "platform": "supabase_sql", "repo_role": db_match["repo_role"], "snippet": db_match.get("snippet", "")}]
                if db_match else []
            ),
            "call_sites": fe["call_sites"] if fe else [],
            "issues": issue_notes,
        })

    verified_total = counts["verified_triple"] + counts["verified_fe_be"] + counts["verified_be_runtime"] + counts["verified_fe_runtime"]
    total = len(endpoints)
    align_rate = round((verified_total / total) * 100, 1) if total else 0.0

    # 汇总跨端/数据库覆盖
    table_summary = []
    for key, tbl in sorted(db_tables.items()):
        fe_hit = any(
            ep["path"] in (f"/rest/v1/{key}", f"/rest/v1/{key}s")
            for ep in endpoints if ep["call_sites"]
        )
        table_summary.append({
            "name": tbl["name"],
            "repo_role": tbl["repo_role"],
            "kind": tbl.get("kind", "sql_table"),
            "file_path": tbl.get("file_path", ""),
            "line_number": tbl.get("line_number"),
            "fields_count": len(tbl.get("fields") or []),
            "fields": tbl.get("fields") or [],
            "relations": tbl.get("relations") or [],
            "fe_referenced": fe_hit,
        })

    return {
        "summary": {
            "total_endpoints": total,
            "verified_total": verified_total,
            "alignment_rate": align_rate,
            "verified_triple": counts["verified_triple"],
            "verified_fe_be": counts["verified_fe_be"],
            "verified_be_runtime": counts["verified_be_runtime"],
            "verified_fe_runtime": counts["verified_fe_runtime"],
            "backend_only": counts["backend_only"],
            "frontend_only": counts["frontend_only"],
            "runtime_only": counts["runtime_only"],
            "mismatch_count": len(mismatches),
            "conflict": counts["conflict"],
            "incomplete": counts["incomplete"],
            "db_tables_count": len(table_summary),
        },
        "endpoints": endpoints,
        "mismatches": mismatches,
        "db_tables": table_summary,
    }


def cluster_modules(
    repo_graphs: list[dict[str, Any]],
    cross_report: dict[str, Any],
    runtime_data: dict[str, Any] | None = None,
    git_insights: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按真实路由资源、数据实体和前端依赖图组织模块。"""
    merged_by_name: dict[str, dict[str, Any]] = {}

    def _bucket(name: str) -> dict[str, Any]:
        return merged_by_name.setdefault(name, {
            "module": name,
            "files": [],
            "endpoints": [],
            "tables": [],
            "ui_labels": [],
            "summaries": [],
        })

    for ep in cross_report.get("endpoints") or []:
        name = _domain_stem(ep["path"]) or "未归类"
        _bucket(name)["endpoints"].append(ep)
    for table in cross_report.get("db_tables") or []:
        _bucket(table["name"])["tables"].append(table)

    G = nx.Graph()
    unclassified_files: dict[tuple[int, str], dict[str, Any]] = {}

    for idx, g in enumerate(repo_graphs):
        role = g.get("repo_role") or "fullstack"
        for fm in g.get("files") or []:
            if not fm.get("ui_labels") and not (fm.get("is_frontend") and fm.get("summary")):
                continue
            node = (idx, fm["file_path"])
            unclassified_files[node] = {**fm, "repo_role": role}
            G.add_node(node)
        for src, dst in g.get("import_edges") or []:
            if (idx, src) in G and (idx, dst) in G:
                G.add_edge((idx, src), (idx, dst), weight=2.0)

    if len(G.nodes) > 0:
        if len(G.edges) > 0:
            comms = list(nx.community.louvain_communities(G, weight="weight", resolution=1.05, seed=42))
        else:
            comms = [{n} for n in G.nodes]
        for comm in comms:
            files = [unclassified_files[n] for n in sorted(comm)]
            labels = [label for f in files for label in f.get("ui_labels", [])]
            bucket = _bucket(label_module_from_tokens([_domain_stem(f["file_path"]) for f in files], labels))
            bucket["files"].extend(files)
            bucket["ui_labels"].extend(labels)
            bucket["summaries"].extend(f["summary"] for f in files if f.get("summary"))

    # 5. 整理去重并按业务权重排序
    modules: list[dict[str, Any]] = []
    for name, b in merged_by_name.items():
        if not b["endpoints"] and not b["tables"] and not b["files"]:
            continue
        uniq_files, seen_f = [], set()
        for f in b["files"]:
            fp = f.get("file_path", "")
            key = (f.get("source_id"), f.get("repo_role"), fp)
            if fp and key not in seen_f:
                seen_f.add(key)
                uniq_files.append(f)
        uniq_eps, seen_e = [], set()
        for ep in b["endpoints"]:
            ep_p = (ep.get("path", ""), ep.get("method"))
            if ep_p and ep_p not in seen_e:
                seen_e.add(ep_p)
                uniq_eps.append(ep)
        uniq_tbls, seen_t = [], set()
        for t in b["tables"]:
            tn = t.get("name", "")
            if tn and tn not in seen_t:
                seen_t.add(tn)
                uniq_tbls.append(t)
        label_counts = Counter(b["ui_labels"])
        uniq_sums = []
        for s in b["summaries"]:
            if s and s not in uniq_sums:
                uniq_sums.append(s)
        modules.append({
            "module": name,
            "file_count": len(uniq_files),
            "endpoint_count": len(uniq_eps),
            "table_count": len(uniq_tbls),
            "files": uniq_files,
            "endpoints": uniq_eps,
            "tables": uniq_tbls,
            "ui_labels": [k for k, _ in label_counts.most_common(12)],
            "summaries": uniq_sums[:8],
        })

    modules.sort(key=lambda m: (-(m["endpoint_count"] * 3 + m["table_count"] * 2 + min(m["file_count"], 12)), m["module"]))
    return modules
