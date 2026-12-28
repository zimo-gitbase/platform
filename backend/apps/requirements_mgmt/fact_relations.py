"""Links point to evidence for a narrowly typed observation, never a business verdict."""
from collections import Counter, defaultdict

from .cross_verify import normalize_endpoint_path


def _scope_matches(ev, fact):
    for field, expected in (("source_id", "source_id"), ("source_version", "source_version"), ("run_id", "run_id"),
                            ("file_version", "file_version"), ("commit", "commit")):
        if ev.get(field) not in (None, "") and ev[field] != fact.get(expected):
            return False
    return True


def _anchor(ev, fact, *, chain=False, file_only=False):
    if ev.get("method") and str(ev["method"]).upper() != fact.get("method"):
        return False
    if ev.get("path") and normalize_endpoint_path(ev["path"]) != fact.get("path"):
        return False
    if not ev.get("file_path"):
        return False
    for step in [fact] + (fact.get("call_chain", []) if chain else []):
        anchor = {**fact, **step}
        if step.get("file_version"):
            anchor["version"] = step["file_version"]
        if (ev["file_path"] == anchor.get("file_path") and _scope_matches(ev, anchor)
                and (file_only or (type(ev.get("line_number")) is int and ev["line_number"] > 0
                                   and ev["line_number"] == anchor.get("line_number")))):
            return True
    return False


def _rule(rule):
    if not isinstance(rule, dict):
        return None
    # Compare structured semantics. The guard line and outcome line are checked as
    # coordinates too; they are never inferred from matching display text.
    if rule.get("kind") == "guard":
        return ("guard", rule.get("condition"), rule.get("http_status"))
    if rule.get("kind") == "state":
        return ("state", rule.get("condition"), rule.get("field"), rule.get("value"))
    return None


def _transition_matches(ev, fact):
    return ((ev.get("run_id") is None or ev["run_id"] == fact.get("run_id"))
            and ev.get("action_id") and str(ev["action_id"]) == fact.get("action_id")
            and ev.get("from_sig") and ev["from_sig"] == fact.get("from_sig")
            and ev.get("to_sig") and ev["to_sig"] == fact.get("to_sig")
            and (not ev.get("state_change") or ev["state_change"] == fact.get("state_change"))
            and (ev.get("http_status") is None or ev["http_status"] == fact.get("http_status"))
            and (not ev.get("outcome") or ev["outcome"] == fact.get("outcome"))
            and (not ev.get("request_id") or str(ev["request_id"]) == fact.get("request_id")))


def _observation_assessments(observations, linked):
    """Record which *part* of generated structured statements has independent support.
    File coordinates locate a statement; only measured metadata can confirm transport claims.
    """
    result = []
    for pos, obs in enumerate(observations):
        if not isinstance(obs, dict):
            continue
        kind = obs.get("kind")
        method = str(obs.get("method") or "").upper()
        path = normalize_endpoint_path(obs.get("path"))
        scoped = [f for f in linked if method != "ANY" and (f.get("method"), f.get("path")) == (method, path)]
        net = [f for f in scoped if f["kind"] == "网络观察" and f.get("http_status") is not None
               and f.get("outcome") in ("response", "http_error")
               and (not obs.get("request_id") or str(obs["request_id"]) == f.get("request_id"))
               and (not obs.get("action_id") or str(obs["action_id"]) == f.get("action_id"))
               and (obs.get("run_id") is None or obs["run_id"] == f.get("run_id"))]
        matched, status = [], "not_independently_matched"
        if kind == "runtime_status" and isinstance(obs.get("statuses"), list):
            expected = {x for x in obs["statuses"] if type(x) is int and 100 <= x <= 599}
            matched = [f for f in net if f["http_status"] in expected]
            if expected and expected == {f["http_status"] for f in matched}:
                status = "observed_http_status"
        elif kind == "runtime_response_fields" and isinstance(obs.get("fields"), list):
            names = {s for s in obs["fields"] if isinstance(s, str)}
            # A union across unrelated responses cannot show that a response had the shape.
            matched = [f for f in net if names and names <= set(f.get("response_keys", []))]
            if matched:
                status = "observed_key_names"
        elif kind == "runtime_action_context":
            # Labels are not request ids; even an exact window never proves causation.
            matched = net if obs.get("action_id") and obs.get("request_id") else []
            status = "temporal_context_only"
        elif obs.get("file_path") and obs.get("source_id") is not None:
            matched = [f for f in scoped if _anchor(obs, f, chain=True)]
            if matched:
                status = "source_location_only"
        result.append(dict(index=pos, kind=kind, status=status, fact_ids=[f["id"] for f in matched]))
    return result


