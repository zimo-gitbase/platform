"""Operation-level HTTP contract evidence. No requests, URL guessing or remote references."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

import yaml

from .sources import SourceIndex, digest

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
TEMPLATE = re.compile(r"^(?:\{(?P<oa>[\w-]+)\}|<(?:(?P<type>\w+):)?(?P<dj>\w+)>|:(?P<node>\w+))$")
CONVERTERS = {"uuid": r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
              "int": r"[0-9]+", "slug": r"[-a-zA-Z0-9_]+", "str": r"[^/]+"}
SAFE_FIELD = re.compile(r"^[a-zA-Z_][\w.-]{0,55}$")
SENSITIVE = re.compile(r"password|token|cookie|secret|auth|api_?key|credential", re.I)
LIMITS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
          "minItems", "maxItems", "multipleOf", "uniqueItems", "nullable")


def route_id(method, template, source):
    return digest(f"{source['source_id']}\0{source['file']}\0{source['symbol']}\0{method}\0{template}".encode())[:32]


def path_matches(template, path):
    if not isinstance(path, str) or not path.startswith("/") or "[redacted]" in path or re.search("%2f|%5c", path, re.I):
        return False
    parts = unquote(path).split("/")
    expected = template.split("/")
    if len(parts) != len(expected):
        return False
    for chunk, actual in zip(expected, parts):
        param = TEMPLATE.fullmatch(chunk)
        if param:
            pattern = CONVERTERS.get(param["type"] or "str")
            if not pattern or not re.fullmatch(pattern, actual):
                return False
        elif chunk != actual:
            return False
    return True


def matches(routes, request, *, prefer_exact=False):
    path = request.get("path")
    candidates = [op for op in routes if op["method"] == request.get("method")
                  and path_matches(op["template"], path)]
    if prefer_exact:
        exact = [op for op in candidates if op["template"] == path]
        return exact or candidates
    return candidates


def _load(document):
    """Parse untrusted YAML/JSON as plain scalar trees, preserving declaration lines.

    Reject anchors and duplicate keys. No custom constructors, network lookups
    or expansion of user-defined references.
    """
    if len(document.text) > 2_000_000:
        raise ValueError("contract file budget")
    seen, lines = set(), {}

    def walk(node, path):
        if id(node) in seen or len(seen) >= 120000 or len(path) > 60:
            raise ValueError("non-tree contract")
        seen.add(id(node))
        lines[path] = node.start_mark.line+1
        if isinstance(node, yaml.MappingNode):
            out = {}
            for key, value in node.value:
                if not isinstance(key, yaml.ScalarNode) or key.value in out:
                    raise ValueError("ambiguous key")
                out[key.value] = walk(value, (*path, key.value))
            return out
        if isinstance(node, yaml.SequenceNode):
            return [walk(v, (*path, i)) for i, v in enumerate(node.value)]
        if isinstance(node, yaml.ScalarNode):
            return node.value
        raise ValueError("unsupported contract")

    loader = getattr(yaml, "CBaseLoader", yaml.BaseLoader)
    return walk(yaml.compose(document.text, Loader=loader), ()), lines


def _safe_field(value):
    return isinstance(value, str) and SAFE_FIELD.fullmatch(value) and not SENSITIVE.search(value)


class OpenAPISpec:
    def __init__(self, doc):
        self.doc = doc
        self.data, self.lines = _load(doc)
        self.gaps = set()
        if not (str(self.data.get("openapi", "")).startswith("3.") or self.data.get("swagger") == "2.0"):
            raise ValueError("unsupported spec")

    def ref(self, path, name):
        return self.doc.ref(self.lines.get(path, 1), name)

    def deref(self, obj, path):
        seen = set()
        while isinstance(obj, dict) and "$ref" in obj:
            pointer = obj["$ref"]
            if (not isinstance(pointer, str) or not pointer.startswith("#/") or pointer in seen or len(seen) >= 12
                    or len(obj) != 1):
                self.gaps.add("unresolved_contract_reference")
                return {}, path
            seen.add(pointer)
            target = self.data
            path = tuple(k.replace("~1", "/").replace("~0", "~") for k in pointer[2:].split("/"))
            for part in path:
                target = target.get(part) if isinstance(target, dict) else None
            if not isinstance(target, dict):
                self.gaps.add("unresolved_contract_reference")
                return {}, path
            obj = target
        return obj if isinstance(obj, dict) else {}, path

    def schema(self, obj, path, label):
        obj, path = self.deref(obj, path)
        typ = obj.get("type", "")
        if not isinstance(typ, str) or typ not in {"array", "object", "integer", "number", "string", "boolean", "null"}:
            typ = ""
        constraints = {k: obj[k] for k in LIMITS if k in obj and isinstance(obj[k], str)
                       and re.fullmatch(r"-?\d+(?:\.\d+)?|true|false", obj[k])}
        if any(k in obj for k in ("oneOf", "anyOf", "allOf", "not", "pattern")):
            self.gaps.add("complex_schema_not_evaluated")
        return {"type": typ, "constraints": constraints, "source": self.ref(path, label)}

    def body(self, obj, path, label):
        obj, path = self.deref(obj, path)
        if "content" in obj:
            content = obj["content"]
            if "application/json" not in content:
                self.gaps.add("non_json_contract")
                return {}
            obj, path = content["application/json"], (*path, "content", "application/json")
        if "schema" not in obj:
            return {}
        schema, path = self.deref(obj["schema"], (*path, "schema"))
        result = self.schema(schema, path, label)
        required = schema.get("required", [])
        result["fields"] = []
        for field, shape in schema.get("properties", {}).items():
            if _safe_field(field):
                result["fields"].append({"name": field, "required": field in required,
                    **self.schema(shape, (*path, "properties", field), field)})
        return result

    def operations(self):
        for path, obj in self.data["paths"].items():
            if not path.startswith("/") or any(c in path for c in "?#"):
                self.gaps.add("invalid_template")
                continue
            item, loc = self.deref(obj, ("paths", path))
            for verb, operation in item.items():
                if verb.upper() not in METHODS or not isinstance(operation, dict):
                    continue
                ptr = (*loc, verb)
                method = verb.upper()
                servers = operation.get("servers", item.get("servers", self.data.get("servers", [])))
                prefixes = {urlsplit(server["url"]).path.rstrip("/") for server in servers}
                if not prefixes:
                    prefixes = {self.data.get("basePath", "").rstrip("/")}
                params, responses = {}, {}
                for container, ref in [(item, loc), (operation, ptr)]:
                    for i, param in enumerate(container.get("parameters", [])):
                        p, at = self.deref(param, (*ref, "parameters", i))
                        key, where = p.get("name"), p.get("in")
                        if not _safe_field(key) or where not in ("path", "query", "header", "cookie"):
                            continue
                        shape = self.schema(p["schema"], (*at, "schema"), key) if "schema" in p else self.schema(p, at, key)
                        params[where, key] = {"name": key, "in": where, "required": p.get("required") == "true"
                                              or where == "path", **shape}
                for status, schema in operation.get("responses", {}).items():
                    if re.fullmatch(r"[1-5](?:\d{2}|XX)|default", status):
                        at = (*ptr, "responses", status)
                        responses[status] = {"declaration": self.ref(at, f"HTTP {status}"),
                                             **self.body(schema, at, "HTTP "+status)}
                for prefix in sorted(prefixes):
                    if "{" in prefix or (prefix and not prefix.startswith("/")):
                        self.gaps.add("variable_server_prefix")
                        continue
                    template = prefix + path
                    source = self.ref(ptr, method+" "+template)
                    yield {"route_id": route_id(method, template, source), "template": template, "method": method,
                           "framework": "openapi", "source": source, "parameters": list(params.values()),
                           "request": self.body(operation["requestBody"], (*ptr, "requestBody"), "requestBody")
                           if "requestBody" in operation else {},
                           "security_declared": bool(operation.get("security", self.data.get("security"))),
                           "responses": responses}


def documented_requests(doc):
    """Explicit method and path references, including examples. Not normative schemas."""
    for number, line in enumerate(doc.lines, 1):
        text = line.strip().strip("`").strip()
        match = re.fullmatch(r"(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/[a-zA-Z0-9._~{}<>:/-]*)(?:\s+HTTP/[\d.]+)?", text)
        if not match or len(text) > 220:
            continue
        method, template = match.groups()
        if re.search(r"[a-zA-Z0-9_-]{32,}", template) or SENSITIVE.search(template):
            continue
        source = doc.ref(number, method+" "+template)
        yield {"template": template, "method": method, "source": source, "basis": "document_reference"}


class ContractIndex:
    def __init__(self, index: SourceIndex):
        self.operations = []
        self.references = []
        self.gaps = []
        for doc in index.files.values():
            if doc.path.lower().endswith(".md"):
                self.references.extend(documented_requests(doc))
                continue
            if posix_name(doc.path) not in {"openapi.json", "swagger.json", "openapi.yaml", "openapi.yml", "swagger.yaml", "swagger.yml"}:
                continue
            try:
                spec = OpenAPISpec(doc)
                routes = list(spec.operations())
                self.operations.extend(routes)
                for reason in sorted(spec.gaps):
                    self.gaps.append({"reason": reason, "source_id": doc.source_id, "file": doc.path})
            except (yaml.YAMLError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
                self.gaps.append({"reason": "invalid_contract", "source_id": doc.source_id, "file": doc.path})

    def check(self, request):
        candidates = matches(self.operations, request, prefer_exact=True)
        result = {"basis": "method_and_path", "status": "unmatched", "conflicts": [], "gaps": [],
                  "references": matches(self.references, request)}
        if not candidates:
            result["gaps"].append("operation_not_found")
            return result
        if len(candidates) > 1:
            result.update(status="ambiguous", candidates=[op["source"] for op in candidates])
            result["gaps"].append("ambiguous_operation")
            return result
        operation = candidates[0]
        result.update(operation=operation, status="candidate")
        conflicts = result["conflicts"]
        for p in operation["parameters"]:
            if p["in"] == "query" and p["required"] and p["name"] not in request.get("query_keys", []):
                if request.get("query_keys_complete") is True:
                    conflicts.append({"reason": "missing_query_field", "field": p["name"], "source": p["source"]})
                else:
                    result["gaps"].append("query_shape_incomplete")
        if request.get("outcome") != "received":
            result["gaps"].append("no_complete_response")
        else:
            status = str(request.get("status", ""))
            responses = operation["responses"]
            shape = next((responses[k] for k in [status, status[:1]+"XX", "default"] if k in responses), None)
            if not responses:
                result["gaps"].append("response_undeclared")
            elif shape is None:
                conflicts.append({"reason": "undeclared_status", "status": status, "source": operation["source"]})
            else:
                observed = request.get("response_kind")
                expected = shape.get("type")
                if expected and observed and expected != observed and not (
                        (expected == "integer" and observed == "number")
                        or (observed == "null" and shape["constraints"].get("nullable") == "true")):
                    conflicts.append({"reason": "response_type_mismatch", "expected": expected,
                                      "observed": observed, "source": shape["source"]})
                if shape.get("fields") and request.get("response_keys_complete") is not True:
                    result["gaps"].append("response_shape_incomplete")
                elif observed == "object":
                    for p in shape.get("fields", []):
                        if p["required"] and p["name"] not in request.get("response_keys", []):
                            conflicts.append({"reason": "missing_response_field", "field": p["name"], "source": p["source"]})
        if conflicts:
            result["status"] = "conflict"
        return result


def posix_name(path):
    return path.rsplit("/", 1)[-1].lower()
