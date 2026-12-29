"""Build checkable action/source links only from a live, project-scoped Runner."""
from __future__ import annotations

from .sources import SourceIndex
from .javascript import ComponentFlow
from .contracts import ContractIndex
from .python_routes import PythonRoutes
from .python_flow import BackendFlow
from .sql_schema import SQLSchema


def link_actions(index: SourceIndex, state: dict) -> dict:
    trace = state.get("interaction_trace") or {}
    preview = (state.get("source_snapshot") or {}).get("source_id")
    gaps = list(index.gaps)
    actions = []
    flow = ComponentFlow(index)
    contracts = ContractIndex(index)
    gaps.extend(contracts.gaps)
    matched_operations = set()
    routes = PythonRoutes(index)
    backend = BackendFlow(routes)
    sql=SQLSchema(index)
    matched_tables=set()
    assigned = set()
    points = []
    if trace.get("capture") != "chromium":
        gaps.append({"reason": "trace_unavailable"})
    if trace.get("omitted"):
        gaps.append({"reason": "trace_budget", "count": trace["omitted"]})
    if not index.files:
        gaps.append({"reason": "source_unavailable"})

    def locate(frame):
        point, gap = index.locate(frame, preview)
        out = {"runtime": {k: frame.get(k) for k in ("path", "line", "column", "symbol", "sha256", "event")}}
        if point and not gap:
            points.append(point)
        if point:
            out["source"] = point.ref(frame.get("symbol") or "(anonymous)")
            out["basis"] = "matching_build_source_map" if point.generated else "matching_script_sha256"
        if gap:
            out["gap"] = gap
        return out

    for step in trace.get("actions", []):
        points.clear()
        action = {k: step.get(k) for k in ("sequence", "action", "control", "before", "after", "status")}
        action["handlers"] = [locate(frame) for frame in step["handlers"]
                              if frame.get("basis") == "trusted_event_listener"]
        action["requests"] = []
        action["gaps"] = list(step.get("gaps", []))
        for request in step["requests"]:
            if request.get("basis") != "trusted_event_initiator" or not request.get("request_id"):
                action["gaps"].append("unattributed_request")
                continue
            row = {k: request[k] for k in ("request_id", "basis", "event", "method", "path", "query_keys",
                   "transport", "origin", "network_scope", "outcome", "status", "mime_type", "response_kind", "response_keys",
                   "shape_unavailable", "query_keys_complete", "response_keys_complete") if k in request}
            # Keep stack order (initiator first), including unresolved frames.
            row["stack"] = [locate(frame) for frame in request.get("stack", [])]
            row["contract"] = contracts.check(row)
            schema=sql.match_request(row)
            if schema is not None:
                row["sql_schema"]=schema
                if schema.get("status")=="candidate":
                    bound=schema["schema"]
                    matched_tables.add((bound["source_id"],bound["table"]))
            if "operation" in row["contract"]:
                matched_operations.add(row["contract"]["operation"]["route_id"])
            endpoint, info = routes.lookup(row)
            if endpoint:
                assigned.add(endpoint.identity["route_id"])
                row["implementation"] = {**info, "status": "candidate", "deployed_version": "unknown"}
                row["backend_flow"] = backend.describe(endpoint)
            else:
                row["implementation"] = info
            action["requests"].append(row)
        action["component_flow"] = flow.describe(points)
        action["static_database_links"]=[{**ref,**sql.match_reference(ref),"assertion_result":"not_checked"}
            for ref in action["component_flow"].get("rest_table_references",[])]
        actions.append(action)
    external_context = state.get("external_api") or {"observations":[],"assertion_result":"not_checked"}
    context_rows = []
    for row in external_context.get("observations", []):
        # Session-level upstream observations are not attributed to a control.
        # A table-name match is still only a source declaration candidate.
        item = dict(row)
        if row.get("outcome") == "upstream_response":
            schema = sql.match_session_response(row)
            if schema is not None:
                item["sql_schema"] = schema
                if schema.get("schema"):
                    decl=schema["schema"]
                    item["sql_schema"]={**schema,"schema":{"source_id":decl["source_id"],"table":decl["table"],"declaration_count":len(decl["declarations"]),"deployed_schema":"unknown"}}
        context_rows.append(item)
    external_context = {**external_context, "observations":context_rows}
    return {"revision": state["revision"], "actions": actions, "snapshots": index.snapshots,
            "gaps": gaps, "unlinked_requests": trace.get("unlinked_requests", 0),
            "external_api_context": external_context,
            "unlinked_operations": [op for op in contracts.operations if op["route_id"] not in matched_operations],
            "unlinked_endpoints": [ep.identity for ep in routes.endpoints if ep.identity["route_id"] not in assigned],
            "route_gaps": routes.gaps,
            "sql_schema_inventory":sql.inventory(),"sql_schema_gaps":sql.gaps,
            "sql_unlinked_tables":[{"source_id":d["source_id"],"table":d["table"],"declarations":len(d["declarations"])}
                for d in sql.inventory() if (d["source_id"],d["table"]) not in matched_tables],
            "assertion_result": "not_checked"}
