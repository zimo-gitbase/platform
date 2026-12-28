"""Resolve static Django URL declarations to functions without importing target code.

Only explicit HTTP method declarations/branches are treated as method evidence;
unresolved methods remain ANY. No execute, imports, or framework-specific business rules.
"""
from __future__ import annotations

import ast
from pathlib import PurePosixPath

from .conditions import _branches, _status
from .response_helpers import WrapperProofs

HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def _parse(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _name(node.value)
        return f"{prefix}.{node.attr}" if prefix else ""
    return ""


def _method_test(test, request):
    """Return the explicit comparison polarity and method set, or None."""
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return None
    if _name(test.left) != f"{request}.method":
        return None
    op, rhs = test.ops[0], test.comparators[0]
    if isinstance(rhs, ast.Constant) and isinstance(rhs.value, str) and isinstance(op, (ast.Eq, ast.NotEq)):
        values = {rhs.value}
    elif isinstance(rhs, (ast.List, ast.Tuple, ast.Set)) and isinstance(op, (ast.In, ast.NotIn)):
        if not all(isinstance(v, ast.Constant) and isinstance(v.value, str) for v in rhs.elts):
            return None
        values = {v.value for v in rhs.elts}
    else:
        return None
    if not values or not values <= HTTP_METHODS:
        return None
    return isinstance(op, (ast.Eq, ast.In)), values


def _known_methods(fn, request, resolve=None):
    """Explicit decorators, branch entry tests, and reject-other-method guards."""
    methods = set()
    for dec in fn.decorator_list:
        name = _name(dec.func if isinstance(dec, ast.Call) else dec).split(".")[-1]
        if name == "require_GET":
            methods.add("GET")
        elif name == "require_POST":
            methods.add("POST")
        elif name == "require_safe":
            methods.update(("GET", "HEAD"))
        elif name in ("require_http_methods", "api_view") and isinstance(dec, ast.Call) and dec.args:
            arg = dec.args[0]
            if isinstance(arg, (ast.List, ast.Tuple, ast.Set)):
                methods.update(v.value for v in arg.elts if isinstance(v, ast.Constant) and v.value in HTTP_METHODS)
    if methods:
        return methods, True
    # Do not infer methods from a fallback branch, response code, or runtime alone.
    for stmt in fn.body:
        if isinstance(stmt, (ast.Return, ast.Raise)):
            break
        if not isinstance(stmt, ast.If):
            continue
        test = _method_test(stmt.test, request)
        if not test:
            continue
        positive, values = test
        rejects = any(_status(x, resolve) == 405 for x in stmt.body)
        if not positive and rejects:
            return values, True
        if positive and not rejects:
            methods.update(values)
    return methods, False


def _method_body(statements, request, method):
    """Follow only directly proven method guards; leave other control flow intact."""
    result = []
    for stmt in statements:
        test = _method_test(stmt.test, request) if isinstance(stmt, ast.If) else None
        if test and method != "ANY":
            positive, values = test
            selected = stmt.body if ((method in values) == positive) else stmt.orelse
            selected = _method_body(selected, request, method)
            result.extend(selected)
            if selected and isinstance(selected[-1], (ast.Return, ast.Raise)):
                break
        else:
            result.append(stmt)
            if isinstance(stmt, (ast.Return, ast.Raise)):
                break
    return result


def resolve_django_routes(root, routes, candidates, extract):
    """Enrich resolved function views with code anchors and known method behavior."""
    files = set(candidates)
    pyfiles = {p for p in files if p.endswith(".py")}
    suffixes = {}
    for fp in pyfiles:
        stem = fp[:-3].split("/")
        for i in range(len(stem)):
            key = ".".join(stem[i:])
            suffixes.setdefault(key, []).append(fp)
            if stem[-1] == "__init__":
                suffixes.setdefault(".".join(stem[i:-1]), []).append(fp)
    cache = {}

    def load(fp):
        if fp not in cache:
            try:
                p = root / fp
                if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
                    cache[fp] = None
                else:
                    text = p.read_text(encoding="utf-8", errors="replace")
                    tree = _parse(text)
                    cache[fp] = (text, tree) if tree is not None else None
            except OSError:
                cache[fp] = None
        return cache[fp]

    def resolve_module(module):
        matches = set(suffixes.get(module, ()))
        return next(iter(matches)) if len(matches) == 1 else None

    def find_local(fp, target):
        source = load(fp)
        if not source:
            return None
        _, tree = source
        names = target.split(".")
        bindings = {}
        here = list(PurePosixPath(fp).parts[:-1])
        for imp in tree.body:
            if isinstance(imp, ast.ImportFrom):
                if imp.level:
                    if imp.level > len(here):
                        continue
                    base = ".".join(here[:len(here) - imp.level + 1] + (imp.module or "").split(".")).strip(".")
                else:
                    base = imp.module or ""
                for alias in imp.names:
                    if alias.name != "*":
                        bindings[alias.asname or alias.name] = ".".join(x for x in (base, alias.name) if x)
            elif isinstance(imp, ast.Import):
                for alias in imp.names:
                    bindings[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        if names[0] in bindings:
            full = ".".join([bindings[names[0]], *names[1:]])
            module, _, fn = full.rpartition(".")
            file = resolve_module(module)
            if not file:
                return None
        elif len(names) == 1:
            file, fn = fp, names[0]
        else:
            return None
        found = load(file)
        if not found:
            return None
        text, tree = found
        fns = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn]
        return (file, text, fns[0]) if len(fns) == 1 else None

    proofs = WrapperProofs(load,resolve_module)
    result = []
    for route in routes:
        if route.get("platform") != "django":
            result.append(route)
            continue
        found = find_local(route["file_path"], route.get("handler", ""))
        if not found:
            result.append(route)
            continue
        fp, text, fn = found
        args = fn.args.posonlyargs + fn.args.args
        request = args[0].arg if args else "request"
        resolve = proofs.resolver(fp,fn)
        methods, complete = _known_methods(fn, request, resolve)
        # Preserve unknown fallback instead of manufacturing a second operation.
        known = sorted(methods) or ["ANY"]
        lines = text.splitlines()
        for method in known:
            statements = _method_body(fn.body, request, method)
            local_text = "\n".join(ast.unparse(x) for x in statements)
            enriched = {**route, **extract(local_text), "method": method, "file_path": fp,
                        "line_number": fn.lineno, "handler": fn.name,
                        "doc_summary": (ast.get_docstring(fn) or "")[:180],
                        "snippet": "\n".join(lines[max(fn.lineno-1, 0):fn.lineno+1])[:600],
                        "conditions": list(_branches(statements, resolve=resolve)),
                        "route_declaration": {"file_path": route["file_path"], "line_number": route["line_number"], "snippet": route.get("snippet", "")},
                        "method_scope_complete": complete}
            result.append(enriched)
        # Explicit branches are evidence of these operations. If the view does not
        # constrain all methods, mark that fact without inventing alternative verbs.
    return result
