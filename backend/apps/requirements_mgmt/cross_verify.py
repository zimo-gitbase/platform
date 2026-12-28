"""对照静态与运行时来源。历史 verified_* 代码仅表示来源组合，不表示业务验收通过。"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import networkx as nx
from .evidence_outcomes import contract_checks, network_outcome, expected_rule_outcome

HUB_STEMS = {
    "index", "main", "app", "server", "utils", "util", "helper", "helpers",
    "common", "shared", "config", "constants", "types", "base", "core", "policy",
    "lib", "init", "__init__", "manage", "settings", "urls", "views", "models",
    "middleware", "errors", "error", "logger", "log",
}

# Only a whole, supported placeholder segment can denote a route parameter.
# Regex routes, catch-alls and expressions spanning segments remain opaque.
_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_PARAM = re.compile(rf"(?::{_NAME}|\{{{_NAME}\}}|<({_NAME}):{_NAME}>|<{_NAME}>|"
                    rf"\{{{_NAME}:({_NAME})\}}|\[{_NAME}\]|\$\{{{_NAME}(?:\.{_NAME})*\}})")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_INT = re.compile(r"[0-9]+")
_HEX_ID = re.compile(r"[0-9a-f]{24,}", re.I)
_VIDEO_ID = re.compile(r"BV[0-9A-Za-z]{8,}")


def _path(raw: str) -> str:
    value = str(raw or "").strip()
    if not value or value.startswith("tauri://"):
        return value
    if value.startswith(("http://", "https://")):
        value = urlparse(value).path or "/"
    value = value.partition("?")[0].partition("#")[0]
    return "/" + value.strip("/")


def _parameter(seg: str) -> str:
    match = _PARAM.fullmatch(seg)
    if not match:
        return ""
    converter = (match.group(1) or match.group(2) or "param").lower()
    # Unknown custom converters and catch-alls must not be treated as arbitrary IDs.
    return converter if converter in {"param", "int", "uuid", "str", "slug"} else ""


def _id_kind(seg: str) -> str:
    for regex, kind in ((_INT, "int"), (_UUID, "uuid"), (_HEX_ID, "hex"), (_VIDEO_ID, "bvid")):
        if regex.fullmatch(seg):
            return kind
    return ""


def normalize_endpoint_path(raw: str) -> str:
    """归一化单段占位符，不折叠大小写、相邻字面量、跨段捕获或路径层级。"""
    path = _path(raw)
    if not path or path.startswith("tauri://"):
        return path
    return "/".join("{param}" if _parameter(s) or _id_kind(s) else s for s in path.split("/"))


_CAPTURED_KINDS = {"{id}": {"int", "hex"}, "{int}": {"int"}, "{hex}": {"hex"},
                   "{uuid}": {"uuid"}, "{bvid}": {"bvid"}}


def _capture_path(row):
    """Use a lexical type hint only if it preserves the captured path and its privacy."""
    raw = _path(row.get("path", ""))
    hint = _path(row.get("path_template", ""))
    if not hint:
        return raw
    left, right = raw.split("/"), hint.split("/")
    if len(left) != len(right):
        return raw
    for original, typed in zip(left, right):
        if original == typed:
            continue
        allowed = _CAPTURED_KINDS.get(original, {_id_kind(original)})
        candidate = _CAPTURED_KINDS.get(typed)
        if not candidate or not candidate <= allowed:
            return raw
    return hint


class _PathEvidence:
    """A redacted/display path is not proof of identity. Refuse ambiguous joins."""
    def __init__(self):
        self.forms = defaultdict(lambda: defaultdict(set))

    def add(self, raw, side, method):
        key = normalize_endpoint_path(raw)
        if "{param}" in key.split("/"):
            self.forms[key][side, method].add(tuple(_path(raw).split("/")))
        return key

    @staticmethod
    def _fits(decl, observed, side):
        for expected, actual in zip(decl, observed):
            if expected == actual:
                continue
            kind = _parameter(expected)
            if not kind:  # Includes numeric/UUID literals in declared routes.
                return False
            actual_kind = _parameter(actual)
            if side in {"rt", "probe"} and actual in _CAPTURED_KINDS:
                # The crawler collapses both integers and long hex IDs to {id}.
                options = _CAPTURED_KINDS[actual]
            else:
                options = {actual_kind or _id_kind(actual)}
            if kind in {"param", "str", "slug"}:
                continue
            if options != {kind}:  # An untyped template cannot prove a converter.
                return False
        return True

    def ambiguous(self, path, method, *, with_probe=False):
        groups = self.forms.get(path)
        if not groups:
            return False
        declarations = groups.get(("be", method)) or set().union(
            *(v for (side, _), v in groups.items() if side == "be")
        )
        sides = ("fe", "rt", "probe") if with_probe else ("fe", "rt")
        observations = [(side, x) for side in sides for x in groups.get((side, method), ())]
        # Multiple declarations differing only in the parameter's name are equivalent.
        shapes = {tuple(("parameter", _parameter(s)) if _parameter(s) else ("literal", s)
                        for s in d) for d in declarations}
        if len(shapes) > 1:
            return True
        if declarations:
            decl = next(iter(declarations))
            sampled = groups.get(("rt", method), ())
            for side, form in observations:
                if self._fits(decl, form, side):
                    continue
                # A generic caller plus a typed route is only corroborated when
                # there is at least one captured instance fitting BOTH patterns.
                if side == "fe" and any(self._fits(decl, x, "rt") and self._fits(form, x, "rt") for x in sampled):
                    continue
                return True
            return False
        frontend = groups.get(("fe", method), ())
        sampled = [(side, x) for side, x in observations if side != "fe"]
        if frontend and sampled and (
            not all(any(self._fits(f, x, side) for f in frontend) for side, x in sampled)
            or not all(any(self._fits(f, x, side) for side, x in sampled) for f in frontend)
        ):
            return True
        if len(observations) > 1:
            # Never unify different literal IDs (or a redacted runtime ID with
            # one specific literal) solely on the display template.
            for parts in zip(*(x for _, x in observations)):
                literals = {s for s in parts if _id_kind(s)}
                if literals and len(set(parts)) > 1 and not any(
                    side == "fe" and _parameter(s) for (side, _), s in zip(observations, parts)
                ):
                    return True
        return False


def _method(row):
    value = str(row.get("method") or "").strip().upper()
    return "ANY" if value in {"", "*", "?", "ANY", "ALL", "HTTP", "UNKNOWN", "UNSPECIFIED", "DYNAMIC"} else value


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


def build_cross_verification(repo_graphs: list[dict[str, Any]], runtime_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行前端 × 后端 × 运行时 × 数据库四维交叉映证。"""
    rt = runtime_data or {}
    be_map: dict[tuple[str, str], dict[str, Any]] = {}
    fe_map: dict[tuple[str, str], dict[str, Any]] = {}
    rt_map: dict[tuple[str, str], dict[str, Any]] = {}
    db_tables: dict[str, dict[str, Any]] = {}

    paths = _PathEvidence()
    open_scope: set[str] = set()
    contracts = defaultdict(list)  # (path, concrete method), never a substitute for an implementation
    deployment_methods = defaultdict(lambda: defaultdict(set))
    partial_deployments = defaultdict(set)

    # 1. 聚合白盒后端路由与数据库模型
    for g in repo_graphs:
        rrole = g.get("repo_role") or "backend"
        for contract in g.get("contracts") or []:
            verb = _method(contract)
            key = paths.add(contract.get("path", ""), "contract", verb)
            if key and verb != "ANY":
                contracts[key, verb].append({**contract, "source_id": g.get("source_id"),
                                              "commit": g.get("commit", ""),
                                              "source_version": g.get("commit", "")})
        for route in g.get("backend_routes") or []:
            method = _method(route)
            norm_p = paths.add(route.get("path", ""), "be", method)
            if method == "ANY" or route.get("method_scope_complete") is False or g.get("truncated") or g.get("unreadable"):
                open_scope.add(norm_p)
            if not norm_p or norm_p in ("/", "/api", "/api/"):
                continue
            platform = route.get("platform") or "http"
            deployment_methods[norm_p][platform].add(method)
            if method == "ANY" or route.get("method_scope_complete") is not True or g.get("truncated") or g.get("unreadable"):
                partial_deployments[norm_p].add(platform)
            bucket = be_map.setdefault((norm_p, method), {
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
            bucket["methods"].add(method)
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
                "method": method,
                "handler": route.get("handler", ""),
                "platform": route.get("platform", "http"),
                "repo_role": rrole,
                "conditions": [{**rule, "expected_outcome": expected_rule_outcome(rule)}
                               for rule in route.get("conditions", [])],
                "service_facts": route.get("service_facts", []),
                "service_gaps": route.get("service_gaps", []),
                "route_declaration": route.get("route_declaration"),
                "method_scope_complete": route.get("method_scope_complete"),
                "source_id": g.get("source_id"),
                "commit": g.get("commit", ""),
                "file_version": g.get("digests", {}).get(route.get("file_path", ""), ""),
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
            method = _method(call)
            norm_p = paths.add(call.get("path", ""), "fe", method)
            if not norm_p or norm_p in ("/", "/api", "/api/", "/rest/v1/{dynamic}", "/rest/v1/{param}"):
                continue
            if norm_p.startswith(("/__hmr", "/__vite", "/__webpack", "/@vite", "/sockjs-node")):
                continue
            # 过滤纯误匹配的通用词（如 sb("foo") 不在真实表名或路由里且不是常见 REST path）
            if norm_p.startswith("/rest/v1/"):
                cand_tbl = norm_p[len("/rest/v1/"):].split("/")[0].lower()
                if cand_tbl not in db_tables and cand_tbl.rstrip("s") not in db_tables and call.get("raw_expr", "").startswith("from("):
                    continue
            bucket = fe_map.setdefault((norm_p, method), {
                "path": norm_p,
                "methods": set(),
                "call_sites": [],
                "kinds": set(),
            })
            bucket["methods"].add(method)
            bucket["kinds"].add(str(call.get("kind") or "http"))
            bucket["call_sites"].append({
                "file_path": call.get("file_path", ""),
                "line_number": call.get("line_number"),
                "method": method,
                "kind": call.get("kind", "http"),
                "repo_role": g.get("repo_role") or "frontend",
                "source_id": g.get("source_id"),
                "snippet": call.get("snippet", ""),
                "commit": g.get("commit", ""),
                "file_version": g.get("digests", {}).get(call.get("file_path", ""), ""),
                **{key: call[key] for key in ("call_chain", "source_anchor", "caller") if key in call},
            })

    # 3. 聚合运行时网络抓包
    probe_by_path = defaultdict(list)
    for pr in rt.get("probes") or []:
        np = paths.add(pr.get("path", ""), "probe", str(pr.get("method", "GET")).upper())
        # The crawler's auth probe is GET-only; never bind an explicit different
        # method (or a redacted ID of uncertain identity) to that operation.
        if np and str(pr.get("method", "GET")).upper() == "GET":
            probe_by_path[np].append(pr)

    for ordinal, net in enumerate(rt.get("network") or [], 1):
        if net.get("same_origin") is False:
            continue
        method = _method(net)
        captured = _capture_path(net)
        norm_p = paths.add(captured, "rt", method)
        if not norm_p or norm_p == "/":
            continue
        bucket = rt_map.setdefault((norm_p, method), {
            "path": norm_p,
            "methods": set(),
            "statuses": set(),
            "unknown_status": False,
            "contract_gaps": [],
            "observations": [],
            "query_keys": set(),
            "body_keys": set(),
            "response_keys": set(),
            "actions": set(),
            "errors": [],
        })
        bucket["methods"].add(method)
        observation = network_outcome(net, ordinal)
        st = observation.get("http_status")
        bucket["observations"].append(observation)
        if st is not None:
            bucket["statuses"].add(st)
            # Every request carries its own observed fields/status. Never fuse
            # differing response shapes or pick one of competing contract versions.
            applicable_path = [spec for spec in contracts.get((norm_p, method), ())
                               if paths._fits(_path(spec["path"]).split("/"), captured.split("/"), "rt")]
            for category, kind, detail, selected in contract_checks(observation, applicable_path):
                bucket["contract_gaps"].append(dict(category=category, kind=kind, detail=detail,
                    request_id=observation["request_id"], request_ordinal=ordinal,
                    contract_sources=[{k: spec.get(k) for k in ("source_id", "commit", "file_path", "line_number")}
                                      for spec in selected]))
        else:
            bucket["unknown_status"] = True
        bucket["query_keys"].update(observation.get("query_keys") or [])
        bucket["body_keys"].update(observation.get("body_keys") or [])
        bucket["response_keys"].update(observation.get("response_keys") or [])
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
        probe = None
        if method == "GET" and len(probe_by_path[p]) == 1 and not paths.ambiguous(p, method, with_probe=True):
            probe = probe_by_path[p][0]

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

        # An operation is identified by BOTH method and path. A neighbouring
        # method never supplies parameters, observations or successful outcomes.
        conflicts: list[str] = []
        unknown: list[str] = []
        notes: list[str] = []
        declared = seen_methods[p]["be"]
        ambiguous_path = paths.ambiguous(p, method)

        def conflict(kind, message):
            conflicts.append(message)
            mismatches.append({"path": p, "method": method, "kind": kind, "detail": message})

        if ambiguous_path:
            unknown.append("参数路径经归一化后不能唯一对应同一声明，不能据此确认一致")
        if method == "ANY":
            unknown.append("未获得确定的方法，不与同路径的具体方法合并")
        # Implicit HEAD/OPTIONS support depends on the framework and deployment.
        elif not ambiguous_path and method not in declared and declared and (fe or rn):
            if p in open_scope or method in {"HEAD", "OPTIONS"}:
                notes.append(f"后端已识别 {sorted(declared)}，尚未确定是否声明 {method}")
            else:
                kind = "method_mismatch" if fe else "runtime_method_mismatch"
                conflict(kind, f"{method} 与本次静态扫描所见的方法声明 {sorted(declared)} 不一致")

        if not ambiguous_path and be:
            # A method declared on one platform but expressly excluded by another
            # complete method set is drift; partial handlers are not proof of drift.
            peers = deployment_methods[p]
            complete = {k: v for k, v in peers.items() if k not in partial_deployments[p]}
            if any(method in v for v in complete.values()) and any(method not in v for v in complete.values()):
                detail = {k: sorted(v) for k, v in sorted(complete.items())}
                conflict("multi_runtime_drift", f"{method} 在不同平台的完整方法声明中不一致：{detail}")
        if rn:
            if not ambiguous_path:
                for finding in rn["contract_gaps"]:
                    if finding["category"] == "contradiction":
                        conflict(finding["kind"], finding["detail"])
                        mismatches[-1].update({k: finding[k] for k in ("request_id","request_ordinal","contract_sources")})
                    else:
                        unknown.append(finding["detail"])
            # Failure of a request is evidence in its own right, not proof of the
            # business outcome. A documented rejection is not a source contradiction.
            expected = be["status_codes"] if be else set()
            errors = sorted(c for c in rn["statuses"] if c >= 500 or (c == 405 and c not in expected and (be or fe)))
            if errors:
                conflict("runtime_http_error", f"{method} 运行时返回 HTTP {errors}，未验证成功行为")
            rejected = sorted(c for c in rn["statuses"] if 400 <= c < 500 and c not in errors)
            if rejected:
                unknown.append(f"观测到 HTTP {rejected}，拒绝原因与触发条件待核实")
            if rn["unknown_status"] or any(c < 200 or 300 <= c < 400 for c in rn["statuses"]):
                unknown.append("有请求未取得最终的成功或拒绝响应，不能据此确认执行结果")
            if rn["errors"]:
                if all("ERR_ABORTED" in err for err in rn["errors"]):
                    unknown.append("运行时有请求被中止，原因与最终结果未确认")
                else:
                    conflict("runtime_net_error", f"{method} 运行时网络请求失败：{next(e for e in rn['errors'] if 'ERR_ABORTED' not in e)}")
            if be:
                for field, label in (("query_keys", "查询"), ("body_keys", "请求体")):
                    # Static extraction lists fields read by the parser, not an
                    # exhaustive contract; extra request fields are a review gap.
                    observed = {k.removesuffix("[redacted]") for k in rn[field]}
                    extra = sorted(observed - be[field])
                    if be[field] and extra:
                        unknown.append(f"运行时{label}字段未在该方法的静态读取中定位：{extra[:6]}；是否允许待确认")

        if conflicts:
            status, confidence = "conflict", "low"
        elif unknown:
            status, confidence = "incomplete", "low"
        issue_notes = conflicts + unknown + notes
        counts[status] += 1
        endpoints.append({
            "path": p, "method": method,
            "path_ambiguous": ambiguous_path,
            "status": status,
            "confidence": confidence,
            "fe_methods": sorted(fe_methods),
            "be_methods": sorted(be_methods),
            "rt_methods": sorted(rt_methods),
            "rt_statuses": sorted(rn["statuses"]) if rn else [],
            "rt_actions": sorted(rn["actions"])[:8] if rn else [],
            "rt_response_keys": sorted(rn["response_keys"])[:12] if rn else [],
            "rt_response_keys_semantics": "union_of_observed_key_names_only",
            "runtime_observations": rn["observations"] if rn else [],
            "runtime_contract_findings": rn["contract_gaps"] if rn and not ambiguous_path else [],
            "business_verified": False,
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
