"""Build review candidates from existing project assets without making requests to the SUT."""
import hashlib
import json
from urllib.parse import urlsplit

from django.shortcuts import get_object_or_404


def _source(project, kind):
    if kind == "api":
        return project.discovered_apis.all()
    if kind == "ui":
        return project.page_objects.all().defer("shot_data")
    raise ValueError("请选择接口资产或页面资产")


def asset_list(project, kind, offset):
    qs = _source(project, kind).order_by("pk")
    rows = list(qs[offset:offset + 26])
    return {"assets": [{"id": a.pk, "name": (f"{a.method} {a.path.split('?')[0]}" if kind == "api" else
                                           a.name or a.title or urlsplit(a.url_template).path),
                        "source": a.source or "manual"} for a in rows[:25]],
            "more": len(rows) > 25}


def from_asset(project, kind, asset_id):
    asset = get_object_or_404(_source(project, kind), pk=asset_id)
    if kind == "ui":
        name = asset.name or asset.title or urlsplit(asset.url_template).path
        title = f"{name} · 页面状态与操作流程"
        recorded = asset.source in ("crawler", "extension", "appium")
        context = f"项目页面 #{asset.pk}，{name}；本次采集的角色与数据条件待核对。"
        labels = list(asset.elements.order_by("pk").values_list("name", flat=True)[:10])
        rows = [{"kind": "ui" if recorded else "dependency", "facet": "flow", "ref": f"page:{asset.pk}",
                 "note": f"页面记录含 {len(asset.click_path or [])} 个到达步骤。控件记录：" + "、".join(labels)}]
    else:
        path = asset.path.split("?")[0]
        title = f"{asset.method} {path} · 接口行为"
        context = f"项目接口资产（{asset.method} {path}），匹配方法和路径；角色与数据前置条件待核对。"
        rows = []
        matched = list(project.discovered_apis.filter(method=asset.method, path=asset.path).order_by("pk")[:60])
        fields = {"runtime": {}, "openapi": {}}
        for a in matched:
            k = {"openapi": "contract", "source": "code", "runtime": "api"}.get(a.source, "dependency")
            row = {"kind": k, "facet": "dependency", "ref": f"api:{a.pk}",
                   "note": f"{a.source} 记录 {a.method} {path}"}
            if k == "api":
                params = a.request_params or {}
                if params.get("action_label"):
                    row["note"] += f"，触发操作 {str(params['action_label'])[:120]}"
                status = params.get("status")
                if type(status) is int and 100 <= status <= 599:
                    row.update(signal="http_status", value=status)
                    row["note"] += f"，记录状态码 {status}"
                else:
                    row["note"] += "，未记录响应状态"
            if isinstance(a.response_fields, dict) and a.response_fields:
                row["note"] += "。响应字段记录 " + "、".join(list(a.response_fields)[:12])
                if a.source in fields and (a.source == "openapi" or 200 <= row.get("value", 0) < 300):
                    for name, datatype in a.response_fields.items():
                        if isinstance(datatype, str) and len(name) <= 55:
                            fields[a.source].setdefault(name, []).append((a.pk, datatype))
            rows.append(row)
        # Only compare fields actually seen in a successful capture. Optional fields can be absent.
        for name in sorted(fields["runtime"].keys() & fields["openapi"].keys()):
            if len(rows) >= 98:
                break
            contract, runtime = fields["openapi"][name], fields["runtime"][name]
            if len(contract) != 1 or len(runtime) != 1:
                continue
            if not all(t in {"string","number","integer","array","boolean","object"} for _,t in contract + runtime):
                continue
            if contract[0][1] == "number" and runtime[0][1] == "integer":
                continue
            for kind, entries in (("contract", contract), ("api", runtime)):
                pk, datatype = entries[0]
                rows.append({"kind":kind, "facet":"data", "ref":f"api:{pk}:field:{name}",
                             "signal":f"response.{name}.type", "value":datatype,
                             "note":f"{name} 的记录类型为 {datatype}，需核对契约版本和响应条件。"})
    # A changed asset snapshot starts a separate review and preserves prior decisions.
    stamp = hashlib.sha256(json.dumps([context, rows], sort_keys=True).encode()).hexdigest()[:16]
    return {"key": f"asset-{kind}-{stamp}", "title": title[:200], "context": context[:1500],
            "observations": [{**row, "note": row["note"][:1200]} for row in rows]}
