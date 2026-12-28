"""Run-local, versioned observations. No requirement history or inferred test outcomes."""
import ast
from collections import Counter
import hashlib
import json
import re

from .conditions import describe
from .fact_relations import relate_candidates
from .cross_verify import normalize_endpoint_path, _capture_path, _path, _PathEvidence, _method as http_method
from .evidence_outcomes import network_outcome, expected_rule_outcome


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
            # At operation level, a parameter overrides one of the same name/location.
            # References may hide an override. We don't resolve or fetch them.
            parameter_set = {(p.get("in") if isinstance(p.get("in"), str) else "", p["name"]): p
                             for p in params if isinstance(p.get("name"), str)}
            complete = not any("$ref" in p for p in params)
            params = parameter_set.values()
            responses = op.get("responses")
            result.append({"file_path": path, "path": route, "method": method.upper(),
                           "required": sorted({p["name"] for p in params if p.get("required") is True
                                               and isinstance(p.get("name"), str)}),
                           "query_contract_complete": complete,
                           "required_query": sorted({p["name"] for p in params if p.get("in")=="query"
                                                    and p.get("required") is True and isinstance(p.get("name"),str)}),
                           "responses": sorted(responses) if isinstance(responses, dict) else [],
                           "summary": str(op.get("summary") or "")[:140]})
    return result


TEST_CALL = re.compile(r"""\b(?:client|request|api|http|axios)\.(get|post|put|patch|delete|head)\(\s*['"](/[^'"\s]+)['"]""", re.I)


def test_references(text, path):
    if str(path).endswith(".py"):
        # A quoted line in a docstring is not a test call. Never run the test.
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return []
        rows = []
        class Calls(ast.NodeVisitor):
            owner = None

            def visit_FunctionDef(self, node):
                old = self.owner
                self.owner = (node.name, node.lineno) if node.name.startswith("test") else None
                for child in node.body:
                    self.visit(child)
                self.owner = old

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node):
                fn = node.func
                obj = fn.value if isinstance(fn, ast.Attribute) else None
                name = obj.id if isinstance(obj, ast.Name) else obj.attr if isinstance(obj, ast.Attribute) else ""
                first = node.args[0] if node.args else None
                if (name.lower() in {"client","request","api","http","axios"}
                        and fn.attr.lower() in {"get","post","put","patch","delete","head","options"}
                        and isinstance(first, ast.Constant) and isinstance(first.value, str)
                        and first.value.startswith("/") and not first.value.startswith("//")):
                    row = dict(file_path=path, line_number=node.lineno, method=fn.attr.upper(),
                               path=first.value.split("?")[0].split("#")[0])
                    if self.owner:
                        row["test_owner"] = dict(name=self.owner[0], file_path=path, line_number=self.owner[1])
                    rows.append(row)
                self.generic_visit(node)
        Calls().visit(tree)
        return rows
    return [{"file_path": path, "line_number": i, "method": m[1].upper(), "path": m[2].split("?")[0]}
            for i, line in enumerate(text.splitlines(), 1)
            if not line.lstrip().startswith(("#", "//"))
            for m in TEST_CALL.finditer(line)]


def _line(value):
    return value if type(value) is int and value > 0 else None


def _status(value):
    return value if type(value) is int and 100 <= value <= 599 else None


def _public_keys(value):
    # The runner supplies names only. Do not ingest payloads, header values or URLs.
    return list(dict.fromkeys(k[:100] for k in value if isinstance(k, str)))[:40] if isinstance(value, list) else []


def _sig(value):
    # The collector's signature may be URL#opaque-id. Never export URL/query data as a signature.
    tail = str(value or "").rsplit("#", 1)[-1]
    return tail if re.fullmatch(r"[\w.-]{1,64}", tail) else ""


def _ref(value):
    return str(value)[:160] if isinstance(value, (int, str)) and not isinstance(value, bool) else ""


def _method(row):
    return http_method(row)


