"""Resolve executed JS/TS locations into component methods and inspect their direct branches.

No target code or build tooling runs here. Runtime frames, potential calls and
possible branch outcomes remain separate even when all three share a line.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict, deque
from functools import cached_property

from tree_sitter import Language, Parser
import tree_sitter_javascript
import tree_sitter_typescript

from .sources import Document, Point, SourceIndex

FUNCTION = {"function_declaration", "function_expression", "arrow_function", "method_definition",
            "generator_function", "generator_function_declaration"}
IDENTIFIER = re.compile(r"^[a-zA-Z_$\u0080-\uffff][\w$]*(?:\??\.[a-zA-Z_$\u0080-\uffff][\w$]*)*$")
SENSITIVE = re.compile(r"auth(?:orization)?\b|pass(?:word|phrase)|cookie|secret|token|credential|api_?key|private_?key", re.I)
LANGUAGES = {".js": Language(tree_sitter_javascript.language()),
             ".ts": Language(tree_sitter_typescript.language_typescript()),
             ".tsx": Language(tree_sitter_typescript.language_tsx())}
MAX_AST_BYTES = 3 * 1024 * 1024


def _text(node):
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _identifier(node):
    value = _text(node)
    return value if len(value) <= 120 and IDENTIFIER.fullmatch(value) else ""


def _ancestor(node, types):
    while node is not None and node.type not in types:
        node = node.parent
    return node


def _within(node):
    """Only this function's body. Never attribute a nested callback to its parent."""
    if node is None:
        return
    pending = [node]
    while pending:
        child = pending.pop()
        if child.type in FUNCTION:
            continue
        yield child
        pending.extend(reversed(child.named_children))


def _symbol(fn):
    name = _identifier(fn.child_by_field_name("name"))
    if fn.type == "method_definition":
        parent = _ancestor(fn, {"class_declaration", "class"})
        prefix = _identifier(parent.child_by_field_name("name")) if parent else ""
        return ".".join(filter(None, [prefix, name])) or "(method)"
    parent = fn.parent
    if not name and parent:
        name = _identifier(parent.child_by_field_name("name") or parent.child_by_field_name("left"))
        if parent.type == "arguments" and parent.parent.type == "call_expression":
            call = _identifier(parent.parent.child_by_field_name("function"))
            name = (call or "event") + " callback"
    return name or "(anonymous)"


def _expression(node):
    """Short predicate only. Reject comments, interpolated text and sensitive expressions."""
    if node is None or node.end_byte-node.start_byte > 280:
        return ""
    raw = _text(node)
    if SENSITIVE.search(raw) or any(n.type in {"comment", "template_string", "regex", "ERROR"}
                                   for n in _within(node)):
        return ""
    for token in _within(node):
        if token.type == "string" and not re.fullmatch(r"""['"][\w. -]{0,28}['"]""", _text(token)):
            return ""
    return " ".join(raw.split())[:210]


def _effect(node):
    """A single local action (not the text of the entire branch)."""
    if not node:
        return ""
    if node.type in {"statement_block", "else_clause", "expression_statement"}:
        for child in node.named_children:
            if child.type == "if_statement":
                return ""  # different condition, never flatten it
            effect = _effect(child)
            if effect:
                return effect
    if node.type == "call_expression":
        callee = _identifier(node.child_by_field_name("function"))
        if callee and not SENSITIVE.search(callee) and not callee.startswith("console."):
            return f"调用 {callee}()"
    if node.type == "assignment_expression":
        left = _identifier(node.child_by_field_name("left"))
        right = node.child_by_field_name("right")
        if left and right and not SENSITIVE.search(left):
            if right.type in {"true", "false", "number", "null", "undefined"} or _text(right) in ("[]", "{}"):
                return f"{left} = {_text(right)}"
            if right.type == "call_expression":
                return _effect(right) or f"更新 {left}"
            return f"更新 {left}"
    if node.type == "return_statement":
        if not node.named_children:
            return "提前返回"
        value = node.named_children[0]
        if value.type in {"true", "false", "number", "null", "undefined"} or _text(value) in ("[]", "{}"):
            return f"返回 {_text(value)}"
        return _effect(value)
    if node.type == "throw_statement":
        return "抛出异常"
    return ""


