"""接口自动发现：OpenAPI 解析 + 源码路由解析（Django/Flask/FastAPI 风格）。"""
from __future__ import annotations
import hashlib, json, re
from .models import DiscoveredApi

def _fp(method: str, path: str) -> str:
    return hashlib.sha256(f"{method.upper()} {path}".encode("utf-8")).hexdigest()[:32]

def _response_fields(doc: dict, op: dict) -> dict:
    """从 OpenAPI 操作的成功响应里提取顶层字段 {名: 类型}（解一层 $ref）。
    供接口用例的结构层断言与契约快照 diff；取不到就返回空 dict（不臆造）。"""
    if not isinstance(op, dict):
        return {}
    responses = op.get("responses") or {}
    resp = None
    for code in ("200", "201", "default"):
        if isinstance(responses.get(code), dict):
            resp = responses[code]
            break
    if resp is None:
        for code, val in responses.items():
            if str(code).startswith("2") and isinstance(val, dict):
                resp = val
                break
    if not resp:
        return {}
    content = resp.get("content") or {}
    media = content.get("application/json") or (next(iter(content.values()), {}) if content else {})
    schema = (media or {}).get("schema") or {}
    if "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[-1]
        schema = (((doc.get("components") or {}).get("schemas") or {}).get(name) or {})
    props = schema.get("properties") or {}
    fields = {}
    for key, val in props.items():
        fields[key] = (val.get("type") if isinstance(val, dict) else None) or "unknown"
    return fields


def _resolve_schema(doc: dict, schema) -> dict:
    """解一层 $ref（components/schemas），取不到返回原 schema（dict 才处理）。"""
    if isinstance(schema, dict) and "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[-1]
        return (((doc.get("components") or {}).get("schemas") or {}).get(name) or {})
    return schema if isinstance(schema, dict) else {}


def _placeholder(schema: dict):
    """按 schema 给一个可直接发出的占位值：显式 example / enum[0] / default 优先，
    否则按类型给默认值（不臆造业务值，只保证请求合法通过必填校验）。"""
    if not isinstance(schema, dict):
        return "test"
    if "example" in schema:
        return schema["example"]
    enum = schema.get("enum")
    if enum:
        return enum[0]
    if "default" in schema:
        return schema["default"]
    t = schema.get("type")
    if t == "integer":
        return 1
    if t == "number":
        return 1.0
    if t == "boolean":
        return True
    if t == "array":
        return []
    if t == "object":
        return {}
    return "test"


def _request_params(doc: dict, op: dict) -> dict:
    """从 OpenAPI 操作提取必填请求参数（只取 required=true 的，不臆造可选参数）：
    parameters（query/path/header/cookie，$ref 解一层）与 requestBody
    （application/json 的 schema.properties 中 required 字段；非 JSON 只记字段名）。"""
    result = {"parameters": [], "body": {"required": [], "properties": {}}, "body_required": False}
    if not isinstance(op, dict):
        return result
    for p in op.get("parameters") or []:
        if not isinstance(p, dict):
            continue
        if "$ref" in p:
            name = str(p["$ref"]).rsplit("/", 1)[-1]
            p = (((doc.get("components") or {}).get("parameters") or {}).get(name) or {})
        if not p.get("required"):
            continue
        schema = _resolve_schema(doc, p.get("schema") or {})
        result["parameters"].append({
            "name": p.get("name", ""), "in": p.get("in", "query"),
            "type": schema.get("type") or "string",
            "example": _placeholder(schema),
        })
    body = op.get("requestBody") or {}
    if not isinstance(body, dict):
        return result
    result["body_required"] = bool(body.get("required"))
    content = body.get("content") or {}
    media = content.get("application/json")
    is_json = media is not None
    if media is None and content:
        media = next(iter(content.values()), {})
    schema = _resolve_schema(doc, (media or {}).get("schema") or {})
    props = schema.get("properties") or {}
    for fname in (schema.get("required") or []):
        if not isinstance(fname, str):
            continue
        result["body"]["required"].append(fname)
        if is_json:
            result["body"]["properties"][fname] = _placeholder(
                _resolve_schema(doc, props.get(fname) or {}))
    return result


def parse_openapi(doc: dict) -> list[dict]:
    apis = []
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.lower() not in ("get", "post", "put", "patch", "delete"):
                continue
            summary = ""
            if isinstance(op, dict):
                summary = op.get("summary") or op.get("operationId") or ""
            apis.append({"method": method.upper(), "path": path, "summary": summary[:300],
                         "source": "openapi", "response_fields": _response_fields(doc, op),
                         "request_params": _request_params(doc, op)})
    return apis

ROUTE_PATTERNS = [
    re.compile(r"""@(?:app|router|bp|blueprint)\.(get|post|put|patch|delete)\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""path\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""url\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""(?:app|router)\.(get|post|put|patch|delete)\(\s*['"]([^'"]+)['"]"""),
]

