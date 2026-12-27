"""前后端 × 运行时 × 数据层交叉映证引擎 + NetworkX Louvain 多信号模块聚类。

核心能力：
1. 路径归一化：把 `:id` / `<int:id>` / `[slug]` / `${x}` / `/123` / `BV...` 归一化为 `{param}`，
   打通前后端异构路由写法（如 Cloudflare Functions、Vercel API、Node http、Django、FastAPI、Spring、Go）；
2. 三方交叉映证：
   - verified_triple：前端调用 + 后端实现 + 运行时抓包三方均实证（置信度 high）；
   - verified_fe_be：前端调用 + 后端实现静态闭合（置信度 medium）；
   - verified_be_runtime / verified_fe_runtime：运行时与一端闭合（置信度 medium）；
   - backend_only / frontend_only / runtime_only：孤儿/隐藏/外部/Mock 候选（置信度 low）；
   - contract_mismatches：HTTP 方法不一致、参数键不对齐、多端部署实现漂移、运行时 4xx/5xx；
3. SQL/Supabase 表与 Tauri IPC 交叉映证；
4. 多信号加权图 + Louvain 社区发现自动模块聚类（剥离公共工具 hub，固定随机种子确保可复现）。
"""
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

DOMAIN_LEXICON: list[tuple[tuple[str, ...], str]] = [
    (("theme", "themeimport", "skin", "wallpaper", "appearance", "style", "color", "sky"), "主题与外观"),
    (("lyric", "lyrics", "lrc", "subtitle", "caption"), "歌词与字幕"),
    (("search", "hotsearch", "query", "suggest"), "搜索与热搜"),
    (("cache", "warm", "offline", "sw", "preload", "prefetch", "storage"), "离线缓存与预热"),
    (("candidate", "source", "mirror", "switch", "fallback"), "换源与候选版本"),
    (("discover", "recommend", "explore", "rank", "chart", "feed", "anime", "bangumi", "ost", "acg"), "发现与每日推荐"),
    (("ai", "llm", "chat", "assistant", "agent", "prompt", "gpt"), "AI 智能助手"),
    (("playlist", "playlisttrack", "playlisttracks", "mine", "favorite", "fav", "like", "collection", "library", "songlist"), "歌单与个人收藏"),
    (("parse", "import", "importjob", "importjobs", "resolve", "extract"), "链接解析与歌单导入"),
    (("audio", "stream", "play", "player", "playback", "playbackstate", "playhistory", "playfailure", "playfailures", "media", "track", "tracks", "music", "song"), "音频播放与流媒体"),
    (("auth", "login", "logout", "register", "signup", "password", "token", "jwt", "session", "oauth", "rbac", "role", "user", "account", "member"), "账号认证与权限"),
    (("setting", "settings", "usersetting", "usersettings", "pref", "preference", "profile", "option", "sync", "supabase", "cloud", "backup", "restore", "export", "audit", "auditreport", "auditreports"), "云端同步与系统设置"),
    (("order", "cart", "checkout", "pay", "payment", "billing", "invoice", "refund", "coupon"), "订单与支付"),
    (("product", "item", "sku", "catalog", "inventory", "goods"), "商品与库存"),
    (("notify", "notification", "mail", "email", "sms", "push", "webhook", "message", "alert"), "消息与通知"),
    (("file", "upload", "download", "oss", "s3", "bucket", "image", "avatar"), "文件与媒体存储"),
    (("report", "analytics", "metric", "dashboard", "stats", "monitor", "health"), "报表统计与监控"),
    (("car", "android", "ios", "mobile", "desktop", "tauri", "capacitor", "native", "electron"), "多端原生适配"),
    (("task", "job", "cron", "queue", "worker", "schedule", "pipeline"), "后台任务与调度"),
    (("requirement", "testcase", "defect", "bug", "plan", "execution", "trace", "coverage"), "测试与质量管理"),
    (("admin", "system", "tenant", "org", "department"), "系统管理"),
]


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
            or re.fullmatch(r"BV[0-9A-Za-z]{8,}", seg)
            or re.fullmatch(r"[0-9a-f]{24,}", seg, re.I)
        ):
            segs.append("{param}")
        else:
            segs.append(seg.lower())
    return "/" + "/".join(segs) if segs else "/"


