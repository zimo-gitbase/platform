"""轻量契约层：OpenAPI 快照版本化 + 破坏性变更检测（oasdiff 式）。

破坏性变更定义（对已有消费方会直接打挂的改动）：
- 接口被删除；响应字段被删除；响应字段类型改变。
新增接口/新增字段为兼容变更，只作信息提示。
受影响用例：步骤文本里引用了被删接口路径的用例（生成时写入的步骤）。
"""
from __future__ import annotations
import hashlib, json
from .models import ApiSpecSnapshot


def _endpoints_of(openapi_text: str) -> list[dict] | None:
    from .discovery import parse_openapi
    try:
        doc = json.loads(openapi_text)
    except ValueError:
        return None
    rows = parse_openapi(doc)
    endpoints = [{"method": r["method"], "path": r["path"],
                  "response_fields": r.get("response_fields") or {},
                  "request_params": r.get("request_params") or {}} for r in rows]
    endpoints.sort(key=lambda e: (e["path"], e["method"]))
    return endpoints


def _hash(endpoints: list[dict]) -> str:
    canon = json.dumps(endpoints, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def diff_endpoints(old: list[dict], new: list[dict]) -> dict:
    """两版端点清单 -> {breaking: [...], compatible: [...]}，条目为可读文本 + 结构化引用。"""
    old_map = {(e["method"], e["path"]): e for e in old}
    new_map = {(e["method"], e["path"]): e for e in new}
    breaking, compatible = [], []
    for key, e in old_map.items():
        label = f"{key[0]} {key[1]}"
        if key not in new_map:
            breaking.append({"kind": "endpoint_removed", "endpoint": label, "path": key[1],
                             "text": f"接口被删除：{label}"})
            continue
        old_fields = e.get("response_fields") or {}
        new_fields = new_map[key].get("response_fields") or {}
        for fname, ftype in old_fields.items():
            if fname not in new_fields:
                breaking.append({"kind": "field_removed", "endpoint": label, "path": key[1],
                                 "field": fname, "text": f"响应字段被删除：{label} 的 {fname}"})
            elif new_fields[fname] != ftype and ftype != "unknown" and new_fields[fname] != "unknown":
                breaking.append({"kind": "field_type_changed", "endpoint": label, "path": key[1],
                                 "field": fname,
                                 "text": f"响应字段类型改变：{label} 的 {fname}（{ftype} → {new_fields[fname]}）"})
        for fname in new_fields:
            if fname not in old_fields:
                compatible.append({"kind": "field_added", "endpoint": label,
                                   "text": f"响应新增字段：{label} 的 {fname}"})
    for key in new_map:
        if key not in old_map:
            compatible.append({"kind": "endpoint_added", "endpoint": f"{key[0]} {key[1]}",
                               "text": f"新增接口：{key[0]} {key[1]}"})
    return {"breaking": breaking, "compatible": compatible}


def _affected_cases(project, breaking: list[dict]) -> list[dict]:
    """被删接口/字段波及的用例：步骤或标题里引用了该路径的用例（项目内小规模全扫）。"""
    paths = {b["path"] for b in breaking if b.get("path")}
    if not paths:
        return []
    from apps.testcases.models import TestCase
    hits = []
    for case in TestCase.objects.filter(project=project).prefetch_related("versions"):
        current = next((v for v in case.versions.all() if v.version_no == case.current_version), None)
        steps = current.steps if current else []
        blob = json.dumps(steps or [], ensure_ascii=False) + " " + (case.title or "")
        for b in breaking:
            if b.get("path") and b["path"] in blob:
                hits.append({"case_id": case.id, "code": case.code, "reason": b["text"]})
                break
    return hits


def record_snapshot(project, openapi_text: str, user=None) -> dict | None:
    """导入 OpenAPI 后调用：内容变了才存新快照并算 diff；没变返回当前版本与空 diff。"""
    endpoints = _endpoints_of(openapi_text)
    if endpoints is None:
        return None
    digest = _hash(endpoints)
    latest = project.spec_snapshots.order_by("-version_no").first()
    if latest and latest.spec_hash == digest:
        return {"version_no": latest.version_no, "changed": False,
                "breaking": [], "compatible": [], "affected_cases": []}
    previous = latest.endpoints if latest else []
    diff = diff_endpoints(previous, endpoints)
    snap = ApiSpecSnapshot.objects.create(
        project=project, version_no=(latest.version_no + 1) if latest else 1,
        spec_hash=digest, endpoints=endpoints, raw_spec=openapi_text or "", created_by=user)
    return {"version_no": snap.version_no, "changed": True,
            "breaking": diff["breaking"], "compatible": diff["compatible"],
            "affected_cases": _affected_cases(project, diff["breaking"])}


def contract_overview(project) -> dict:
    """契约页数据：快照版本列表 + 最近一次变更的 diff（相对上一版）。"""
    snaps = list(project.spec_snapshots.order_by("-version_no")[:10])
    overview = {"snapshots": [{"version_no": s.version_no, "endpoints": len(s.endpoints),
                               "created_at": s.created_at.isoformat()} for s in snaps],
                "latest_diff": None}
    if snaps:
        latest = snaps[0]
        previous = snaps[1].endpoints if len(snaps) > 1 else []
        diff = diff_endpoints(previous, latest.endpoints)
        overview["latest_diff"] = {"from_version": snaps[1].version_no if len(snaps) > 1 else None,
                                   "to_version": latest.version_no,
                                   "breaking": diff["breaking"], "compatible": diff["compatible"],
                                   "affected_cases": _affected_cases(project, diff["breaking"])}
    return overview
