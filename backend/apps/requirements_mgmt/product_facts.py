"""Run-local, versioned observations. No requirement history or inferred test outcomes."""
from collections import defaultdict
import hashlib
import json
import re

from .conditions import describe
from .cross_verify import normalize_endpoint_path


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def operations_from_json(text, path):
    """Extract only public operation metadata. Never follow references or ingest examples."""
    try:
        spec = json.loads(text)
    except (ValueError, RecursionError):
        return []
    if not isinstance(spec, dict) or not (spec.get("openapi") or spec.get("swagger")):
        return []
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return []
    result = []
    for route, ops in paths.items():
        if not isinstance(ops, dict) or not route.startswith("/"):
            continue
        for method, op in ops.items():
            if method not in ("get", "post", "put", "patch", "delete", "head", "options") or not isinstance(op, dict):
                continue
            params = [p for group in (ops.get("parameters"), op.get("parameters"))
                      if isinstance(group, list) for p in group if isinstance(p, dict)]
            responses = op.get("responses")
            result.append({"file_path": path, "path": route, "method": method.upper(),
                           "required": sorted({p["name"] for p in params if p.get("required") is True
                                               and isinstance(p.get("name"), str)}),
                           "required_query": sorted({p["name"] for p in params if p.get("in")=="query"
                                                    and p.get("required") is True and isinstance(p.get("name"),str)}),
                           "responses": sorted(responses) if isinstance(responses, dict) else [],
                           "summary": str(op.get("summary") or "")[:140]})
    return result


TEST_CALL = re.compile(r"""\b(?:client|request|api|http|axios)\.(get|post|put|patch|delete|head)\(\s*['"](/[^'"\s]+)['"]""", re.I)


def test_references(text, path):
    return [{"file_path": path, "line_number": i, "method": m[1].upper(), "path": m[2].split("?")[0]}
            for i, line in enumerate(text.splitlines(), 1)
            if not line.lstrip().startswith(("#", "//"))
            for m in TEST_CALL.finditer(line)]