def _domain_stem(text: str) -> str:
    """从文件路径或路由中提取有业务辨识度的主干词。"""
    s = str(text or "").strip().lower()
    if s.startswith("tauri://"):
        cmd = s[len("tauri://"):]
        if any(k in cmd for k in ("play", "pause", "stop", "seek", "load", "muted", "rate", "audio", "track", "meta", "next")):
            return "audio"
        cmd = re.sub(r"^[a-z]{1,4}_[a-z]{1,4}_", "", cmd)
        cmd = re.sub(r"_cmd$", "", cmd)
        return cmd.split("_")[0] or "desktop"
    if s.startswith("/rest/v1/"):
        return s[len("/rest/v1/"):].split("/")[0].rstrip("s")
    if s.startswith("/"):
        cleaned = re.sub(r"^/(?:api/)?(?:v\d+/)?", "", s).strip("/")
        first = cleaned.split("/")[0] if cleaned else ""
        return re.sub(r"[^a-z0-9]", "", first).rstrip("s") if first and first != "{param}" else ""
    stem = Path(s).stem.lower()
    stem = re.sub(r"^(bm|app|use|page|view|mod|api|service|handler|controller)[-_.]?", "", stem)
    stem = re.sub(r"[-_.](test|spec|service|view|controller|api|route|routes|handler|migration|schema)$", "", stem)
    stem = re.sub(r"[^a-z0-9]", "", stem)
    if not stem or stem in HUB_STEMS:
        return ""
    return stem.rstrip("s") if len(stem) > 4 else stem