class Script:
    def __init__(self, doc: Document, begin=0, end=None):
        self.doc = doc
        self.begin = begin
        self.end = len(doc.text) if end is None else end
        data = doc.text[self.begin:self.end].encode()
        if len(data) > MAX_AST_BYTES:
            raise ValueError("ast_budget")
        ext = posixpath.splitext(doc.path)[1].lower()
        if ext == ".vue" and not begin:
            raise ValueError("component_preprocessor_not_resolved")
        self.tree = Parser(LANGUAGES.get(ext, LANGUAGES[".js"])).parse(data)
        self.first_line = doc.text.count("\n", 0, begin) + 1
        self.first_col = len(doc.text[doc.offsets[self.first_line-1]:begin].encode("utf-16-le"))//2

    def at(self, point):
        offset = point.doc.index(point.line, point.column)
        byte = len(self.doc.text[self.begin:offset].encode())
        leaf = self.tree.root_node.descendant_for_byte_range(byte, byte+1)
        return _ancestor(leaf, FUNCTION)

    def ref(self, node, symbol):
        row, col = node.start_point
        line = self.first_line + row
        start = self.first_col if row == 0 else 0
        snippet = self.doc.lines[line-1]
        if start:
            snippet = snippet.encode("utf-16-le")[2*start:].decode("utf-16-le")
        prefix = snippet.encode()[:col].decode("utf-8", errors="replace")
        return self.doc.ref(line, symbol, column=start+len(prefix.encode("utf-16-le"))//2+1)

    @cached_property
    def global_names(self):
        names=set()
        for node in _within(self.tree.root_node):
            if node.type=="variable_declarator":
                names.add(_identifier(node.child_by_field_name("name")))
            elif node.type=="assignment_expression":
                names.add(_identifier(node.child_by_field_name("left")))
        return names

    @cached_property
    def bindings(self):
        definitions, imports = defaultdict(list), defaultdict(list)
        for node in self.tree.root_node.named_children:
            if node.type == "export_statement":
                node = node.child_by_field_name("declaration")
                if node is None:
                    continue
            if node.type == "import_statement":
                path = _text(node.child_by_field_name("source"))[1:-1]
                if not path.startswith(("./", "../")):
                    continue
                for item in _within(node):
                    if item.type == "import_specifier":
                        original = _identifier(item.child_by_field_name("name"))
                        local = _identifier(item.child_by_field_name("alias")) or original
                        imports[local].append((path, original))
            if node.type in FUNCTION:
                definitions[_symbol(node)].append(node)
            if node.type in {"lexical_declaration", "variable_declaration"}:
                for decl in node.named_children:
                    fn = decl.child_by_field_name("value")
                    if fn and fn.type in FUNCTION:
                        definitions[_identifier(decl.child_by_field_name("name"))].append(fn)
        return definitions, imports

    def branches(self, fn):
        symbol = _symbol(fn)
        for node in _within(fn.child_by_field_name("body")):
            if node.type == "if_statement":
                cond = node.child_by_field_name("condition")
                predicate = _expression(cond)
                if not predicate:
                    continue
                for branch in ("consequence", "alternative"):
                    stmt = node.child_by_field_name(branch)
                    effect = _effect(stmt)
                    if effect:
                        yield {"kind": "guard", "condition": predicate, "branch": branch == "consequence",
                               "context": _enclosing_conditions(node, fn),
                               "effect": effect, "source": self.ref(cond, symbol),
                               "effect_source": self.ref(stmt, symbol)}
            elif node.type == "catch_clause":
                effect = _effect(node.child_by_field_name("body"))
                if effect:
                    yield {"kind": "exception", "condition": "捕获异常", "effect": effect,
                           "source": self.ref(node, symbol)}
            elif node.type == "call_expression":
                method = node.child_by_field_name("function")
                if not method or method.type != "member_expression":
                    continue
                prop = _identifier(method.child_by_field_name("property"))
                args = node.child_by_field_name("arguments")
                if prop not in ("catch", "filter") or not args or not args.named_children:
                    continue
                callback = args.named_children[0]
                if callback.type not in FUNCTION:
                    continue
                body = callback.child_by_field_name("body")
                if prop == "catch":
                    effect = _effect(body)
                    if effect:
                        yield {"kind": "exception", "condition": "异步操作被拒绝", "effect": effect,
                               "source": self.ref(callback, symbol)}
                elif body and body.type in {"binary_expression", "call_expression"}:
                    condition = _expression(body)
                    if condition:
                        yield {"kind": "filter", "condition": condition, "effect": "只保留满足条件的项",
                               "source": self.ref(body, symbol)}


def _enclosing_conditions(node, fn):
    conditions = []
    parent = node.parent
    while parent is not None and parent != fn:
        if parent.type == "if_statement":
            expr = _expression(parent.child_by_field_name("condition"))
            positive = parent.child_by_field_name("consequence") == node
            conditions.append({"condition": expr or "条件未解析", "branch": positive})
        node, parent = parent, parent.parent
    return list(reversed(conditions))



# A narrow, generic static bridge for the REST table-path convention. It only
# recognizes literal path prefixes and directly bound function parameters. No
# query strings, tokens, host names, argument values or inferred methods are
# returned. A source path is never a claim of an executed or deployed request.
_TABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}(?=$|[/?#])")


def _concat_terms(node):
    if node is None:
        return []
    if node.type == "binary_expression":
        operator=node.child_by_field_name("operator")
        if _text(operator)=="+" or any(c.type=="+" for c in node.children):
            return _concat_terms(node.child_by_field_name("left"))+_concat_terms(node.child_by_field_name("right"))
    if node.type=="parenthesized_expression" and len(node.named_children)==1:
        return _concat_terms(node.named_children[0])
    return [node]


def _literal_start(node):
    """Return only the initial literal and whether it is the entire expression."""
    if node is None:return "",False
    if node.type=="string":
        text=_text(node)
        return (text[1:-1],True) if len(text)<500 and "\\" not in text else ("",False)
    if node.type=="template_string":
        value=""
        for child in node.named_children:
            if child.type=="template_substitution":return value,False
            if child.type!="string_fragment" or "\\" in _text(child):return "",False
            value+=_text(child)
            if len(value)>500:return "",False
        return value,True
    if node.type in ("binary_expression","parenthesized_expression"):
        terms=_concat_terms(node)
        if len(terms)==1 and terms[0] is node:return "",False
        value=""
        for term in terms:
            prefix,complete=_literal_start(term)
            value+=prefix
            if len(value)>500:return "",False
            if not complete:return value,False
        return value,True
    return "",False


def _table_prefix(value,complete):
    m=_TABLE_NAME.match(value)
    if not m:return ""
    # A bare literal followed by a dynamic suffix might be a different table
    # name. Require a full literal or an explicit delimiter.
    if m.end()==len(value) and not complete:return ""
    return m.group()


def _bound_tables(fn,arguments):
    params=fn.child_by_field_name("parameters")
    if params is None or arguments is None:return {}
    bindings={}
    for param,arg in zip(params.named_children,arguments.named_children):
        if param.type!="identifier":continue
        name=_identifier(param)
        prefix,complete=_literal_start(arg)
        table=_table_prefix(prefix,complete)
        if name and table:bindings[name]=table
    return bindings


def _rest_fetches(script,fn,bound=None,callsite=None):
    bound=bound or {}
    body=fn.child_by_field_name("body")
    # A directly reassigned parameter or a local shadow is not a stable binding.
    invalid=set()
    for n in _within(body):
        if n.type=="variable_declarator":invalid.add(_identifier(n.child_by_field_name("name")))
        elif n.type in ("assignment_expression","augmented_assignment_expression"):
            invalid.add(_identifier(n.child_by_field_name("left")))
    params=fn.child_by_field_name("parameters")
    shadowed={_identifier(n) for n in _within(params) if n.type=="identifier"}
    globals_declared=set(script.bindings[0])|set(script.bindings[1])|script.global_names
    for n in _within(body):
        if n.type!="call_expression":continue
        name=_identifier(n.child_by_field_name("function"))
        if name not in ("fetch","window.fetch","globalThis.fetch") or name.split(".")[0] in (invalid|shadowed|globals_declared):continue
        args=n.child_by_field_name("arguments")
        if not args or not args.named_children:continue
        terms=_concat_terms(args.named_children[0])
        for i,term in enumerate(terms):
            text,complete=_literal_start(term)
            # Only a literal standard API prefix, optionally in a URL.
            m=re.match(r'(?:https?://[^/\s]+)?(/rest/v1/)(.*)$',text)
            if not m:continue
            suffix=m.group(2)
            table=_table_prefix(suffix,complete and i==len(terms)-1) if suffix else ""
            if not table and not suffix and complete and i+1<len(terms):
                nxt=terms[i+1]
                prefix,done=_literal_start(nxt)
                table=_table_prefix(prefix,done and i+1==len(terms)-1)
                if not table:
                    k=_identifier(nxt)
                    if k and k not in invalid and i+1==len(terms)-1:table=bound.get(k,"")
            if not table:continue
            result={"table":table,"basis":"bound_static_rest_path" if callsite else "literal_static_rest_path",
                    "execution":"unknown","source":script.ref(n,_symbol(fn))}
            if callsite:result["callsite"]=callsite
            yield result


class ComponentFlow:
    def __init__(self, index: SourceIndex):
        self.index = index
        self.scripts = {}

    def script(self, doc, begin=0, end=None):
        key = doc.source_id, doc.path, begin, end if end is not None else len(doc.text)
        if key not in self.scripts:
            self.scripts[key] = Script(doc, begin, end)
        return self.scripts[key]

    def _callee(self, script, fn, callee, shadowed):
        if callee.startswith("this.") and callee.count(".") == 1:
            body = _ancestor(fn, {"class_body"})
            if body:
                methods = [n for n in body.named_children if n.type == "method_definition"
                           and _identifier(n.child_by_field_name("name")) == callee[5:]]
                if len(methods) == 1:
                    return script, methods[0], "class_method"
            return None
        if "." in callee or callee in shadowed:
            return None
        definitions, imports = script.bindings
        local, imported = definitions.get(callee, []), imports.get(callee, [])
        if len(local) + len(imported) != 1:
            return None
        if local:
            return script, local[0], "local_definition"
        path, original = imported[0]
        prefix = posixpath.normpath(posixpath.join(posixpath.dirname(script.doc.path), path))
        candidates = [self.index.files[(script.doc.source_id, prefix + ext)]
                      for ext in ("", ".ts", ".js", ".tsx", ".mjs", ".jsx", "/index.ts", "/index.js")
                      if (script.doc.source_id, prefix + ext) in self.index.files]
        if len(candidates) != 1:
            return None
        target = self.script(candidates[0])
        matches = target.bindings[0].get(original, [])
        if len(matches) == 1 and _ancestor(matches[0], {"export_statement"}):
            return target, matches[0], "relative_import"
        return None

    def describe(self, points):
        """Static edges are hypotheses, never evidence of runtime execution."""
        pending = deque()
        seen, gaps = set(), set()
        functions, calls, rules, rest = [], [], [], []
        for point in points:
            try:
                script = self.script(point.doc, point.begin, point.end)
                fn = script.at(point)
                if fn is None:
                    gaps.add("enclosing_function_not_found")
                    continue
                pending.append((script, fn, 0))
            except (ValueError, OverflowError, RecursionError):
                gaps.add("script_not_parsed")
        while pending:
            script, fn, depth = pending.popleft()
            key = script.doc.source_id, script.doc.path, script.begin, fn.start_byte
            if key in seen:
                continue
            if len(seen) >= 96 or len(calls) >= 384:
                gaps.add("static_traversal_budget")
                break
            seen.add(key)
            if fn.has_error:
                gaps.add("syntax_incomplete")
                continue
            source = script.ref(fn, _symbol(fn))
            for ref in _rest_fetches(script,fn):
                if ref not in rest and len(rest)<160:rest.append(ref)
            functions.append({"source": source, "basis": "runtime_frame" if not depth else "static_inference"})
            for rule in script.branches(fn):
                rules.append({**rule, "basis": "static_inference", "execution": "unknown",
                              "function_basis": functions[-1]["basis"]})
            body = fn.child_by_field_name("body")
            shadowed = {_identifier(n) for n in _within(fn.child_by_field_name("parameters")) if n.type == "identifier"}
            shadowed.add(_identifier(fn.child_by_field_name("parameter")))
            shadowed.update(_identifier(n.child_by_field_name("name")) for n in _within(body)
                            if n.type == "variable_declarator")
            for node in _within(body):
                if node.type != "call_expression":
                    continue
                call = node.child_by_field_name("function")
                name = _identifier(call)
                if not name:
                    if call and call.type == "subscript_expression":
                        gaps.add("dynamic_dispatch")
                    continue
                args = node.child_by_field_name("arguments")
                if args and any(re.fullmatch(r"""['"][\w./-]+\.[cm]?js['"]""", _text(n))
                                for n in args.named_children if n.type == "string"):
                    gaps.add("lazy_module_unconfirmed")
                try:
                    result = self._callee(script, fn, name, shadowed)
                except (ValueError, OverflowError, RecursionError):
                    gaps.add("script_not_parsed")
                    continue
                if not result:
                    continue
                target, dest, kind = result
                bound=_bound_tables(dest,args)
                if bound:
                    caller=script.ref(node,_symbol(fn))
                    for ref in _rest_fetches(target,dest,bound,caller):
                        if ref not in rest and len(rest)<160:rest.append(ref)
                calls.append({"caller": script.ref(call, _symbol(fn)), "callee": target.ref(dest, _symbol(dest)),
                              "basis": kind, "execution": "unknown",
                              "conditions": _enclosing_conditions(node, fn)})
                if depth < 2:
                    pending.append((target, dest, depth+1))
                else:
                    gaps.add("call_depth_limit")
                if len(calls) >= 384:
                    gaps.add("static_traversal_budget")
                    break
        return {"functions": functions, "calls": calls, "rules": rules,"rest_table_references":rest, "gaps": sorted(gaps)}