def relate_candidates(records, drafts, report):
    operations, by_file, tables, pages, transitions = (defaultdict(list) for _ in range(5))
    events = set()
    for f in records.values():
        if f.get("operation") and f.get("same_origin") is not False:
            operations[f["method"], f["path"]].append(f)
        if f.get("file_path"):
            by_file[f["file_path"]].append(f)
        if f.get("table"):
            tables[f["table"].lower()].append(f)
        if f["kind"] == "页面观察" and f.get("signature"):
            pages[f["signature"]].append(f)
        if f["kind"] == "状态观察" and f.get("action_id"):
            transitions[f["action_id"]].append(f)
        if (f["kind"] == "网络观察" and f.get("same_origin") is not False
                and f.get("action_id") and f.get("request_id")):
            events.add((f["action_id"], f["request_id"], f.get("operation"),
                        f.get("http_status"), f.get("outcome")))
    ambiguous = {(str(ep.get("method") or "ANY").upper(), ep.get("path"))
                 for ep in (report or {}).get("endpoints", []) if ep.get("path_ambiguous")}
    relations, direct_all, by_coverage = Counter(), set(), Counter()
    for d in drafts:
        target = d.get("target_ref") or ""
        methods = {str(m).upper() for m in d.get("methods", [])}
        path = normalize_endpoint_path(target) if methods else ""
        evs = [e for e in (d.get("evidences") or []) + (d.get("observations") or []) if isinstance(e, dict)]
        anchors = [e for e in evs if e.get("file_path") and not str(e["file_path"]).startswith("runtime:")]
        links = {}

        def link(f, relation, direct=False):
            old = links.get(f["id"])
            if old and (old["direct"] or not direct):
                return
            links[f["id"]] = dict(fact_id=f["id"], relation=relation, direct=direct)

        if d.get("rule"):
            rule = d["rule"]
            for method in methods:
                candidates = [f for f in operations[method, path] if f["kind"] == "源码分支"
                              and _rule(rule) is not None and _rule(rule) == _rule(f.get("rule"))
                              and all(rule.get(k) is None or f["rule"].get(k) == rule[k]
                                      for k in ("line_number", "outcome_line"))]
                matches = [f for f in candidates if any(_anchor(ev, f) for ev in anchors)]
                for f in matches:
                    # Two matches at identical source coordinates across revisions/repositories
                    # cannot be distinguished unless the evidence selected their provenance.
                    exact = len(matches) == 1 and method != "ANY"
                    link(f, "source_anchor" if exact else "ambiguous_source", exact)
                if not anchors and len(candidates) == 1 and (method, path) not in ambiguous:
                    link(candidates[0], "branch_reference")
        elif methods:
            for method in methods:
                for f in operations[method, path]:
                    k = f["kind"]
                    anchored = any(_anchor(ev, f, chain=True) for ev in anchors)
                    rid = f.get("request_id")
                    explicit_req = (k == "网络观察" and rid and any(str(ev.get("request_id") or "") == rid and
                                    (ev.get("run_id") is None or ev["run_id"] == f.get("run_id")) and
                                    (not ev.get("action_id") or str(ev["action_id"]) == f.get("action_id"))
                                    for ev in evs))
                    if ((method, path) in ambiguous and not anchored and not explicit_req) or k == "源码分支":
                        continue
                    if k == "状态观察":
                        # An API during a UI time window is context only, not causation.
                        if (f.get("action_id"), rid, f.get("operation"), f.get("http_status"),
                                f.get("outcome")) in events:
                            link(f, "state_context")
                            for sig in (f["from_sig"], f["to_sig"]):
                                for page in pages.get(sig, ()):
                                    link(page, "state_context")
                    elif k == "测试调用":
                        link(f, "test_reference")
                    elif k == "接口契约":
                        link(f, "contract")
                    elif k == "网络观察":
                        link(f, "observation", method != "ANY" and f.get("http_status") is not None
                             and f.get("outcome") in ("response", "http_error"))
                    elif k == "服务源码观察":
                        if anchored:
                            link(f, "source_anchor" if method != "ANY" else "operation_context", method != "ANY")
                        else:
                            link(f, "service_context")
                    elif k in ("后端声明", "路由声明", "前端调用"):
                        # A method/path typed by a scanner supports only that operation's
                        # existence. Explicitly versioned/multi-repo anchors must resolve.
                        exact = method != "ANY" and (anchored or not anchors) and (method, path) not in ambiguous
                        if anchored:
                            same_location = {(g["source_id"], g["source_version"], g.get("file_version")) for g in operations[method, path]
                                             if g["kind"] == k and g.get("file_path") == f.get("file_path")
                                             and g.get("line_number") == f.get("line_number")
                                             and any(_anchor(ev, g, chain=True) for ev in anchors)}
                            exact = exact and len(same_location) == 1
                        link(f, "source_anchor" if exact and anchored else
                             "operation_declaration" if exact else "operation_context", exact)
        elif target.startswith("table:"):
            candidates = tables[target[6:].lower()]
            selected = [f for f in candidates if any(_anchor(ev, f) for ev in anchors)]
            for f in selected or ([] if anchors else candidates):
                exact = len(selected) == 1
                link(f, "source_anchor" if exact else "schema_reference", exact)
        elif target.startswith("module:"):
            for ev in anchors:
                for f in by_file[ev["file_path"]]:
                    if f["kind"] in ("界面声明", "页面入口") and _anchor(ev, f, file_only=True):
                        # A component file can contain several unrelated actions/views.
                        link(f, "module_context")
        for ev in evs:
            if ev.get("action_id"):
                for tr in transitions.get(str(ev["action_id"]), ()):
                    if _transition_matches(ev, tr) and (not methods or
                            (tr.get("method") in methods and tr.get("path") == path)):
                        link(tr, "observed_transition", True)
        # The strongest anchor goes first for consumers that select one reference.
        items = sorted(links.values(), key=lambda x: not x["direct"])
        d["fact_ids"] = [x["fact_id"] for x in items]
        d["fact_links"] = items
        direct = [x["fact_id"] for x in items if x["direct"]]
        d["direct_fact_ids"] = direct
        direct_all.update(direct)
        for x in items:
            records[x["fact_id"]]["links"].append(d["origin_key"])
            relations[x["relation"]] += 1
        kinds = {records[k]["kind"] for k in direct}
        families = ({"backend"} if kinds & {"后端声明", "路由声明"} else set()) | (
            {"frontend"} if "前端调用" in kinds else set()) | ({"runtime"} if "网络观察" in kinds else set())
        coverage = ("typed_observation" if direct else "reference_only" if items else "none")
        d["review_state"] = ("conflict" if d.get("cross_status") == "conflict" else
            "inference" if not d.get("rule") and len(families) >= 2
            and str(d.get("cross_status", "")).startswith("verified_") else "unknown")
        if "confidence" in d and d["review_state"] != "inference":
            d["confidence"] = "low"
        d["evidence_assessment"] = dict(coverage_kind=coverage, business_verified=False,
                route_binding=("ambiguous" if any((m, path) in ambiguous for m in methods) else "not_disputed"),
                claim_scope=("source_branch" if d.get("rule") else "operation" if methods
                             else "schema" if target.startswith("table:") else "ui_context"),
                direct_kinds=sorted(kinds))
        if d.get("observations"):
            d["evidence_assessment"]["observations"] = _observation_assessments(
                d["observations"], [records[x] for x in direct])
        by_coverage[coverage] += 1
    return dict(facts_with_direct_reference=len(direct_all),
                unlinked_by_kind=dict(sorted(Counter(f["kind"] for f in records.values() if not f["links"]).items())),
                relations=dict(sorted(relations.items())), candidates_by_coverage=dict(sorted(by_coverage.items())))
