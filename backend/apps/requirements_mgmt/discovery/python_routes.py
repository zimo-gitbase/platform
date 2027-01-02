"""Read registered Python routes with ast. Do not import or execute target projects."""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

from .contracts import METHODS, matches, route_id
from .sources import Document, SourceIndex

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITIONS = (*FUNCTIONS, ast.ClassDef)


def literal(node, default=None):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)) else default


def strings(node):
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return []
    return [v.value for v in node.elts if isinstance(v, ast.Constant) and isinstance(v.value, str)]


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        return f"{prefix}.{node.attr}" if prefix else ""
    return ""


def kw(call, name):
    return next((arg.value for arg in call.keywords if arg.arg == name), None)


def assignments(body):
    for node in body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    yield target.id, node.value


def find(body, name):
    return next((n for n in body if isinstance(n, DEFINITIONS) and n.name == name), None)


def class_value(node, name):
    return dict(assignments(node.body)).get(name)


class Unit:
    def __init__(self, doc):
        self.doc = doc
        path = doc.path[:-3].replace("/", ".")
        self.module = path.removesuffix(".__init__")
        self.tree = ast.parse(doc.text, filename=doc.path)
        self.bindings = dict(assignments(self.tree.body))
        self.imports = {}
        for n in self.tree.body:
            if isinstance(n, ast.Import):
                for alias in n.names:
                    first = alias.name.split(".")[0]
                    self.imports[alias.asname or first] = alias.name if alias.asname else first
            if isinstance(n, ast.ImportFrom):
                package = n.module or ""
                if n.level:
                    package = ".".join(filter(None, [path.rsplit(".", n.level)[0], package]))
                for alias in n.names:
                    self.imports[alias.asname or alias.name] = (package+"."+alias.name).lstrip(".")

    def canonical(self, expr):
        name = expr if isinstance(expr, str) else dotted(expr)
        root, sep, rest = name.partition(".")
        return self.imports.get(root, root) + sep + rest

    def ref(self, node, symbol=None):
        return self.doc.ref(node.lineno, symbol or getattr(node, "name", "declaration"),
                            column=len(self.doc.lines[node.lineno-1].encode()[:node.col_offset].decode(
                                errors="replace").encode("utf-16-le"))//2+1)


@dataclass
class Endpoint:
    framework: str
    method: str
    template: str
    unit: Unit
    node: ast.AST
    action: str
    chain: list[dict]
    settings: list[Unit] = field(default_factory=list)

    @cached_property
    def identity(self):
        source = self.unit.ref(self.node, self.node.name + ("."+self.action if self.action else ""))
        return {"method": self.method, "template": self.template, "framework": self.framework,
                "route_id": route_id(self.method, self.template, source), "source": source,
                "action": self.action, "registration": self.chain, "basis": "registered_route"}


class PythonRoutes:
    def __init__(self, index: SourceIndex):
        self.units = defaultdict(dict)
        self.endpoints = []
        self.gaps = []
        for doc in index.files.values():
            if not doc.path.endswith(".py") or "/migrations/" in "/"+doc.path:
                continue
            try:
                if len(doc.text) > 1_500_000:
                    raise ValueError("parse budget")
                unit = Unit(doc)
                self.units[doc.source_id][unit.module] = unit
            except (ValueError, SyntaxError, RecursionError, OverflowError):
                self.gaps.append({"source_id": doc.source_id, "file": doc.path, "reason": "python_not_parsed"})
        for source_id, units in self.units.items():
            self._django(source_id, units)
            self._decorators(units)

    def unit(self, source_id, name):
        items = self.units[source_id]
        if name in items:
            return items[name]
        choices = [u for path, u in items.items() if path.endswith("." + name)]
        return choices[0] if len(choices) == 1 else None

    def resolve(self, unit, expr):
        """Only definitions bound by imports or in this namespace. No global name search."""
        name = unit.canonical(expr)
        mod, _, key = name.rpartition(".")
        target = self.unit(unit.doc.source_id, mod) if mod else unit
        return target, key

    def definition(self, unit, expr):
        target, name = self.resolve(unit, expr)
        return target, find(target.tree.body, name) if target else None

    def gap(self, reason, unit, node):
        self.gaps.append({"reason": reason, "source": unit.ref(node, "route")})

    def _django(self, sid, units):
        settings = [u for u in units.values() if "ROOT_URLCONF" in u.bindings]
        roots = {literal(u.bindings["ROOT_URLCONF"]) for u in settings}
        for root in sorted(v for v in roots if isinstance(v, str)):
            url_unit = self.unit(sid, root)
            if not url_unit:
                self.gaps.append({"reason": "urlconf_missing", "source_id": sid})
                continue
            active = [u for u in settings if literal(u.bindings["ROOT_URLCONF"]) == root]
            refs = [u.ref(u.bindings["ROOT_URLCONF"], "ROOT_URLCONF") for u in active]
            self._patterns(url_unit, "/", refs, active, ())

    def _patterns(self, unit, prefix, chain, settings, visited):
        if unit.module in visited or len(visited) >= 12:
            self.gaps.append({"reason": "urlconf_cycle", "source_id": unit.doc.source_id})
            return
        # Iterate declaration order to preserve a subsequent namespace wrapper.
        patterns = []
        for stmt in unit.tree.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                for name, val in assignments([stmt]):
                    if name != "urlpatterns":
                        continue
                    if isinstance(val, (ast.List, ast.Tuple)):
                        wrapper = self._namespace_prefix(unit, val)
                        if wrapper is not None:
                            prefix += wrapper
                            chain = chain + [unit.ref(val, "urlpatterns")]
                        else:
                            patterns = list(val.elts)
                    else:
                        self.gap("urlconf_dynamic", unit, stmt)
                        patterns = []
            elif (isinstance(stmt, ast.AugAssign) and dotted(stmt.target) == "urlpatterns"
                  and isinstance(stmt.value, (ast.List, ast.Tuple))):
                patterns.extend(stmt.value.elts)
        for route in patterns:
            if (not isinstance(route, ast.Call) or unit.canonical(route.func) not in
                    {"django.urls.path", "django.urls.conf.path"} or len(route.args) < 2):
                self.gap("urlconf_dynamic", unit, route)
                continue
            path = literal(route.args[0])
            if not isinstance(path, str):
                self.gap("urlconf_dynamic", unit, route)
                continue
            template = prefix + path
            refs = chain + [unit.ref(route, "path")]
            expr = route.args[1]
            if isinstance(expr, ast.Call) and unit.canonical(expr.func) == "django.urls.include" and expr.args:
                obj = expr.args[0]
                if isinstance(obj, ast.Tuple) and obj.elts:
                    obj = obj.elts[0]
                if isinstance(obj, ast.Attribute) and obj.attr == "urls":
                    module, router = self.resolve(unit, obj.value)
                    if module and self._router(module, router, template, refs, settings):
                        continue
                name = literal(obj) or unit.canonical(obj)
                child = self.unit(unit.doc.source_id, name) if isinstance(name, str) and name else None
                if child:
                    self._patterns(child, template, refs, settings, visited+(unit.module,))
                else:
                    self.gap("urlconf_unresolved", unit, route)
                continue
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "as_view":
                target, definition = self.definition(unit, expr.func.value)
                if isinstance(definition, ast.ClassDef):
                    for node in definition.body:
                        if isinstance(node, FUNCTIONS) and node.name.upper() in METHODS:
                            self.endpoints.append(Endpoint("django", node.name.upper(), template, target,
                                                           definition, node.name, refs, settings))
                continue
            target, view = self.definition(unit, expr)
            if not isinstance(view, FUNCTIONS):
                self.gap("urlconf_unresolved", unit, route)
                continue
            verbs = set()
            for dec in view.decorator_list:
                spec = target.canonical(dec.func if isinstance(dec, ast.Call) else dec)
                if spec in {"django.views.decorators.http.require_GET", "django.views.decorators.http.require_POST"}:
                    verbs.add(spec.rsplit("_", 1)[-1])
                elif spec in {"django.views.decorators.http.require_http_methods", "rest_framework.decorators.api_view"}:
                    if isinstance(dec, ast.Call) and dec.args:
                        verbs.update(strings(dec.args[0]))
            if not verbs:
                self.gap("method_unresolved", unit, route)
            for verb in sorted(verbs & METHODS):
                self.endpoints.append(Endpoint("django", verb, template, target, view, "", refs, settings))

    @staticmethod
    def _namespace_prefix(unit, val):
        if len(val.elts) != 1:
            return None
        outer = val.elts[0]
        if not isinstance(outer, ast.Call) or unit.canonical(outer.func) != "django.urls.path" or len(outer.args) < 2:
            return None
        inc = outer.args[1]
        if not isinstance(inc, ast.Call) or not inc.args or unit.canonical(inc.func) != "django.urls.include":
            return None
        arg = inc.args[0]
        if isinstance(arg, ast.Tuple) and arg.elts and dotted(arg.elts[0]) == "urlpatterns":
            result = literal(outer.args[0])
            return result if isinstance(result, str) else None
        return None

    def _router(self, unit, name, prefix, chain, settings):
        router = unit.bindings.get(name)
        if not isinstance(router, ast.Call) or unit.canonical(router.func) not in (
                "rest_framework.routers.SimpleRouter", "rest_framework.routers.DefaultRouter"):
            return False
        slash = kw(router, "trailing_slash")
        if slash and not isinstance(literal(slash), bool):
            self.gap("urlconf_dynamic", unit, router)
            return True
        suffix = "/" if literal(slash, True) else ""
        for stmt in unit.tree.body:
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            call = stmt.value
            if dotted(call.func) != name+".register" or len(call.args) < 2:
                continue
            mount = literal(call.args[0])
            target, cls = self.definition(unit, call.args[1])
            if not isinstance(mount, str) or not isinstance(cls, ast.ClassDef):
                self.gap("urlconf_unresolved", unit, call)
                continue
            refs = chain + [unit.ref(router, name), unit.ref(call, name+".register")]
            actions = {
                "list": ("GET", "ListModelMixin", False), "retrieve": ("GET", "RetrieveModelMixin", True),
                "create": ("POST", "CreateModelMixin", False), "update": ("PUT", "UpdateModelMixin", True),
                "partial_update": ("PATCH", "UpdateModelMixin", True), "destroy": ("DELETE", "DestroyModelMixin", True),
            }
            bases = {target.canonical(base): base for base in cls.bases}
            for action, (verb, mixin, detail) in actions.items():
                options = ["rest_framework.mixins."+mixin, "rest_framework.viewsets.ModelViewSet"]
                if verb == "GET":
                    options.append("rest_framework.viewsets.ReadOnlyModelViewSet")
                bound = find(cls.body, action) or next((bases[s] for s in options if s in bases), None)
                if not bound:
                    continue
                piece = (mount+"/" if mount else "")+"<pk>" if detail else mount
                path = prefix + (piece+suffix if piece else "")
                self.endpoints.append(Endpoint("django-rest", verb, path, target, cls, action,
                                               [*refs, target.ref(bound, getattr(bound, "name", mixin))], settings))
            for fn in cls.body:
                if not isinstance(fn, FUNCTIONS):
                    continue
                for dec in fn.decorator_list:
                    if not isinstance(dec, ast.Call) or target.canonical(dec.func) != "rest_framework.decorators.action":
                        continue
                    detail = literal(kw(dec, "detail"))
                    extra = literal(kw(dec, "url_path"), fn.name) if kw(dec, "url_path") is None or isinstance(
                        kw(dec, "url_path"), ast.Constant) else None
                    if not isinstance(detail, bool) or not isinstance(extra, str):
                        self.gap("urlconf_dynamic", target, dec)
                        continue
                    verbs = strings(kw(dec, "methods")) if kw(dec, "methods") else ["get"]
                    path = prefix + (mount+"/" if mount else "") + ("<pk>/" if detail else "") + extra + suffix
                    for v in verbs:
                        if v.upper() in METHODS:
                            self.endpoints.append(Endpoint("django-rest", v.upper(), path, target, cls, fn.name,
                                                           [*refs, target.ref(dec, "action")], settings))
        return True

    def _decorators(self, units):
        # Only mounted routers. Never equate an unmounted blueprint to a live application.
        apps, children = [], defaultdict(list)
        for unit in units.values():
            for key, value in unit.bindings.items():
                if isinstance(value, ast.Call):
                    lib = unit.canonical(value.func)
                    if lib in ("flask.Flask", "fastapi.FastAPI"):
                        apps.append((unit, key, lib))
            for stmt in unit.tree.body:
                if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                    continue
                call = stmt.value
                if not isinstance(call.func, ast.Attribute) or call.func.attr not in ("include_router", "register_blueprint") or not call.args:
                    continue
                parent = self.resolve(unit, call.func.value)
                child = self.resolve(unit, call.args[0])
                if child[0] and parent[0]:
                    children[parent].append((child, unit, call))
        for app, key, framework in apps:
            nodes = [(app, key, "", [], set())]
            while nodes:
                unit, key, prefix, chain, visited = nodes.pop()
                if (unit, key) in visited:
                    continue
                init = unit.bindings.get(key)
                if not isinstance(init, ast.Call):
                    continue
                chain = chain+[unit.ref(init, key)]
                for fn in unit.tree.body:
                    if not isinstance(fn, FUNCTIONS):
                        continue
                    for dec in fn.decorator_list:
                        if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                            continue
                        if dotted(dec.func.value) != key or not dec.args:
                            continue
                        method = dec.func.attr
                        if method.upper() in METHODS:
                            verbs = [method.upper()]
                        elif method in ("route", "api_route"):
                            verbs = strings(kw(dec, "methods")) if kw(dec, "methods") else ["GET"]
                        else:
                            continue
                        route = literal(dec.args[0])
                        if not isinstance(route, str) or not route.startswith("/"):
                            self.gap("urlconf_dynamic", unit, dec)
                            continue
                        for verb in verbs:
                            if verb.upper() in METHODS:
                                self.endpoints.append(Endpoint(framework, verb.upper(), prefix+route, unit, fn, "",
                                                               chain+[unit.ref(dec, dotted(dec.func))]))
                for (child, name), registering, call in children[unit, key]:
                    init = child.bindings.get(name)
                    if not isinstance(init, ast.Call):
                        continue
                    kind = child.canonical(init.func)
                    if kind not in ("fastapi.APIRouter", "flask.Blueprint"):
                        continue
                    arg = "prefix" if kind == "fastapi.APIRouter" else "url_prefix"
                    mount = literal(kw(call, arg)) if kw(call, arg) else ""
                    base = literal(kw(init, arg)) if kw(init, arg) else ""
                    if not isinstance(base, str) or not isinstance(mount, str):
                        self.gap("urlconf_dynamic", registering, call)
                        continue
                    part = mount + base if kind == "fastapi.APIRouter" else mount or base
                    nodes.append((child, name, prefix + part, chain + [registering.ref(call, "mount")],
                                  visited | {(unit, key)}))

    def lookup(self, request):
        candidates = matches([ep.identity for ep in self.endpoints], request)
        if len(candidates) != 1:
            return None, {"status": "ambiguous" if candidates else "unmatched", "candidates": candidates}
        return next(ep for ep in self.endpoints if ep.identity is candidates[0]), candidates[0]