def build_index(graphs, runtime, drafts, report, run_id):
    """Index observations and references, not business acceptance or test execution."""
    records, gaps, operation_paths = {}, [], {}
    names = [g.get("source_id") if g.get("source_id") is not None else f"graph:{i}"
             for i, g in enumerate(graphs, 1)]
    counts = Counter(names)
    revisions = {}
    for i, g in enumerate(graphs):
        # A snapshot is not a deployment id. Keep it distinct from an actual commit.
        revisions[id(g)] = (g.get("commit") or (digest(g["digests"]) if g.get("digests") else ""))
    def add(kind, label, detail, *, graph=None, row=None, op=None, token=None, meta=None):
        row, meta = row or {}, meta or {}
        path, line = str(row.get("file_path") or ""), _line(row.get("line_number"))
        if graph is None:
            sid, source_key, revision, commit = "runtime", ["run", run_id], "", ""
            ref, vk = label, "observation"
        else:
            sid = names[graph_ids[id(graph)]]
            revision, commit = revisions[id(graph)], graph.get("commit") or ""
            source_key = ["repository", sid]
            if counts[sid] > 1:
                source_key += [revision or f"graph:{graph_ids[id(graph)]}"]
            pos = f"{path}:{line}" if line else path
            ref = f"{sid} · {pos}" if pos else str(sid)
            vk = "file" if path and graph.get("digests", {}).get(path) else "record"
        identity = [source_key, kind, path, line, op, token]
        key = digest(identity)[:20]
        file_version = (graph or {}).get("digests", {}).get(path, "")
        version = file_version or digest([identity, detail, meta])
        if meta.get("call_chain"):
            # The wrapper can change without touching the call site.
            version, vk = digest([version, meta["call_chain"]]), "call_chain"
        source_chain = {k: meta[k] for k in ("outcome_anchors", "service_chain", "dataflow",
                        "condition_sources", "field_origins", "argument_origins") if meta.get(k)}
        if source_chain:
            # Guards and delegated service facts may depend on other files.
            # Hash canonical provenance once; avoid serializing it twice.
            version, vk = digest([version, source_chain]), "source_chain"
        data = dict(id=key, kind=kind, ref=ref, detail=detail, version=version,
                    version_kind=vk, run_id=run_id, scope="runtime" if graph is None else "source",
                    source_id=sid, source_version=revision, commit=commit, links=[])
        if path:
            data.update(file_path=path, line_number=line, file_version=file_version)
        if op and op[1]:
            data.update(method=op[0], path=op[1], operation=f"{op[0]} {op[1]}")
        data.update(meta)
        if key in records and records[key]["version"] != version:
            # Never overwrite a conflicting snapshot/event in the same run.
            key = data["id"] = digest([identity, version])[:20]
        return records.setdefault(key, data)

    def anchors_at(value, graph):
        """Preserve nested static provenance; attach versions only to coordinates."""
        if isinstance(value, list):
            return [anchors_at(item, graph) for item in value]
        if isinstance(value, dict):
            item = {key: anchors_at(child, graph) for key, child in value.items()}
            if item.get("file_path") and _line(item.get("line_number")):
                item.update(source_id=names[graph_ids[id(graph)]], source_version=revisions[id(graph)],
                            file_version=graph.get("digests", {}).get(item["file_path"], ""))
            return item
        return value

    graph_ids = {id(g): i for i, g in enumerate(graphs)}
    for g in graphs:
        name = g.get("source_name") or names[graph_ids[id(g)]]
        if g.get("truncated"):
            gaps.append(f"{name} 达到文件扫描上限")
        if g.get("unreadable"):
            gaps.append(f"{name} 有 {g['unreadable']} 个文件未读取")
        for collection, kind in (("backend_routes", "后端声明"), ("frontend_calls", "前端调用"),
                                 ("contracts", "接口契约"), ("test_references", "测试调用")):
            for row in g.get(collection, []):
                raw = row.get("path") or ""
                route, method = normalize_endpoint_path(raw), _method(row)
                if not route:
                    continue
                op = (method, route)
                detail = f"{method} {route}"
                token, extra = [str(raw).split("?")[0].split("#")[0]], {}
                if collection == "contracts":
                    required = [v for v in row.get("required", []) if isinstance(v, str)]
                    responses = sorted({str(v).upper() for v in row.get("responses", [])
                                        if re.fullmatch(r"(?:[1-5](?:[0-9]{2}|XX)|DEFAULT)", str(v), re.I)})
                    extra.update(required_query=[v for v in row.get("required_query", []) if isinstance(v, str)],
                                 query_contract_complete=row.get("query_contract_complete", True), responses=responses)
                    detail += f" · {row.get('summary') or ''} · 必填 {required} · 声明响应 {responses}"
                if collection == "test_references":
                    if row.get("test_owner"):
                        extra["test_owner"] = dict(row["test_owner"])
                    detail += " · 仅定位调用，未执行"
                if collection == "frontend_calls" and row.get("call_chain"):
                    chain = []
                    for step in row["call_chain"]:
                        if not isinstance(step, dict) or not step.get("file_path") or not _line(step.get("line_number")):
                            continue
                        fp, ln = step["file_path"], step["line_number"]
                        anchor = dict(source_id=names[graph_ids[id(g)]], file_path=fp, line_number=ln,
                                      file_version=g.get("digests", {}).get(fp, ""))
                        # Keep a content fingerprint rather than copying literals/possible credentials.
                        if step.get("snippet"):
                            anchor["snippet_hash"] = digest(str(step["snippet"]))
                        chain.append(anchor)
                    if chain:
                        extra["call_chain"] = chain
                        token.append([(a["file_path"], a["line_number"]) for a in chain])
                fact = add(kind, "", detail, graph=g, row=row, op=op, token=token, meta=extra)
                operation_paths[fact["id"]] = _path(raw)
                if row.get("route_declaration"):
                    add("路由声明", "", f"{method} {route}", graph=g, row=row["route_declaration"], op=op, token=token)
                    if row.get("method_scope_complete") is False:
                        gaps.append(f"{route}：处理函数 {row.get('handler')} 的完整 HTTP 方法范围未证实")
                for rule in row.get("conditions", []):
                    # Include operation, typed trigger/outcome and exact handler provenance.
                    # The same branch line can serve two methods or paths.
                    expected = expected_rule_outcome(rule)
                    anchor_rows = [{"file_path": row.get("file_path"), "line_number": rule.get("line_number"), "kind": "trigger"},
                                   {"file_path": row.get("file_path"), "line_number": rule.get("outcome_line") or rule.get("line_number"), "kind": "result"},
                                   *rule.get("status_evidence", [])]
                    anchors = []
                    for anchor in anchor_rows:
                        fp, ln = anchor.get("file_path"), _line(anchor.get("line_number"))
                        if fp and ln:
                            anchors.append(dict(source_id=names[graph_ids[id(g)]], file_path=fp, line_number=ln,
                                                kind=anchor.get("kind"), source_version=revisions[id(g)],
                                                file_version=g.get("digests", {}).get(fp, "")))
                    item = add("源码分支", "", describe(rule), graph=g, row={**row, **rule}, op=op,
                        token=[token, rule], meta={"rule": dict(rule), "expected_outcome": expected,
                                                  "outcome_anchors": anchors})
                    operation_paths[item["id"]] = _path(raw)
                for service in row.get("service_facts", []):
                    provenance = anchors_at({k: service[k] for k in ("dataflow", "condition_sources", "field_origins",
                                                                     "argument_origins", "call_chain") if k in service}, g)
                    add("服务源码观察", "", service.get("detail", ""), graph=g,
                        row=service, op=op, token=[token, service],
                        meta={"service_kind": service.get("kind"), "condition": service.get("condition"),
                              "service_chain": provenance.pop("call_chain", []), **provenance,
                              "source_kind": "static", "execution_state": "unknown", "business_verified": False})
                for gap in row.get("service_gaps", []):
                    gaps.append(f"{method} {route} · {gap}")
        for test in g.get("tests", []):
            add("测试定义", "", test["name"], graph=g, row=test, token=test["name"])
        for file in g.get("files", []):
            for label in file.get("ui_labels", []):
                add("界面声明", "", label, graph=g, row=file, token=label)
        for view in g.get("ui_views", []):
            add("页面入口", "", view["name"], graph=g, row=view, token=view["name"])
        for table in g.get("db_models", []):
            name = table["name"]
            add("数据结构", "", name + " · " + "、".join(f["name"] for f in table["fields"]),
                graph=g, row=table, token=name, meta={"table": name})

    runtime = runtime or {}
    for i, ev in enumerate(runtime.get("network", []), 1):
        method, path = _method(ev), normalize_endpoint_path(ev.get("path"))
        extra = network_outcome(ev, i)
        http, rid = extra["http_status"], extra["request_id"]
        extra.update(action_label=_ref(ev.get("action_label")),
                     action_kind=_ref(ev.get("action_kind")), association=_ref(ev.get("association")))
        if isinstance(ev.get("same_origin"), bool):
            extra["same_origin"] = ev["same_origin"]
        if ev.get("path_template"):
            extra["path_template"] = _ref(ev["path_template"])
        fact = add("网络观察", f"请求 {rid or i}", f"{method} {path} · 响应 {http or '未知'} · {extra['action_label'] or '动作未知'}",
            op=(method, path), token=["request", rid or i], meta=extra)
        operation_paths[fact["id"]] = _capture_path(ev)
    for i, page in enumerate(runtime.get("ax", []), 1):
        signature = _sig(page.get("signature"))
        labels = [str(s)[:60] for k in ("headings", "buttons") for s in page.get(k, [])]
        add("页面观察", signature or f"页面 {i}", " · ".join(labels) or "未读到标题和按钮",
            token=signature or i, meta={"signature": signature})
    for i, tr in enumerate(runtime.get("transitions", []), 1):
        before, after = _sig(tr.get("from_sig")), _sig(tr.get("to_sig"))
        aid, label = _ref(tr.get("action_id")), _ref(tr.get("action")) or "未知动作"
        change = str(tr.get("state_change") or "unknown")
        for j, req in enumerate(tr.get("apis") or [{}]):
            method, path = _method(req), normalize_endpoint_path(req.get("path"))
            rid = _ref(req.get("request_id"))
            info = dict(from_sig=before, to_sig=after, action_id=aid, action_label=label,
                        action_kind=_ref(tr.get("action_kind")), state_change=change,
                        request_id=rid, http_status=_status(req.get("status")),
                        outcome=_ref(req.get("outcome")), assertion_result="not_checked")
            if type(tr.get("pending_at_snapshot")) is int:
                info["pending_at_snapshot"] = max(0, tr["pending_at_snapshot"])
            add("状态观察", f"{before or '?'} → {after or '?'}", label,
                op=(method, path) if path else None, token=[i, aid, rid or j], meta=info)
    gap_reasons = Counter(ev["reason"] for ev in runtime.get("runtime_gaps", [])
                          if isinstance(ev, dict) and isinstance(ev.get("reason"), str)
                          and re.fullmatch(r"[a-z_]{1,60}", ev["reason"]))
    for reason, count in sorted(gap_reasons.items()):
        gaps.append(f"运行采集留有 {count} 处缺口（{reason}），未观察到的操作不计为已验证")
    if runtime.get("blocked"):
        gaps.append(f"受限探索拦截了 {runtime['blocked']} 个请求，相关行为未知")
    if runtime.get("summary", {}).get("budget_reached"):
        gaps.append("已达到页面、步骤或网络采集上限，可能存在未走到的路径")
    if runtime.get("summary", {}).get("errors"):
        gaps.append("部分页面访问或元素提取失败，界面证据不完整")
    if not runtime.get("pages_done"):
        gaps.append("本次没有成功采集运行页面")
    if runtime.get("error"):
        gaps.append(str(runtime["error"])[:240])
    if not any(g.get("contracts") for g in graphs):
        gaps.append("未解析到仓库中的 OpenAPI JSON 契约")
    if not any(g.get("test_references") for g in graphs):
        gaps.append("未定位到现有测试对接口的直接调用")

    # Index comparisons as narrowly scoped pairs. A matching observed HTTP
    # status is not a witness that a source condition triggered or caused it.
    ambiguous = {(ep.get("method"), ep.get("path")) for ep in (report or {}).get("endpoints", [])
                 if ep.get("path_ambiguous")}
    by_operation = {}
    for f in records.values():
        if f.get("operation"):
            by_operation.setdefault(f["operation"], []).append(f)
    for f in records.values():
        if f["kind"] not in ("源码分支", "网络观察") or not f.get("operation"):
            continue
        method, path = f["method"], f["path"]
        peers = by_operation[f["operation"]]
        f["comparable_contract_ids"] = []
        if method == "ANY" or f.get("same_origin") is False or (method, path) in ambiguous:
            continue
        raw = operation_paths[f["id"]].split("/")
        for spec in peers:
            if spec["kind"] == "接口契约" and _PathEvidence._fits(
                    operation_paths[spec["id"]].split("/"), raw,
                    "rt" if f["kind"] == "网络观察" else "be"):
                f["comparable_contract_ids"].append(spec["id"])
        if f["kind"] != "源码分支":
            continue
        expected = f["expected_outcome"]["outcome"]
        related = []
        related_total = 0
        relation_counts = Counter()
        for observation in peers:
            if observation["kind"] != "网络观察" or not observation.get("http_status") or observation.get("same_origin") is False:
                continue
            if not _PathEvidence._fits(raw, operation_paths[observation["id"]].split("/"), "rt"):
                continue
            # Known deployments at another revision are not evidence of this source guard.
            deployed_id = observation.get("deployment_source_id")
            deployed_commit = observation.get("deployment_commit") or observation.get("source_commit")
            if (deployed_id is not None and deployed_id != f.get("source_id")
                    or deployed_commit and f.get("source_version") and deployed_commit != f["source_version"]):
                continue
            status = "different_outcome_not_a_contradiction"
            if expected["type"] == "http_status" and observation["http_status"] == expected["value"]:
                status = "matching_http_status_only"
            elif expected["type"] == "response_field_value" and expected.get("field") in observation.get("response_keys", []):
                status = "matching_field_name_only"
            related_total += 1
            relation_counts[status] += 1
            # Preserve distinct comparison classes before repeating examples.
            example = dict(fact_id=observation["id"], relation=status,
                           trigger_execution="unknown", result_verification="unknown")
            if len(related) < 12:
                related.append(example)
            elif not any(r["relation"] == status for r in related):
                for pos in range(len(related)-1,-1,-1):
                    if sum(r["relation"] == related[pos]["relation"] for r in related) > 1:
                        related[pos] = example
                        break
        if related:
            f["related_runtime_outcomes"] = related
            f["related_runtime_outcome_count"] = related_total
            f["related_runtime_outcome_counts"] = dict(relation_counts)
            f["related_runtime_outcomes_truncated"] = related_total > len(related)
    coverage = relate_candidates(records, drafts, report)
    for draft in drafts:
        if draft.get("rule"):
            draft["expected_outcome"] = expected_rule_outcome(draft["rule"])
            direct = [records[k] for k in draft.get("direct_fact_ids", [])]
            samples = [dict(source_fact_id=f["id"], **r)
                for f in direct for r in f.get("related_runtime_outcomes", [])]
            draft["related_runtime_outcomes"] = samples[:12]
            total = sum(f.get("related_runtime_outcome_count", 0) for f in direct)
            draft["related_runtime_outcome_count"] = total
            draft["related_runtime_outcomes_truncated"] = total > len(draft["related_runtime_outcomes"])

    facts = list(records.values())
    return {"schema": 2, "run_id": run_id, "facts": facts, "gaps": list(dict.fromkeys(gaps)),
            "unlinked": sum(not f["links"] for f in facts), "link_summary": coverage}
