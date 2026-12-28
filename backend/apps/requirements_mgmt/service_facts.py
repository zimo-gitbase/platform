"""Static Python service-call observations. Never import/execute scanned modules."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path, PurePosixPath
import re

from .django_routes import _method_test
from .conditions import _condition
from . import service_flow as flow

_FUN = (ast.FunctionDef, ast.AsyncFunctionDef)
_PRIVATE = re.compile(r"passw|secret|token|credential|api_?key|cookie|authorization|private", re.I)
_WRITES = {"create", "bulk_create", "bulk_update", "update", "delete", "get_or_create", "update_or_create"}
_COMPLEX = (ast.BoolOp, ast.IfExp, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _name(node.value)
        return f"{parent}.{node.attr}" if parent else ""
    return ""


def _display(node):
    if node is None:
        return "无显式值"
    # Keep expressions that can safely be described by identifier/operator/short enum.
    for n in ast.walk(node):
        if isinstance(n, (ast.JoinedStr, ast.Lambda)):
            return "复杂表达式（值未知）"
        if isinstance(n, ast.Constant) and (isinstance(n.value, bytes)
                or isinstance(n.value, str) and not re.fullmatch(r"[\w .-]{0,32}", n.value)):
            return "未展示字面值的表达式"
    text = ast.unparse(node)
    return text if len(text) <= 160 and not _PRIVATE.search(text) else "复杂或敏感表达式（仅记录位置）"


def _nodes(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        if not isinstance(n, (*_FUN, ast.ClassDef, ast.Lambda)):
            stack.extend(reversed(list(ast.iter_child_nodes(n))))


def _imports(stmt, fp):
    if isinstance(stmt, ast.Import):
        for a in stmt.names:
            yield a.asname or a.name.split(".")[0], a.name if a.asname else a.name.split(".")[0], False
    elif isinstance(stmt, ast.ImportFrom):
        if stmt.level:
            parts = list(PurePosixPath(fp).parts[:-1])
            if stmt.level > len(parts):
                return
            base = ".".join(parts[:len(parts) - stmt.level + 1] + ([stmt.module] if stmt.module else []))
        else:
            base = stmt.module or ""
        for a in stmt.names:
            if a.name != "*":
                yield a.asname or a.name, ".".join(filter(None, (base, a.name))), bool(stmt.level)


def _bindings(statements, fp):
    entries = defaultdict(list)
    star = False
    for stmt in statements:
        for node in _nodes(stmt):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                star |= isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names)
                for alias, target, exact in _imports(node, fp):
                    entries[alias].append(("import" if stmt is node else "unknown", target, exact, node.lineno))
            elif isinstance(node, (*_FUN, ast.ClassDef)):
                entries[node.name].append(("definition" if stmt is node else "unknown", node, True, node.lineno))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                entries[node.id].append(("unknown", None, False, node.lineno))
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                entries[node.name].append(("unknown", None, False, node.lineno))
            elif isinstance(node, ast.MatchMapping) and node.rest:
                entries[node.rest].append(("unknown", None, False, node.lineno))
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                for name in node.names:
                    entries[name].append(("unknown", None, False, node.lineno))
    return entries, star


def _anchor(fp, node, fn):
    return {"file_path": fp, "line_number": node.lineno, "end_line": node.end_lineno or node.lineno, "function": fn.name}


class ServiceIndex:
    def __init__(self, root, candidates, *, max_depth=3, max_calls=40, max_facts=100):
        self.root = Path(root).resolve()
        self.depth = max(0, min(int(max_depth), 5))
        self.calls = max(0, min(int(max_calls), 100))
        self.facts = max(1, min(int(max_facts), 200))
        self.modules = defaultdict(set)
        self.cache = {}
        self.files = set()
        for item in candidates:
            fp = str(item)
            if not fp.endswith(".py") or fp.startswith("/") or ".." in PurePosixPath(fp).parts:
                continue
            self.files.add(fp)
            parts = fp[:-3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            for i in range(len(parts)):
                self.modules[".".join(parts[i:])].add(fp)

    def _load(self, fp):
        if fp not in self.cache:
            self.cache[fp] = None
            try:
                p = self.root / fp
                if fp not in self.files or p.is_symlink() or not p.resolve().is_relative_to(self.root) or p.stat().st_size > 512000:
                    return None
                self.cache[fp] = _bindings(ast.parse(p.read_text(encoding="utf-8")).body, fp)
            except (SyntaxError, OSError, UnicodeError, RecursionError, ValueError):
                return None
        return self.cache[fp]

    def _resolve(self, fp, name, local, line):
        if not name:
            return None
        globals_ = self._load(fp)
        if not globals_ or globals_[1] or local[1]:
            return None
        names = name.split(".")
        local_entry = names[0] in local[0]
        entries = (local[0] if local_entry else globals_[0]).get(names[0], ())
        if len(entries) != 1:
            return None
        kind, target, exact, lineno = entries[0]
        if local_entry and (kind != "import" or lineno >= line):
            return None
        if kind == "definition" and len(names) == 1:
            return fp, target
        if kind != "import":
            return None
        module, sep, symbol = ".".join([target, *names[1:]]).rpartition(".")
        matches = self.modules.get(module, ())
        if exact:
            path = module.replace(".", "/")
            matches = set(matches) & {path + ".py", path + "/__init__.py"}
        if not sep or len(matches) != 1:
            return None
        dest = next(iter(matches))
        g = self._load(dest)
        if not g or g[1]:
            return None
        found = g[0].get(symbol, ())
        if len(found) == 1 and found[0][0] == "definition":
            return dest, found[0][1]
        return None

    def _orm(self, fp, call, local):
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in _WRITES:
            return ""
        receiver = call.func.value
        while isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Attribute) and receiver.func.attr in {"all", "filter", "exclude", "select_for_update"}:
            receiver = receiver.func.value
        if not isinstance(receiver, ast.Attribute) or receiver.attr != "objects":
            return ""
        model = _name(receiver.value)
        dest = self._resolve(fp, model, local, call.lineno)
        if not dest or not isinstance(dest[1], ast.ClassDef):
            return ""
        g, star = self._load(dest[0])
        if not star:
            for b in dest[1].bases:
                names = _name(b).split(".")
                bindings = g.get(names[0], ())
                if len(bindings) == 1 and bindings[0][0] == "import" and ".".join([bindings[0][1], *names[1:]]) == "django.db.models.Model":
                    return f"{model}.objects.{call.func.attr}"
        return ""

    def for_route(self, route):
        fp = route.get("file_path", "")
        handler, method = route.get("handler"), str(route.get("method", "ANY")).upper()
        facts, gaps = [], []
        if not fp.endswith(".py") or not handler:
            return facts, gaps
        g = self._load(fp)
        entries = g[0].get(handler, ()) if g and not g[1] else ()
        if len(entries) != 1 or entries[0][0] != "definition" or not isinstance(entries[0][1], _FUN):
            return facts, ["Python handler 无法唯一定位"]
        fn = entries[0][1]
        if route.get("line_number") not in {fn.lineno, *(d.lineno for d in fn.decorator_list)}:
            return facts, ["处理函数位置与路由源码锚点不符"]
        if method == "ANY":
            gaps.append("HTTP 方法未知，仅展开静态可能路径，不与具体方法合并")
        visits = 0

        def gap(file, n, message):
            item = f"{file}:{n.lineno} · {message}"
            if item not in gaps and len(gaps) < 60:
                gaps.append(item)

        def visit(file, owner, chain, active, stack, request=None, initial=None, conditions=()):
            nonlocal visits
            local = _bindings(owner.body, file)
            args = owner.args
            env = dict(initial or {})
            calls = {}
            returns = []
            complete = True
            for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
                if a:
                    local[0][a.arg].append(("unknown", None, False, owner.lineno))
                    if initial is None:
                        env[a.arg] = flow.Origin(ast.Name(id=a.arg, ctx=ast.Load()), (_anchor(file, a, owner),))
            if request and len(local[0].get(request, ())) != 1:
                request = None

            def emit(n, kind, detail, context, links=chain, value=None, guard_sources=()):
                if len(facts) >= self.facts:
                    gap(file, n, "达到事实采集上限")
                    return None
                row = {**_anchor(file, n, owner), "kind": kind, "detail": detail,
                       "condition": " and ".join(context)[:300], "call_chain": list(links),
                       "source_kind": "static", "execution_state": "unknown",
                       "condition_sources": list(guard_sources[-5:])}
                if len(guard_sources) > 5:
                    row["condition_sources_truncated"] = True
                if value is not None:
                    row["dataflow"] = flow.describe(value, _display)
                    resolved = row["dataflow"].get("expression")
                    if resolved and resolved != _display(n.value if isinstance(n, ast.Return) else n):
                        row["detail"] += "；符号来源：" + resolved
                    if value.returns:
                        refs = ", ".join(f"{a['file_path']}:{a['line_number']}" for a in value.returns[:4])
                        row["detail"] += "；依赖服务返回：" + refs
                proven_guards = []
                for guard in guard_sources:
                    source_expr = guard.get("origin", {}).get("expression")
                    if source_expr and source_expr != guard["expression"]:
                        proven_guards.append(source_expr if guard["polarity"] else f"not ({source_expr})")
                if proven_guards:
                    row["detail"] += "；条件来源：" + " and ".join(proven_guards)[:300]
                facts.append(row)
                return row

            def expr(n, context, state, guards, awaited=False):
                nonlocal visits
                if n is None:
                    return
                if isinstance(n, _COMPLEX):
                    gap(file, n, "表达式内控制流未解析")
                    return
                for child in ast.iter_child_nodes(n):
                    if isinstance(child, ast.expr):
                        expr(child, context, state, guards, awaited=isinstance(n, ast.Await))
                    elif isinstance(child, ast.keyword):
                        expr(child.value, context, state, guards)
                if isinstance(n, ast.BinOp) and chain:
                    emit(n, "service_calculation", "源码计算：" + _display(n), context,
                         value=flow.expression(n, state, calls), guard_sources=guards)
                if not isinstance(n, ast.Call):
                    return
                persist = self._orm(file, n, local)
                if persist and chain:
                    row = emit(n, "service_persistence", f"源码调用 {persist}（持久化结果未知）", context,
                        value=flow.expression(n, state, calls), guard_sources=guards)
                    if row is not None:
                        fields = [(k.arg, k.value) for k in n.keywords if k.arg and not _PRIVATE.search(k.arg)]
                        row["field_origins"] = {k: flow.describe(flow.expression(v, state, calls), _display, compact=True)
                                                for k, v in fields[:12]}
                        if len(fields) > 12:
                            row["field_origins_truncated"] = True
                dest = self._resolve(file, _name(n.func), local, n.lineno)
                if not dest or not isinstance(dest[1], _FUN):
                    if not persist and not (dest and isinstance(dest[1], ast.ClassDef)):
                        gap(file, n, "调用绑定或外部依赖未解析")
                    return
                target_file, target = dest
                key = target_file, target.lineno
                call_anchor = _anchor(file, n, owner)
                links = (*chain, {"caller": call_anchor, "callee": _anchor(target_file, target, target)})
                bindings = flow.bind_arguments(n, target, state, calls, call_anchor, _anchor(target_file, target, target))
                row = emit(n, "service_call", f"静态调用 {target.name}", context, links, guard_sources=guards)
                if bindings is not None:
                    # A private formal parameter cannot become a public literal
                    # under a less revealing callee-local alias.
                    bindings = {k: flow.Origin(None, v.sources) if _PRIVATE.search(k) else v
                                for k, v in bindings.items()}
                if row is not None and bindings is not None:
                    visible = [(k, v) for k, v in bindings.items() if not _PRIVATE.search(k)]
                    row["argument_origins"] = {k: flow.describe(v, _display, compact=True) for k, v in visible[:12]}
                    if len(visible) > 12:
                        row["argument_origins_truncated"] = True
                if key in stack:
                    gap(file, n, "循环调用未展开")
                elif len(links) > self.depth or visits >= self.calls or len(facts) >= self.facts:
                    gap(file, n, "调用链达到深度、数量或事实预算")
                elif isinstance(target, ast.AsyncFunctionDef) and not awaited:
                    gap(file, n, "异步执行未知")
                elif any(isinstance(x, (ast.Yield, ast.YieldFrom)) for st in target.body for x in _nodes(st)):
                    gap(file, n, "生成器是否执行未知")
                elif bindings is None:
                    gap(file, n, "服务调用的参数绑定不完整，未推断返回值")
                else:
                    visits += 1
                    # A decorator may wrap the call and alter its result. Its function
                    # body remains a source observation, not a guaranteed return.
                    value = visit(target_file, target, links, context, (*stack, key),
                                  initial=bindings, conditions=guards)
                    calls[id(n)] = value.extend(call_anchor)

            def block(statements, context, state, guards):
                nonlocal complete
                for n in statements:
                    if isinstance(n, ast.If):
                        check = _method_test(n.test, request) if request else None
                        if check:
                            positive, verbs = check
                            if block(n.body if (method in verbs) == positive else n.orelse, context, state, guards):
                                return True
                            continue
                        expr(n.test, context, state, guards)
                        label = _condition(n.test) or f"未解析分支@{n.lineno}"
                        test_value = flow.expression(n.test, state, calls)
                        anchor = {**_anchor(file, n.test, owner), "expression": label,
                                  "origin": flow.describe(test_value, _display, compact=True)}
                        yes_guard = {**anchor, "polarity": True}
                        no_guard = {**anchor, "polarity": False}
                        left, right = dict(state), dict(state)
                        a = block(n.body, (*context, label), left, (*guards, yes_guard))
                        b = block(n.orelse, (*context, f"not ({label})"), right, (*guards, no_guard))
                        if a and b:
                            return True
                        if a or b:
                            context = (*context, f"not ({label})" if a else label)
                            guards = (*guards, no_guard if a else yes_guard)
                            merged = right if a else left
                        else:
                            merged = flow.merge_paths(left, right)
                        state.clear()
                        state.update(merged)
                    elif isinstance(n, (ast.Return, ast.Raise)):
                        value = n.value if isinstance(n, ast.Return) else n.exc
                        expr(value, context, state, guards)
                        origin = flow.expression(value, state, calls)
                        if isinstance(n, ast.Return):
                            anchor = _anchor(file, n, owner)
                            result_anchor = {**anchor, "conditions": [
                                {k: guard[k] for k in ("file_path", "line_number", "function", "expression", "polarity")}
                                for guard in guards[-3:]],
                                             "expression": _display(origin.node) if origin.node is not None else "未知"}
                            # Return anchors indicate concrete source locations,
                            # not actual invocation or a guaranteed API response.
                            returns.append(flow.combine(origin.node, [origin], anchors=(anchor,), returns=(result_anchor,)))
                        else:
                            complete = False
                        if chain or origin.returns:
                            kind, label = ("service_return", "返回") if isinstance(n, ast.Return) else ("service_raise", "抛出")
                            row = emit(n, kind, label + "：" + _display(value), context,
                                       value=origin, guard_sources=guards)
                            if row is not None and isinstance(value, ast.Dict):
                                fields = [(k.value, v) for k, v in zip(value.keys, value.values)
                                          if isinstance(k, ast.Constant) and isinstance(k.value, str)
                                          and re.fullmatch(r"[\w.-]{1,40}", k.value) and not _PRIVATE.search(k.value)]
                                row["field_origins"] = {k: flow.describe(flow.expression(v, state, calls), _display)
                                                        for k, v in fields[:12]}
                                if len(fields) > 12:
                                    row["field_origins_truncated"] = True
                        return True
                    elif isinstance(n, (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.Match)):
                        complete = False
                        label = f"控制流@{n.lineno} 未证实进入"
                        flow.invalidate_statements([n], state)
                        for part in ("body", "orelse", "finalbody"):
                            block(getattr(n, part, ()), (*context, label), dict(state), guards)
                        for branch in (*getattr(n, "handlers", ()), *getattr(n, "cases", ())):
                            block(branch.body, (*context, label), dict(state), guards)
                        context = (*context, f"经过控制流@{n.lineno}（未知）")
                    elif isinstance(n, (ast.Break, ast.Continue)):
                        return False
                    elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                        expr(n.value, context, state, guards)
                        origin = flow.expression(n.value, state, calls).extend(_anchor(file, n, owner))
                        flow.invalidate_statements([n], state)
                        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                        for target_ in targets:
                            if isinstance(target_, ast.Name) and n.value is not None:
                                state[target_.id] = flow.Origin(None, origin.sources) if _PRIVATE.search(target_.id) else origin
                    elif not isinstance(n, (*_FUN, ast.ClassDef, ast.Import, ast.ImportFrom)):
                        for child in ast.iter_child_nodes(n):
                            if isinstance(child, ast.expr):
                                expr(child, context, state, guards)
                        flow.invalidate_statements([n], state)
                return False

            terminated = block(owner.body, active, env, conditions)
            # If a decorator alters the return, or opaque control flow/implicit
            # None is possible, retain provenance but do not substitute a value.
            return flow.summary(returns, complete and terminated and not owner.decorator_list)

        args = fn.args.posonlyargs + fn.args.args
        request = args[0].arg if args and route.get("platform") == "django" and method != "ANY" else None
        try:
            visit(fp, fn, (), (), ((fp, fn.lineno),), request)
        except (RecursionError, ValueError):
            gap(fp, fn, "表达式超出分析能力")
        return facts, gaps


def enrich_service_routes(root, routes, candidates, **limits):
    """Add service_facts/service_gaps to route copies; all facts are static."""
    index = ServiceIndex(root, candidates, **limits)
    result = []
    for route in routes:
        facts, gaps = index.for_route(route)
        row = dict(route)
        if facts:
            row["service_facts"] = facts
        if gaps:
            row["service_gaps"] = gaps
        result.append(row)
    return result