def label_module_from_tokens(tokens: list[str], ui_labels: list[str] | None = None) -> str:
    """根据领域词表与 UI 中文标签生成直观中文模块名。"""
    low_tokens = [re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(t).lower()) for t in tokens if t]
    joined = " ".join(low_tokens)
    best_label = ""
    best_score = 0
    for kws, cn in DOMAIN_LEXICON:
        score = 0
        for kw in kws:
            for tk in low_tokens:
                if tk == kw:
                    score += 3
                elif len(kw) >= 4 and kw in tk:
                    score += 2
                elif len(kw) >= 3 and re.search(rf"\b{re.escape(kw)}\b", joined):
                    score += 1
        if score > best_score:
            best_score = score
            best_label = cn
    if best_label:
        return best_label
    # 无词表命中时优先使用出现频率最高的短中文 UI 标签
    if ui_labels:
        for lbl in ui_labels:
            clean = str(lbl).strip()
            if 2 <= len(clean) <= 10 and re.search(r"[\u4e00-\u9fff]{2,}", clean):
                return clean
    for tk in tokens:
        s = str(tk).strip()
        if s and s.lower() not in HUB_STEMS and len(s) >= 2 and s != "{param}":
            return s.replace("_", " ").replace("-", " ").title()[:24]
    return "基础与横切能力"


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
    be_map: dict[str, dict[str, Any]] = {}
    fe_map: dict[str, dict[str, Any]] = {}
    rt_map: dict[str, dict[str, Any]] = {}
    db_tables: dict[str, dict[str, Any]] = {}

    # 1. 聚合白盒后端路由与数据库模型
    for g in repo_graphs:
        rrole = g.get("repo_role") or "backend"
        for route in g.get("backend_routes") or []:
            norm_p = normalize_endpoint_path(route.get("path", ""))
            if not norm_p or norm_p in ("/", "/api", "/api/"):
                continue
            bucket = be_map.setdefault(norm_p, {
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
            bucket = fe_map.setdefault(norm_p, {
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
        bucket = rt_map.setdefault(norm_p, {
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
        if k.startswith("/rest/v1/"):
            tbl_seg = k[len("/rest/v1/"):].split("/")[0].lower()
            if tbl_seg not in known_tbl_keys and tbl_seg.rstrip("s") not in known_tbl_keys:
                fe_map.pop(k, None)

    all_paths = sorted(set(be_map.keys()) | set(fe_map.keys()) | set(rt_map.keys()))
    endpoints: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    counts = Counter()

    for p in all_paths:
        be = be_map.get(p)
        fe = fe_map.get(p)
        rn = rt_map.get(p)
        probe = probe_by_path.get(p)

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

        counts[status] += 1

        fe_methods = fe["methods"] if fe else set()
        be_methods = be["methods"] if be else ({"GET", "POST", "PATCH", "DELETE"} if db_match else set())
        rt_methods = rn["methods"] if rn else set()

        issue_notes: list[str] = []
        if has_fe and has_be and not _methods_compatible(fe_methods, be_methods):
            note = f"HTTP 方法不一致：前端调用 {sorted(fe_methods)}，后端声明 {sorted(be_methods)}"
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

        endpoints.append({
            "path": p,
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
            "implementations": (be["implementations"][:6] if be else []) + (
                [{"file_path": db_match["file_path"], "line_number": db_match["line_number"], "method": "SQL", "handler": db_match["name"], "platform": "supabase_sql", "repo_role": db_match["repo_role"], "snippet": db_match.get("snippet", "")}]
                if db_match else []
            ),
            "call_sites": fe["call_sites"][:6] if fe else [],
            "issues": issue_notes,
        })

    verified_total = counts["verified_triple"] + counts["verified_fe_be"] + counts["verified_be_runtime"] + counts["verified_fe_runtime"]
    total = len(endpoints)
    align_rate = round((verified_total / total) * 100, 1) if total else 0.0

    # 汇总跨端/数据库覆盖
    table_summary = []
    for key, tbl in sorted(db_tables.items()):
        fe_hit = any(
            ep["path"].startswith(f"/rest/v1/{key}") or ep["path"].startswith(f"/rest/v1/{key}s")
            for ep in endpoints if ep["call_sites"]
        )
        table_summary.append({
            "name": tbl["name"],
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
            "db_tables_count": len(table_summary),
        },
        "endpoints": endpoints,
        "mismatches": mismatches[:80],
        "db_tables": table_summary[:80],
    }


def _classify_item_module(tokens: list[str], ui_labels: list[str] | None = None) -> str:
    """将单个端点/数据表/业务文件直接归入语义最匹配的业务模块（未命中返回空串交由图聚类）。"""
    low_tokens = [re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(t).lower()) for t in tokens if t]
    joined = " ".join(low_tokens)
    best_label = ""
    best_score = 0
    for kws, cn in DOMAIN_LEXICON:
        score = 0
        for kw in kws:
            for tk in low_tokens:
                if tk == kw:
                    score += 4
                elif len(kw) >= 4 and kw in tk:
                    score += 2
                elif len(kw) >= 4 and kw in joined:
                    score += 1
        if score > best_score:
            best_score = score
            best_label = cn
    return best_label if best_score >= 2 else ""


def _endpoint_domain_tokens(ep: dict[str, Any]) -> list[str]:
    path = str(ep.get("path") or "")
    if path.startswith("tauri://"):
        return ["tauri", "desktop", "native", "audio"]
    if path.startswith("/rest/v1/"):
        tbl = path[len("/rest/v1/"):].split("/")[0].lower()
        return [tbl, tbl.replace("_", ""), *tbl.split("_")]
    slug = re.sub(r"^/(?:api/)?(?:v\d+/)?", "", path).strip("/")
    parts = [p for p in re.split(r"[/\-_]", slug) if p and p != "{param}"]
    return parts


def cluster_modules(
    repo_graphs: list[dict[str, Any]],
    cross_report: dict[str, Any],
    runtime_data: dict[str, Any] | None = None,
    git_insights: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按「业务语义精准归类优先 + Louvain 图聚类兜底」组织功能模块，杜绝多路由分发器把全项目塌缩成一团。"""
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

    # 1. 端点逐条归入各自真实业务域（避免 server.mjs 把 search/parse/lyric/audio 粘进同一个社区）
    unclassified_eps: list[dict[str, Any]] = []
    for ep in cross_report.get("endpoints") or []:
        toks = _endpoint_domain_tokens(ep)
        mod_name = _classify_item_module(toks)
        if mod_name:
            _bucket(mod_name)["endpoints"].append(ep)
        else:
            unclassified_eps.append(ep)

    # 2. 数据表逐表归入各自真实业务域
    unclassified_tbls: list[dict[str, Any]] = []
    for tbl in cross_report.get("db_tables") or []:
        tname = str(tbl.get("name") or "")
        toks = [tname.lower(), tname.lower().replace("_", ""), *tname.lower().split("_")]
        mod_name = _classify_item_module(toks)
        if mod_name:
            _bucket(mod_name)["tables"].append(tbl)
        else:
            unclassified_tbls.append(tbl)

    # 3. 源码文件归类：优先按路径/文件名语义归入业务模块；纯多端外壳归入「多端原生适配」；未命中再走 Louvain 聚类
    ignore_noise_files = re.compile(
        r"^(build|deploy|make|pack|sync|mock|probe|feature|header|delegate|multiplatform|mainview|appdelegate)[-_]?",
        re.I,
    )
    G = nx.Graph()
    unclassified_files: dict[str, dict[str, Any]] = {}

    for g in repo_graphs:
        role = g.get("repo_role") or "fullstack"
        for fm in g.get("files") or []:
            fp = fm["file_path"]
            stem = Path(fp).stem.lower()
            parts_low = [p.lower() for p in Path(fp).parts]
            if stem in HUB_STEMS or fp.startswith(("tools/", "scripts/")) or ignore_noise_files.search(stem):
                continue
            if any(seg in ("app-android", "app-ios", "app-car", "desktop", "src-tauri", "native-ui") for seg in parts_low):
                b = _bucket("多端原生适配")
                b["files"].append(fm)
                b["ui_labels"].extend(fm.get("ui_labels") or [])
                if fm.get("summary"):
                    b["summaries"].append(fm["summary"])
                continue
            clean_stem = re.sub(r"^(bm|app|use|page|view|mod|api|service|handler|controller)[-_.]?", "", stem)
            toks = [clean_stem, *re.split(r"[/\-_.]", fp.lower())]
            mod_name = _classify_item_module(toks)
            if mod_name:
                b = _bucket(mod_name)
                b["files"].append(fm)
                b["ui_labels"].extend(fm.get("ui_labels") or [])
                if fm.get("summary"):
                    b["summaries"].append(fm["summary"])
            else:
                unclassified_files[fp] = {**fm, "repo_role": role}
                G.add_node(f"file:{fp}", kind="file", fp=fp)

        for src, dst in g.get("import_edges") or []:
            if src in unclassified_files and dst in unclassified_files:
                G.add_edge(f"file:{src}", f"file:{dst}", weight=2.0)

    # 4. 对未命中业务词表的孤立项跑确定性 Louvain 聚类，并收拢单文件碎片
    for ep in unclassified_eps:
        nid = f"api:{ep['path']}"
        G.add_node(nid, kind="api", ep=ep)
    for tbl in unclassified_tbls:
        nid = f"table:{tbl['name']}"
        G.add_node(nid, kind="table", tbl=tbl)

    if len(G.nodes) > 0:
        if len(G.edges) > 0:
            comms = list(nx.community.louvain_communities(G, weight="weight", resolution=1.05, seed=42))
        else:
            comms = [{n} for n in G.nodes]
        for comm in comms:
            c_files, c_eps, c_tbls, c_toks, c_labels = [], [], [], [], []
            for nid in sorted(comm):
                data = G.nodes[nid]
                if data["kind"] == "file":
                    fm = unclassified_files[data["fp"]]
                    c_files.append(fm)
                    c_toks.append(_domain_stem(fm["file_path"]))
                    c_labels.extend(fm.get("ui_labels") or [])
                elif data["kind"] == "api":
                    c_eps.append(data["ep"])
                    c_toks.append(_domain_stem(data["ep"]["path"]))
                else:
                    c_tbls.append(data["tbl"])
                    c_toks.append(_domain_stem(data["tbl"]["name"]))
            # 没有任何 API / 数据表的零散单文件直接归入「基础支撑与其它」，不制造碎片模块
            if not c_eps and not c_tbls and len(c_files) <= 1:
                continue
            mod_name = label_module_from_tokens(c_toks, c_labels)
            b = _bucket(mod_name)
            b["files"].extend(c_files)
            b["endpoints"].extend(c_eps)
            b["tables"].extend(c_tbls)
            b["ui_labels"].extend(c_labels)

    # 5. 整理去重并按业务权重排序
    modules: list[dict[str, Any]] = []
    for name, b in merged_by_name.items():
        if not b["endpoints"] and not b["tables"] and not b["files"]:
            continue
        uniq_files, seen_f = [], set()
        for f in b["files"]:
            fp = f.get("file_path", "")
            if fp and fp not in seen_f:
                seen_f.add(fp)
                uniq_files.append(f)
        uniq_eps, seen_e = [], set()
        for ep in b["endpoints"]:
            ep_p = ep.get("path", "")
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
            "files": uniq_files[:30],
            "endpoints": uniq_eps[:40],
            "tables": uniq_tbls[:20],
            "ui_labels": [k for k, _ in label_counts.most_common(12)],
            "summaries": uniq_sums[:8],
        })

    modules.sort(key=lambda m: (-(m["endpoint_count"] * 3 + m["table_count"] * 2 + min(m["file_count"], 12)), m["module"]))
    return modules[:24]
