"""Resolve static JS/TS fetch chains without importing or running the target.

A call is evidence of source wiring, not of execution. Resolve module bindings,
URL construction and RequestInit.method separately; emit nothing on ambiguity.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import posixpath
import re


UNKNOWN, MISSING, OMITTED = object(), object(), object()
SLOT, MAYBE_QUERY = "\x01", "\x02"  # cannot occur in an accepted literal
FUNCTION = {"function_declaration", "generator_function_declaration", "arrow_function",
            "function_expression", "generator_function", "method_definition"}
WRAPPED = {"as_expression", "satisfies_expression", "parenthesized_expression", "non_null_expression"}
VERBS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
SKIP_PATH = ("/__hmr", "/__vite", "/@vite", "/__webpack", "/sockjs-node", "/@react-refresh",
             "/__health", "/favicon", "/icons/", "/_headers")
ASSET = re.compile(r"\.(?:js|css|png|jpe?g|svg|webp|ico|webmanifest|woff2?)$", re.I)


def attr(node, key):
    return node.child_by_field_name(key)


def txt(node):
    return node.text.decode("utf-8", "replace") if node is not None else ""


def literal(node):
    if node is not None and node.type == "string":
        # Do not decode or guess JS escapes.
        if all(c.type == "string_fragment" for c in node.named_children):
            return txt(node)[1:-1]
    return None


def name_of(node):
    if node is not None and node.type in {"identifier", "property_identifier", "shorthand_property_identifier", "default"}:
        return txt(node)
    if node is not None and node.type == "computed_property_name" and len(node.named_children) == 1:
        return literal(node.named_children[0])
    return literal(node)


def children(node):
    return [c for c in node.named_children if c.type != "comment"] if node is not None else []


def pattern_names(node):
    if node is None:
        return
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield txt(node)
    elif node.type in {"required_parameter", "optional_parameter", "assignment_pattern", "pair_pattern"}:
        yield from pattern_names(attr(node, "pattern") or attr(node, "left") or attr(node, "value"))
    elif node.type in {"array_pattern", "object_pattern", "rest_pattern", "object_assignment_pattern"}:
        for child in children(node):
            yield from pattern_names(child)


class Scope:
    def __init__(self, module, parent=None):
        self.module, self.parent, self.names = module, parent, {}
        self.var_scope = parent.var_scope if parent else self

    def set(self, name, value):
        if name:
            self.names[name] = UNKNOWN if name in self.names else value

    def find(self, name):
        scope = self
        while scope and name not in scope.names:
            scope = scope.parent
        return scope


@dataclass(eq=False)
class Ref:
    n: object
    s: Scope

    def at(self, node):
        return Ref(node, self.s) if node is not None else OMITTED

    def anchor(self):
        line = self.n.start_point.row
        return {"file_path": self.s.module.path, "line_number": self.s.module.base + line,
                "snippet": self.s.module.lines[line].strip()[:350]}


@dataclass(eq=False)
class Param:
    default: object


@dataclass(eq=False)
class Imported:
    path: str
    name: str


@dataclass(eq=False)
class Function:
    top_level: bool
    params: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    total_return: bool = False
    name: str = ""


@dataclass(eq=False)
class Call:
    ref: Ref
    owner: object
    target: object = UNKNOWN

    def anchor(self):
        source = self.ref.anchor()
        if self.owner and self.owner.name:
            module = self.ref.s.module
            val = module.scope.names.get(self.owner.name)
            if isinstance(val, Ref) and module.functions.get(val.n.id) is self.owner:
                source["caller"] = self.owner.name
        return source


class Unit:
    """Index declarations/lexical shadowing before resolving any call/import."""
    def __init__(self, path, base, source, root, emit):
        self.emit = emit
        self.path, self.base, self.lines = path, base, source.split("\n")
        self.scope = Scope(self)
        self.functions, self.exports, self.calls, self.writes = {}, {}, [], []
        self.unsafe_options = set()
        self.tainted_params = set()
        self.global_fetch_unsafe = False
        self.visit(root, self.scope, None)
        invalid = set()
        for s, ident, member in self.writes:
            if member:
                invalid.update(self.alias_bindings(s, ident))
            elif s.find(ident):
                invalid.add((s.find(ident), ident))
            elif ident == "fetch":
                self.global_fetch_unsafe = True
                invalid.add((self.scope, ident))
        for scope, ident in invalid:
            if isinstance(v := scope.names.get(ident), Param):
                self.tainted_params.add(v)
            scope.names[ident] = UNKNOWN

    @staticmethod
    def alias_bindings(scope, ident):
        seen = set()
        while scope and (scope := scope.find(ident)) and (scope, ident) not in seen:
            seen.add((scope, ident))
            val = scope.names[ident]
            if not isinstance(val, Ref) or val.n.type != "identifier":
                break
            ident, scope = txt(val.n), val.s
        return seen

    def visit(self, n, s, owner, depth=0):
        if depth >= 192:
            raise ValueError("nesting limit")
        t = n.type
        if t == "export_statement":
            decl, val = attr(n, "declaration"), attr(n, "value")
            default = any(c.type == "default" for c in n.children)
            if decl is not None:
                if decl.type in FUNCTION:
                    name = name_of(attr(decl, "name"))
                    self.exports["default" if default else name] = Ref(decl, s) if not name else name
                else:
                    for var in decl.named_children:
                        if var.type == "variable_declarator":
                            name = name_of(attr(var, "name"))
                            if name:
                                self.exports[name] = name
            elif val is not None and default:
                self.exports["default"] = Ref(val, s)
            elif attr(n, "source") is None:
                for clause in children(n):
                    for sp in children(clause) if clause.type == "export_clause" else []:
                        name = name_of(attr(sp, "name"))
                        if name:
                            self.exports[name_of(attr(sp, "alias")) or name] = name

        if t == "import_statement":
            source = literal(attr(n, "source"))
            if any(token.type == "type" for token in n.children):
                source = None
            for clause in children(n):
                if clause.type != "import_clause":
                    continue
                for part in children(clause):
                    if part.type == "identifier":
                        s.set(txt(part), Imported(source, "default"))
                    elif part.type == "namespace_import":
                        s.set(txt(part.named_children[-1]), Imported(source, "*"))
                    elif part.type == "named_imports":
                        for sp in children(part):
                            name = name_of(attr(sp, "name"))
                            if name:
                                s.set(name_of(attr(sp, "alias")) or name, UNKNOWN if any(token.type == "type" for token in sp.children) else Imported(source, name))
            return

        if t == "variable_declarator":
            decl, val = n.parent, attr(n, "value")
            names = attr(n, "name")
            immutable = attr(decl, "kind") is not None and txt(attr(decl, "kind")) == "const"
            dest = s.var_scope if decl.type == "variable_declaration" else s
            for name in pattern_names(names):
                dest.set(name, Ref(val, s) if immutable and names.type == "identifier" and val is not None else UNKNOWN)
        if t in {"class_declaration", "enum_declaration"}:
            s.set(name_of(attr(n, "name")), UNKNOWN)

        if t in FUNCTION:
            if t in {"function_declaration", "generator_function_declaration"}:
                s.set(name_of(attr(n, "name")), Ref(n, s))
            fn = Function(owner is None)
            if owner is None and s.parent is None:
                if t in {"function_declaration", "generator_function_declaration"}:
                    fn.name = name_of(attr(n, "name")) or ""
                elif n.parent is not None and n.parent.type == "variable_declarator":
                    fn.name = name_of(attr(n.parent, "name")) or ""
            self.functions[n.id] = fn
            s, owner = Scope(self, s), fn
            s.var_scope = s
            body = attr(n, "body")
            if body is not None and not any(v.type in {"async", "*"} for v in n.children):
                if body.type == "statement_block":
                    contents = children(body)
                    fn.total_return = bool(contents and contents[-1].type == "return_statement")
                else:
                    fn.total_return = True
                    fn.returns.append(Ref(body, s))
            params = attr(n, "parameters")
            for p in children(params) if params is not None else [attr(n, "parameter")]:
                if p is None:
                    continue
                pat = attr(p, "pattern") or attr(p, "left") or p
                d = attr(p, "value") or attr(p, "right")
                param = Param(Ref(d, s) if d is not None else OMITTED)
                fn.params.append(param)
                for name in pattern_names(pat):
                    s.set(name, param if pat.type == "identifier" else UNKNOWN)
            if t in {"function_expression", "generator_function"}:
                s.set(name_of(attr(n, "name")), Ref(n, s))
        elif t in {"statement_block", "catch_clause", "for_statement", "for_in_statement", "switch_body"}:
            s = Scope(self, s)
            if t == "catch_clause":
                for name in pattern_names(attr(n, "parameter")):
                    s.set(name, UNKNOWN)

        if t in {"assignment_expression", "augmented_assignment_expression", "update_expression", "unary_expression"}:
            left = attr(n, "left") or attr(n, "argument")
            if left is not None and (t != "unary_expression" or txt(attr(n, "operator")) == "delete"):
                member = left.type in {"member_expression", "subscript_expression"}
                first_prop = name_of(attr(left, "property")) or literal(attr(left, "index"))
                while left.type in {"member_expression", "subscript_expression"}:
                    left = attr(left, "object")
                if left.type == "identifier":
                    self.writes.append((s, txt(left), member))
                    if member and txt(left) in {"window", "globalThis", "self"} and first_prop == "fetch":
                        self.writes.append((s, "fetch", False))

        if t == "return_statement" and owner:
            expressions = children(n)
            owner.returns.append(Ref(expressions[0], s) if len(expressions) == 1 else OMITTED)
        if t == "call_expression":
            c = Call(Ref(n, s), owner)
            self.calls.append(c)
            if owner:
                owner.calls.append(c)
        for child in n.named_children:
            if child.named_child_count or child.type in FUNCTION:
                self.visit(child, s, owner, depth + 1)


class TransportIndex:
    def __init__(self):
        self.units = defaultdict(list)
        self.gaps = []
        self.unresolved = {"count": 0, "examples": []}
        self._resolved = {}
        self.bytes_indexed = 0

    def add(self, path, base, source, parser, emit=True):
        if not parser:
            self.gaps.append(f"{path}:{base} JS/TS 解析器不可用")
            return
        try:
            data = source.encode("utf-8")
            if self.bytes_indexed + len(data) > 24 * 1024 * 1024:
                self.gaps.append(f"{path}:{base} 超出前端静态分析总大小上限")
                return
            self.bytes_indexed += len(data)
            root = parser.parse(data).root_node
            if root.has_error or root.descendant_count > 200_000:
                raise ValueError("parse error")
            self.units[path].append(Unit(path, base, source, root, emit))
        except (ValueError, RecursionError):
            self.gaps.append(f"{path}:{base} 脚本语法或嵌套超出可解析范围")

    def imported(self, s, symbol):
        source = symbol.path or ""
        if not source.startswith("."):
            return ("axios",) if source == "axios" and symbol.name in {"default", "*"} else UNKNOWN
        key = (s.module.path, source)
        if key not in self._resolved:
            base = posixpath.normpath(posixpath.join(posixpath.dirname(key[0]), source))
            suffix = PurePosixPath(base).suffix
            candidates = [base] if suffix else [base + tail for tail in
                (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", "/index.ts", "/index.js")]
            hits = [mods[0] for item in candidates if len(mods := self.units.get(item, [])) == 1]
            self._resolved[key] = hits[0] if len(hits) == 1 else None
        mod = self._resolved[key]
        if not mod:
            return UNKNOWN
        return mod if symbol.name == "*" else self.exported(mod, symbol.name)

    @staticmethod
    def exported(unit, name):
        exp = unit.exports.get(name, UNKNOWN)
        return unit.scope.names.get(exp, UNKNOWN) if isinstance(exp, str) else exp

    def deref(self, r, env, depth=0):
        if depth > 18 or not isinstance(r, Ref):
            return r if depth <= 18 else UNKNOWN
        n, s = r.n, r.s
        if n.type in WRAPPED:
            cs = children(n)
            return self.deref(r.at(cs[0]), env, depth + 1) if cs else UNKNOWN
        if n.type in {"identifier", "shorthand_property_identifier", "undefined"}:
            name = txt(n)
            scope = s.find(name)
            obj = scope.names[name] if scope else MISSING
            if obj is MISSING:
                return ("global", name)
            if isinstance(obj, Imported):
                obj = self.imported(s, obj)
            if isinstance(obj, Param):
                if obj not in env:
                    return UNKNOWN
                arg, outer = env[obj]
                return self.deref(arg, outer, depth + 1)
            return self.deref(obj, env, depth + 1)
        if n.type in FUNCTION:
            return s.module.functions.get(n.id, UNKNOWN)
        if n.type in {"member_expression", "subscript_expression"}:
            obj = self.deref(r.at(attr(n, "object")), env, depth + 1)
            prop = name_of(attr(n, "property")) if n.type == "member_expression" else literal(attr(n, "index"))
            if prop is None:
                return UNKNOWN
            if isinstance(obj, Unit):
                return self.deref(self.exported(obj, prop), env, depth + 1)
            if isinstance(obj, Ref) and obj.n.type == "object":
                result = UNKNOWN
                for field_ in children(obj.n):
                    key = name_of(attr(field_, "key") or attr(field_, "name"))
                    if field_.type == "spread_element" or (field_.type == "pair" and key is None):
                        result = UNKNOWN  # may replace prior property
                    elif key == prop:
                        is_accessor = any(v.type in {"get", "set"} for v in field_.children)
                        result = UNKNOWN if is_accessor else obj.at(field_ if field_.type == "method_definition" else attr(field_, "value"))
                return self.deref(result, env, depth + 1)
            if obj in (("global", "window"), ("global", "globalThis"), ("global", "self")) and prop == "fetch":
                return UNKNOWN if s.module.global_fetch_unsafe else ("global", "fetch")
            if obj == ("axios",) and prop.upper() in VERBS:
                return ("verb", prop.upper())
            if isinstance(obj, Ref) and obj.n.type == "new_expression" and prop == "open":
                ctor = self.deref(obj.at(attr(obj.n, "constructor")), env, depth + 1)
                if ctor == ("global", "XMLHttpRequest"):
                    return ("xhr",)
            return UNKNOWN
        return r

    @staticmethod
    def join_url(left, right):
        if left is None:
            return None
        if re.search(r"[?#]", left):
            return left
        if MAYBE_QUERY in left:
            return left if right == "" or right is not None and right.startswith(("?", "#", MAYBE_QUERY)) else None
        return left + right if right is not None else None

    def bind(self, fn, args, env):
        nested = dict(env)
        for i, p in enumerate(fn.params):
            if i >= len(args) or self.deref(args[i], env) in {OMITTED, ("global", "undefined")}:
                nested[p] = (p.default, dict(nested))
            else:
                nested[p] = (args[i], env)
        return nested

    def part(self, r, env, depth=0):
        """String prefix through the first question mark/fragment, no evaluation."""
        if depth > 20:
            return None
        obj = self.deref(r, env)
        if not isinstance(obj, Ref):
            return None
        n, t = obj.n, obj.n.type
        if t == "string":
            return literal(n)
        if t == "number":
            return txt(n) if re.fullmatch(r"\d+", txt(n)) else None
        if t == "template_string":
            result = ""
            for item in children(n):
                if "?" in result or "#" in result:
                    break
                if item.type == "string_fragment":
                    result = self.join_url(result, txt(item))
                elif item.type == "template_substitution" and len(children(item)) == 1:
                    expr = children(item)[0]
                    val = self.part(obj.at(expr), env, depth + 1)
                    if val is None:
                        # A named value can represent one parameter *segment*. No
                        # heuristic for arbitrary calls, dynamic prefixes or suffixes.
                        if not re.fullmatch(r"[$\w]+(?:\.[$\w]+)*", txt(expr)):
                            return None
                        val = SLOT
                    result = self.join_url(result, val)
                else:
                    return None
                if result is None:
                    return None
            return result
        if t == "call_expression":
            target = self.deref(obj.at(attr(n, "function")), env)
            if isinstance(target, Function) and target.total_return and len(target.returns) == 1:
                params = [obj.at(a) for a in children(attr(n, "arguments"))]
                if not any(a.n.type == "spread_element" for a in params):
                    return self.part(target.returns[0], self.bind(target, params, env), depth + 1)
        if t == "binary_expression" and txt(attr(n, "operator")) == "+":
            l = self.part(obj.at(attr(n, "left")), env, depth + 1)
            if l is None or re.search(r"[?#]", l):
                return l
            right = self.part(obj.at(attr(n, "right")), env, depth + 1)
            return self.join_url(l, right)
        if t == "ternary_expression":
            a, b = (self.part(obj.at(attr(n, k)), env, depth + 1) for k in ("consequence", "alternative"))
            # Both alternatives imply the same route (e.g. an optional query).
            if a is not None and b is not None:
                if a == b:
                    return a
                base = re.split(r"[?#\x02]", a, 1)[0]
                if base == re.split(r"[?#\x02]", b, 1)[0]:
                    return base + ("?" if re.search(r"[?#]", a) and re.search(r"[?#]", b) else MAYBE_QUERY)
        return None

    def method(self, r, env, depth=0):
        if depth > 18:
            return UNKNOWN
        if isinstance(r, Ref) and r.n.type in WRAPPED:
            return self.method(r.at(children(r.n)[0]), env, depth + 1)
        if isinstance(r, Ref) and r.n.type in {"identifier", "shorthand_property_identifier"}:
            name = txt(r.n)
            bindings = r.s.module.alias_bindings(r.s, name)
            if bindings & r.s.module.unsafe_options:
                return UNKNOWN
            scope = r.s.find(name)
            v = scope.names[name] if scope else UNKNOWN
            if isinstance(v, Param) and v in env:
                arg, outer = env[v]
                return self.method(arg, outer, depth + 1)
            if isinstance(v, Ref):
                return self.method(v, env, depth + 1)
        obj = self.deref(r, env)
        if obj is OMITTED or obj == ("global", "undefined"):
            return OMITTED
        if depth > 12 or not isinstance(obj, Ref) or obj.n.type != "object":
            return UNKNOWN
        method = OMITTED
        for item in children(obj.n):
            if item.type == "spread_element":
                cs = children(item)
                spread = self.method(obj.at(cs[0]), env, depth + 1) if cs else UNKNOWN
                if spread is not OMITTED:
                    method = spread
                continue
            key = name_of(attr(item, "key") or attr(item, "name") or item)
            if key is None:
                method = UNKNOWN  # unknown computed key can overwrite 'method'
            elif key == "__proto__":
                method = UNKNOWN
            elif key == "method":
                value = self.deref(obj.at(attr(item, "value") or item), env)
                val = literal(value.n) if isinstance(value, Ref) else None
                method = val.upper() if val and val.upper() in VERBS else UNKNOWN
        return method

    @staticmethod
    def mark_escape(c, node):
        s = c.ref.s
        if node is None or node.type != "identifier":
            return set()
        bindings = s.module.alias_bindings(s, txt(node))
        s.module.unsafe_options.update(bindings)
        params = {scope.names[name] for scope, name in bindings if isinstance(scope.names[name], Param)}
        s.module.tainted_params.update(params)
        return params

    def rows(self):
        calls = [c for units in self.units.values() for u in units for c in u.calls]
        interesting = set()
        for c in calls:
            c.target = self.deref(c.ref.at(attr(c.ref.n, "function")), {})
            if isinstance(c.target, tuple) and (c.target in {("global", "fetch"), ("xhr",)} or c.target[0] == "verb"):
                interesting.add(c.owner)
            elif not isinstance(c.target, Function):
                # A foreign callback can mutate its inputs or receiver by reference.
                nodes = children(attr(c.ref.n, "arguments"))
                func = attr(c.ref.n, "function")
                if func.type in {"member_expression", "subscript_expression"}:
                    nodes.append(attr(func, "object"))
                for node in nodes:
                    self.mark_escape(c, node)
        tainted = set().union(*(u.tainted_params for units in self.units.values() for u in units))
        # Propagate writes in known callees to their callers' options.
        for _ in range(6):
            newly = set()
            for c in calls:
                if isinstance(c.target, Function):
                    for arg, param in zip(children(attr(c.ref.n, "arguments")), c.target.params):
                        if param in tainted:
                            newly.update(self.mark_escape(c, arg))
            if newly.issubset(tainted):
                break
            tainted.update(newly)
        # Only follow bounded, statically bound functions; never evaluate JS.
        for _ in range(4):
            new = {c.owner for c in calls if isinstance(c.target, Function) and c.target in interesting}
            if new.issubset(interesting):
                break
            interesting.update(new)
        seen, result, witnessed, possible = set(), [], set(), []
        for c in calls:
            if not c.ref.s.module.emit:
                continue
            if (c.target in {("global", "fetch"), ("xhr",)}
                or isinstance(c.target, tuple) and c.target[0] == "verb"
                or isinstance(c.target, Function) and c.target.top_level and c.target in interesting):
                possible.append(c)
            else:
                continue
            for path, method, chain in self.expand(c, {}, (), interesting, [90]):
                witnessed.update(chain)
                anchors = [v.anchor() for v in chain]
                key = (path, method, tuple((a["file_path"], a["line_number"], v.ref.n.start_byte) for a, v in zip(anchors, chain)))
                if key not in seen:
                    seen.add(key)
                    if len(result) >= 20_000:
                        self.gaps.append("前端静态调用达到 20000 条上限")
                        return result
                    result.append({**anchors[0], "method": method, "path": path,
                        "kind": "http" if len(chain) == 1 else "http_wrapper",
                        "raw_expr": txt(c.ref.n)[:160], "call_chain": anchors})
        for c in possible:
            if c not in witnessed:
                self.unresolved["count"] += 1
                if len(self.unresolved["examples"]) < 120:
                    self.unresolved["examples"].append({**c.anchor(),
                        "reason": "已定位请求或其封装，但不能静态确定方法和路径"})
        return result

    def expand(self, c, env, chain, interesting, budget):
        if c in chain or len(chain) > 4 or not budget[0]:
            return
        budget[0] -= 1
        r, t = c.ref, c.target
        args = [r.at(a) for a in children(attr(r.n, "arguments"))]
        if any(arg.n.type == "spread_element" for arg in args):
            return
        if isinstance(t, Function):
            if t not in interesting or not t.top_level:
                return
            nested = self.bind(t, args, env)
            for inner in t.calls:
                if ((isinstance(inner.target, Function) and inner.target in interesting)
                        or inner.target in {("global", "fetch"), ("xhr",)}
                        or isinstance(inner.target, tuple) and inner.target[0] == "verb"):
                    yield from self.expand(inner, nested, (*chain, c), interesting, budget)
            return
        if not args or not isinstance(t, tuple):
            return
        if t == ("global", "fetch"):
            method = self.method(args[1] if len(args) > 1 else OMITTED, env)
            url_arg = args[0]
        elif t == ("xhr",) and len(args) > 1:
            verb = self.part(args[0], env)
            method = verb.upper() if verb and verb.upper() in VERBS else UNKNOWN
            url_arg = args[1]
        elif t[0] == "verb":
            # Axios config can override the route origin. Payload alone cannot.
            if len(args) > (2 if t[1] in {"PUT", "PATCH", "POST"} else 1):
                return
            method, url_arg = t[1], args[0]
        else:
            return
        if method is UNKNOWN:
            return
        url = self.part(url_arg, env)
        if not url:
            return
        path = re.split(r"[?#\x02]", url, 1)[0]
        if (not path.startswith("/") or path.startswith("//") or path.startswith(SKIP_PATH)
                or ASSET.search(path) or any(part in {".", ".."} for part in path.split("/"))
                or not re.fullmatch(r"[/\w.%~:@+!\x01-]+", path)
                or any(SLOT in p and p != SLOT for p in path.split("/"))):
            return
        yield path.replace(SLOT, "{param}"), "GET" if method is OMITTED else method, (*chain, c)

