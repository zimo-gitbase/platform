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
                         "source": "openapi", "response_fields": _response_fields(doc, op)})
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

def discover(project, *, openapi_text: str = "", source_code: str = "") -> list[DiscoveredApi]:
    found: list[dict] = []
    if openapi_text.strip():
        try:
            found += parse_openapi(json.loads(openapi_text))
        except ValueError:
            pass
    if source_code.strip():
        found += parse_source_code(source_code)
    saved = []
    for api in found:
        obj, _ = DiscoveredApi.objects.update_or_create(
            project=project, fingerprint=_fp(api["method"], api["path"]),
            defaults={"method": api["method"], "path": api["path"],
                      "summary": api.get("summary", ""), "source": api.get("source", "openapi"),
                      "response_fields": api.get("response_fields") or {}})
        saved.append(obj)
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