def build_index(graphs, runtime, drafts, report, run_id):
    """Fact id identifies a location/observation. Version tracks file or observation changes."""
    records = {}
    routes = defaultdict(list)
    files = defaultdict(list)
    tables = defaultdict(list)
    rules = defaultdict(list)
    gaps = []

    def add(kind, ref, detail, *, graph=None, row=None, action=None):
        row = row or {}
        source = (graph or {}).get("source_id", "runtime")
        path = row.get("file_path", "")
        pos = f"{path}:{row['line_number']}" if row.get("line_number") else path
        if pos:
            ref = f"{source} · {pos}"
        identity = [source, kind, ref, action, detail]
        key = digest(identity)[:20]
        data = {"id": key, "kind": kind, "ref": ref, "detail": detail,
                "version": (graph or {}).get("digests", {}).get(path) or digest(identity),
                "commit": (graph or {}).get("commit", ""), "links": []}
        if action:
            data["operation"] = " ".join(action)
            routes[action[1]].append((action[0], key))
        if path:
            files[(source, path)].append(key)
        records.setdefault(key, data)
        return key

    for g in graphs:
        if g.get("truncated"):
            gaps.append(f"{g['source_name']} 达到文件扫描上限")
        if g.get("unreadable"):
            gaps.append(f"{g['source_name']} 有 {g['unreadable']} 个文件未读取")
        for collection, label in (("backend_routes", "后端声明"), ("frontend_calls", "前端调用"),
                                  ("contracts", "接口契约"), ("test_references", "测试调用")):
            for r in g.get(collection, []):
                method = str(r.get("method") or "ANY").upper()
                route = normalize_endpoint_path(r["path"])
                detail = f"{method} {route}"
                if collection == "contracts":
                    detail += f" · {r['summary']} · 必填 {r['required']} · 声明响应 {r['responses']}"
                if collection == "test_references":
                    detail += " · 仅定位调用，未执行"
                key = add(label, "", detail, graph=g, row=r, action=(method, route))
                if r.get("route_declaration"):
                    declaration = r["route_declaration"]
                    add("路由声明", "", detail, graph=g, row=declaration, action=(method, route))
                    if r.get("method_scope_complete") is False:
                        gap = f"{route}：处理函数 {r.get('handler')} 的完整 HTTP 方法范围未证实"
                        if gap not in gaps:
                            gaps.append(gap)
                if collection == "contracts":
                    records[key]["responses"] = r["responses"]
                    records[key]["required_query"] = r.get("required_query", [])
                for rule in r.get("conditions", []):
                    key = add("源码分支", "", describe(rule), graph=g, row={**r,**rule})
                    records[key]["operation"] = f"{method} {route}"
                    rules[method,route,describe(rule)].append(key)
        for t in g.get("tests", []):
            add("测试定义", "", t["name"], graph=g, row=t)
        for f in g.get("files", []):
            for label in f.get("ui_labels", []):
                add("界面声明", "", label, graph=g, row=f)
        for view in g.get("ui_views", []):
            add("页面入口", "", view["name"], graph=g, row=view)
        for table in g.get("db_models", []):
            name = table["name"]
            key = add("数据结构", "", name + " · " + "、".join(f["name"] for f in table["fields"]),
                      graph=g, row=table)
            tables[name.lower()].append(key)

    for i, item in enumerate(runtime.get("network", []), 1):
        route = normalize_endpoint_path(item.get("path", ""))
        method = str(item.get("method") or "ANY").upper()
        status = item.get("status")
        state = status if type(status) is int and 100 <= status <= 599 else "未知"
        key = add("网络观察", f"请求 {i}", f"{method} {route} · 响应 {state} · {item.get('action_label') or '动作未知'}",
            action=(method, route))
        records[key]["http_status"] = state if type(state) is int else None
        if isinstance(item.get("query_keys"),list):
            records[key]["query_keys"] = item["query_keys"]
    for page in runtime.get("ax", []):
        labels = [str(s)[:60] for k in ("headings", "buttons") for s in page.get(k, [])]
        add("页面观察", str(page.get("signature") or "入口"), " · ".join(labels) or "未读到标题和按钮")
    for tr in runtime.get("transitions", []):
        ref = f"{tr.get('from_sig')} → {tr.get('to_sig')}"
        action = str(tr.get("action") or "未知动作")
        for req in tr.get("apis") or [{}]:
            pair = (str(req.get("method") or "ANY").upper(),normalize_endpoint_path(req.get("path","")))
            add("状态观察", ref, action, action=pair if pair[1] else None)
    if runtime.get("blocked"):
        gaps.append(f"受限探索拦截了 {runtime['blocked']} 个请求，相关行为未知")
    if runtime.get("summary",{}).get("budget_reached"):
        gaps.append("已达到页面、步骤或网络采集上限，可能存在未走到的路径")
    if runtime.get("summary",{}).get("errors"):
        gaps.append("部分页面访问或元素提取失败，界面证据不完整")
    if not runtime.get("pages_done"):
        gaps.append("本次没有成功采集运行页面")
    if runtime.get("error"):
        gaps.append(str(runtime["error"])[:240])
    if not any(g.get("contracts") for g in graphs):
        gaps.append("未解析到仓库中的 OpenAPI JSON 契约")
    if not any(g.get("test_references") for g in graphs):
        gaps.append("未定位到现有测试对接口的直接调用")

    for draft in drafts:
        target = draft["target_ref"]
        ids = []
        if draft.get("rule"):
            ids.extend(rules[draft["methods"][0],target,describe(draft["rule"])])
        elif target.startswith("table:"):
            ids.extend(tables[target[6:].lower()])
        elif target.startswith("module:"):
            for ev in draft["evidences"]:
                ids.extend(k for k in files[(ev.get("source_id"), ev.get("file_path"))]
                           if records[k]["kind"] in ("界面声明", "页面入口"))
        else:
            methods = set(draft.get("methods") or [])
            ids.extend(k for method, k in routes[target] if method in methods)
            if target.startswith("/rest/v1/"):
                ids.extend(tables[target.split("/")[3]])
        draft["fact_ids"] = list(dict.fromkeys(ids))
        draft["review_state"] = ("conflict" if draft.get("cross_status") == "conflict" else
                                 "inference" if ids and draft.get("cross_status", "").startswith("verified_")
                                 else "unknown")
        for key in draft["fact_ids"]:
            records[key]["links"].append(draft["origin_key"])
    items = list(records.values())
    return {"schema": 1, "run_id": run_id, "facts": items, "gaps": gaps,
            "unlinked": sum(not item["links"] for item in items)}