def parse_source_code(code: str) -> list[dict]:
    apis, seen = [], set()
    for pattern in ROUTE_PATTERNS:
        for m in pattern.finditer(code):
            groups = m.groups()
            if len(groups) == 2:
                method, path = groups[0].upper(), groups[1]
            else:
                method, path = "GET", groups[0]
            if not path.startswith("/"):
                path = "/" + path
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            apis.append({"method": method, "path": path, "summary": "", "source": "source"})
    return apis

def discover(project, *, openapi_text: str = "", source_code: str = "", path: str = "") -> list[DiscoveredApi]:
    """发现接口：OpenAPI / 源码片段 / 服务端目录扫描（多语言多框架）。"""
    found: list[dict] = []
    if openapi_text.strip():
        try:
            found += parse_openapi(json.loads(openapi_text))
        except ValueError:
            pass
    if source_code.strip():
        from . import archscan
        # 粘贴的代码片段：先按多语言扫描（框架识别），再用原有的轻量正则兜底
        scanned = [e.to_dict() for e in archscan.scan_text(source_code, filename="snippet")]
        found += scanned
        found += parse_source_code(source_code)
    if path.strip():
        from . import archscan
        result = archscan.scan_path(path.strip())
        found += result["endpoints"]
    existing_by_path = {}
    for row in project.discovered_apis.all().order_by("method"):
        # 同路径优先用声明了具体方法的那条，避免把元数据写到稍后会被清理的 ANY 行
        if row.path not in existing_by_path or row.method != "ANY":
            existing_by_path[row.path] = row
    saved = []
    for api in found:
        # 源码扫描出的 ANY（方法未声明）遇到同路径已有接口时，不另建一条，只补元数据
        if api["method"] == "ANY" and api["path"] in existing_by_path:
            row = existing_by_path[api["path"]]
            changed = []
            for f in ("framework", "language", "location"):
                if not getattr(row, f) and api.get(f):
                    setattr(row, f, api[f]); changed.append(f)
            if changed:
                row.save(update_fields=changed + ["updated_at"])
            saved.append(row)
            continue
        defaults = {"method": api["method"], "path": api["path"],
                    "summary": api.get("summary", ""), "source": api.get("source", "openapi"),
                    "response_fields": api.get("response_fields") or {},
                    "framework": api.get("framework", ""),
                    "language": api.get("language", ""),
                    "location": api.get("location", "")}
        # 只有 OpenAPI 解析带 request_params；源码解析不带时不覆盖旧值
        if "request_params" in api:
            defaults["request_params"] = api.get("request_params") or {}
        obj, _ = DiscoveredApi.objects.update_or_create(
            project=project, fingerprint=_fp(api["method"], api["path"]),
            defaults=defaults)
        saved.append(obj)
    # 清理历史遗留：同一路径已有声明了方法的接口时，删掉 ANY 占位行
    typed_paths = set(project.discovered_apis.exclude(method="ANY").values_list("path", flat=True))
    if typed_paths:
        project.discovered_apis.filter(method="ANY", path__in=typed_paths).delete()
    return saved
def parse_postman_collection(collection: dict) -> list[dict]:
    """解析 Postman Collection v2.x：递归 item，提取 method+path。"""
    from urllib.parse import urlparse
    rows = []

    def walk(items):
        for item in items or []:
            if item.get("item"):
                walk(item["item"])
                continue
            req = item.get("request") or {}
            method = (req.get("method") or "GET").upper()
            url = req.get("url") or {}
            if isinstance(url, str):
                path = urlparse(url).path or "/"
            else:
                segments = url.get("path") or []
                path = "/" + "/".join(str(s) for s in segments) if segments else (urlparse(url.get("raw", "")).path or "/")
            rows.append({"method": method, "path": path, "summary": item.get("name", "")})

    walk(collection.get("item"))
    return rows


def parse_jmx(text: str) -> list[dict]:
    """解析 JMeter .jmx：提取 HTTPSamplerProxy 的 method/path/testname。

    只取可确定的 HTTP 采样器；路径必须是 / 开头（变量化路径 ${...} 不臆造，跳过）。
    """
    import xml.etree.ElementTree as ET
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("JMX 不允许 DOCTYPE/ENTITY")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"JMX 解析失败：{exc}") from exc
    rows = []
    for sampler in root.iter("HTTPSamplerProxy"):
        props = {p.get("name"): (p.text or "").strip()
                 for p in sampler.findall("stringProp")}
        path = props.get("HTTPSampler.path") or ""
        method = (props.get("HTTPSampler.method") or "GET").upper()
        if not path.startswith("/") or "${" in path:
            continue
        rows.append({"method": method, "path": path,
                     "summary": (sampler.get("testname") or "")[:300],
                     "source": "manual"})
    if not rows:
        raise ValueError("JMX 中没有可导入的 HTTP 采样器（路径需以 / 开头且不含变量）")
    return rows
