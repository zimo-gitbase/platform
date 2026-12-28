"""Bounded symbolic origins for service observations, not a Python evaluator."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from copy import deepcopy


@dataclass
class Origin:
    node: ast.AST | None
    sources: tuple = ()
    returns: tuple = ()

    def extend(self, anchor):
        return Origin(self.node, _unique((anchor, *self.sources)), self.returns)


def _unique(items, cap=24):
    result = []
    for item in items:
        if item not in result:
            result.append(item)
        if len(result) >= cap:
            break
    return tuple(result)


def combine(node, values=(), anchors=(), returns=()):
    return Origin(node, _unique((*anchors, *(a for v in values for a in v.sources))),
                  _unique((*returns, *(a for v in values for a in v.returns)), 8))


_SAFE = (ast.Name, ast.Constant, ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp,
         ast.Attribute, ast.Subscript, ast.Slice, ast.Dict, ast.List, ast.Tuple, ast.Set)


def expression(node, env, calls):
    """Keep unknowns opaque; never simplify, execute, or substitute an unknown binding."""
    if node is None:
        return Origin(ast.Constant(None))
    if id(node) in calls:
        return calls[id(node)]
    if isinstance(node, ast.Name):
        return env.get(node.id, Origin(None))
    if isinstance(node, ast.Await):
        return expression(node.value, env, calls)
    if not isinstance(node, _SAFE):
        deps = [expression(c.value if isinstance(c, ast.keyword) else c, env, calls)
                for c in ast.iter_child_nodes(node) if isinstance(c, (ast.expr, ast.keyword))]
        return combine(None, deps)
    clone = deepcopy(node)
    dependencies = []
    for field, value in ast.iter_fields(node):
        if isinstance(value, ast.expr):
            resolved = expression(value, env, calls)
            dependencies.append(resolved)
            setattr(clone, field, resolved.node)
        elif isinstance(value, list) and any(isinstance(v, ast.expr) for v in value):
            new = []
            for value_ in value:
                if isinstance(value_, ast.expr):
                    resolved = expression(value_, env, calls)
                    dependencies.append(resolved)
                    new.append(resolved.node)
                else:
                    new.append(deepcopy(value_))
            setattr(clone, field, new)
    if any(x.node is None for x in dependencies):
        return combine(None, dependencies)
    if sum(1 for _ in ast.walk(clone)) > 100:
        return combine(None, dependencies)
    return combine(clone, dependencies)


def bind_arguments(call, target, env, calls, anchor, default_anchor):
    """Map only ordinary calls whose complete argument binding is statically known."""
    args = target.args
    if (any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords)
            or args.vararg or args.kwarg):
        return None
    names = [a.arg for a in (*args.posonlyargs, *args.args)]
    keywords = {a.arg for a in (*args.args, *args.kwonlyargs)}
    if len(call.args) > len(names):
        return None
    mapped = {name: expression(value, env, calls).extend(anchor)
              for name, value in zip(names, call.args)}
    for kw in call.keywords:
        if kw.arg not in keywords or kw.arg in mapped:
            return None
        mapped[kw.arg] = expression(kw.value, env, calls).extend(anchor)
    defaults = dict(zip(names[len(names)-len(args.defaults):], args.defaults))
    defaults.update({arg.arg: v for arg, v in zip(args.kwonlyargs, args.kw_defaults) if v is not None})
    for name in (*names, *(a.arg for a in args.kwonlyargs)):
        if name not in mapped:
            if name not in defaults:
                return None
            # Mutable or executable defaults are not folded.
            default = defaults[name]
            mapped[name] = Origin(default if isinstance(default, ast.Constant) else None, (default_anchor,))
    return mapped


def merge_paths(left, right):
    """After a branch retain only common expressions with identical provenance."""
    result = {}
    for name in left.keys() | right.keys():
        a, b = left.get(name, Origin(None)), right.get(name, Origin(None))
        same = (a.node is not None and b.node is not None and
                ast.dump(a.node) == ast.dump(b.node) and a.sources == b.sources and a.returns == b.returns)
        result[name] = a if same else Origin(None)
    return result


def summary(variants, complete):
    """A caller can inherit a unique pure returned expression; alternatives stay opaque."""
    if not variants:
        return Origin(None)
    first = variants[0]
    common = complete and first.node is not None and all(
        v.node is not None and ast.dump(v.node) == ast.dump(first.node) for v in variants)
    return combine(first.node if common else None, variants)


def invalidate_statements(statements, env):
    """Do not carry assignment origins through unsupported loop/exception mutation."""
    for stmt in statements:
        for n in ast.walk(stmt):
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                env.pop(n.id, None)
            elif isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, (ast.Store, ast.Del)):
                owner = n.value
                while isinstance(owner, (ast.Attribute, ast.Subscript)):
                    owner = owner.value
                if isinstance(owner, ast.Name):
                    env.pop(owner.id, None)


def describe(value, display, *, compact=False):
    # Reporting budgets do not change symbolic analysis. Prefer immediate
    # assignment/argument/return anchors, and mark anything omitted.
    ns, nr = (3, 2) if compact else (8, 4)
    refs = list(value.returns[:nr])
    if compact:
        refs = [{k: v for k, v in x.items() if k != "conditions"} for x in refs]
    result = {"state": "symbolic_origin" if value.node is not None else "unresolved",
              "source_anchors": list(value.sources[:ns]), "return_anchors": refs}
    if len(value.sources) > ns or len(value.returns) > nr:
        result["anchors_truncated"] = True
    if value.node is not None:
        result["expression"] = display(value.node)
    return result

