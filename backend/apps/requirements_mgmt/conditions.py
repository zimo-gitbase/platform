"""Conservative observations from handler bodies. Never execute or import scanned code."""
from __future__ import annotations

import ast
import re

_PRIVATE = re.compile(r"passw|secret|token|credential|api_?key|cookie|authorization|private",re.I)
_STATE = {"status", "state", "phase", "stage", "mode"}


def _condition(node):
    if not isinstance(node, (ast.Compare, ast.BoolOp, ast.Name, ast.UnaryOp, ast.Attribute, ast.Subscript, ast.Call)):
        return ""
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            is_len = isinstance(child.func, ast.Name) and child.func.id == "len"
            # Record the literal field access expression as a static observation;
            # never call it or assume a default, return value, or data source.
            is_literal_get = (isinstance(child.func, ast.Attribute) and child.func.attr == "get"
                              and len(child.args) in (1, 2) and not child.keywords
                              and isinstance(child.args[0], ast.Constant)
                              and isinstance(child.args[0].value, str)
                              and all(isinstance(a, ast.Constant) for a in child.args))
            is_type_check = (isinstance(child.func,ast.Name) and child.func.id == "isinstance"
                             and len(child.args)==2 and not child.keywords and isinstance(child.args[1],ast.Name)
                             and child.args[1].id in ("str","int","float","bool","list","dict","tuple","set"))
            if not (is_len or is_literal_get or is_type_check):
                return ""
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if not re.fullmatch(r"[\w .-]{0,32}", child.value):
                return ""
    value = ast.unparse(node)
    return value if len(value) <= 150 and not _PRIVATE.search(value) else ""


def _status(stmt, resolve=None):
    if not isinstance(stmt, (ast.Raise, ast.Return)):
        return None
    expr = stmt.exc if isinstance(stmt, ast.Raise) else stmt.value
    if resolve and isinstance(stmt,ast.Return):
        proof = resolve(stmt)
        return proof["http_status"] if proof else None
    if isinstance(expr, ast.Call):
        for kw in expr.keywords:
            if kw.arg in ("status_code", "status") and isinstance(kw.value, ast.Constant):
                return kw.value.value
        if ast.unparse(expr.func).split(".")[-1] in ("HTTPException","abort") and expr.args:
            if isinstance(expr.args[0], ast.Constant):
                return expr.args[0].value
    if isinstance(expr, ast.Tuple) and len(expr.elts)>1 and isinstance(expr.elts[1], ast.Constant):
        return expr.elts[1].value
    return None


def _branches(statements, parents=(), resolve=None):
    for stmt in statements:
        if isinstance(stmt, ast.If):
            test = _condition(stmt.test)
            if not test:
                continue
            guard = " and ".join((*parents, test))
            for child in stmt.body:
                proof = resolve(child) if resolve else None
                status = proof["http_status"] if proof else _status(child, resolve)
                if type(status) is int and 100 <= status <= 599:
                    yield {"kind":"guard", "line_number":stmt.lineno, "outcome_line":child.lineno,
                           "condition":guard, "http_status":status, **(proof or {})}
                    break
                if isinstance(child,(ast.Return,ast.Raise)):
                    break
            yield from _branches(stmt.body, (*parents, test), resolve)
            yield from _branches(stmt.orelse, (*parents, f"not ({test})"), resolve)
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Dict):
            for key, value in zip(stmt.value.keys, stmt.value.values):
                if (isinstance(key, ast.Constant) and key.value in _STATE and isinstance(value, ast.Constant)
                        and isinstance(value.value, str) and re.fullmatch(r"[\w .-]{1,32}", value.value)
                        and not _PRIVATE.search(value.value)):
                    yield {"kind":"state", "line_number":stmt.lineno, "condition":" and ".join(parents),
                           "field":key.value, "value":value.value}


def localize_handlers(path, text, lines, routes, extract):
    """Restrict rule hints to the route body, never a neighbouring handler's window."""
    functions = {}
    if path.endswith(".py"):
        try:
            nodes = ast.parse(text).body
            for node in nodes:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in node.decorator_list:
                        functions[dec.lineno] = node
        except (SyntaxError, ValueError, RecursionError):
            pass
    starts = sorted({r["line_number"] for r in routes})
    ends = dict(zip(starts,starts[1:]+[len(lines)+1]))
    for route in routes:
        line = route["line_number"]
        fn = functions.get(line)
        if fn:
            route["handler"] = fn.name
            route["doc_summary"] = (ast.get_docstring(fn) or "")[:180]
            route.update(extract("\n".join(lines[fn.lineno-1:fn.end_lineno])))
            route["conditions"] = list(_branches(fn.body))
        elif len(starts)>1:
            route.update(extract("\n".join(lines[line-1:min(line+44,ends[line]-1)])))
            route["doc_summary"] = ""
        if path.endswith((".ts",".js",".mjs",".cjs")) and route["platform"]=="node_router":
            # Direct guard returns only. Do not guess through helper functions or nested branches.
            rows = lines[line-1:min(line+44,ends[line]-1)]
            for offset, source in enumerate(rows):
                if offset and re.match(r"^\s*}\s*\)", source):
                    break
                match = re.search(r"""\bif\s*\(\s*([\w.]+\s*(?:[<>]=?|[!=]={1,2})\s*(?:-?\d+|['"][\w -]{1,32}['"]))\s*\)\s*\{?\s*return\s+\w+\.status\((\d{3})\)""",source)
                if (match and not source.lstrip().startswith(("//","/*","*")) and
                        not _PRIVATE.search(match[1]) and 100<=int(match[2])<=599):
                    route.setdefault("conditions",[]).append({"kind":"guard", "line_number":line+offset,
                        "outcome_line":line+offset, "condition":match[1], "http_status":int(match[2])})


def describe(rule):
    if rule["kind"]=="state":
        name = f"{rule['field']} = {rule['value']}"
        return f"{rule['condition']} → {name}" if rule["condition"] else name
    out = f"{rule['condition']} → HTTP {rule['http_status']}"
    if rule.get("message"):
        out += f" · {rule['message_field']}：{rule['message']}"
    if rule.get("status_evidence"):
        refs = list(dict.fromkeys(f"{a['file_path']}:{a['line_number']}" for a in rule["status_evidence"]
                                  if a["kind"] in ("helper_default","helper_return","http_response")))
        if refs:
            out += " · 状态依据：" + "、".join(refs)
    return out


def review_steps(rule):
    if rule["kind"]=="state":
        return ("响应状态", "哪些操作和前置状态允许出现该结果？",
                "分别构造允许与不允许的前置状态，核对返回字段和持久化状态。")
    expr = rule["condition"]
    if rule["http_status"] in (401,403):
        return ("访问条件", "哪些角色和资源归属应当允许或拒绝访问？",
                "用条件两侧的身份访问同一隔离对象，检查响应及拒绝后的数据变化。")
    match = re.search(r"(?:[<>]=?|[!=]={1,2})\s*(-?\d{1,12})$",expr)
    if match:
        n = int(match[1])
        return ("输入边界", "允许范围是否包含临界值，单位和精度如何定义？",
                f"以 {n-1}、{n}、{n+1} 为探测值，其余条件固定，记录响应和副作用。")
    if rule["http_status"] >= 500:
        return ("异常分支", "发生异常时应保留哪些状态，何时允许重试？",
                "分别触发和解除该条件，比较重试前后的可见状态与数据。")
    return ("条件分支", "该条件是否适用，拒绝和成功分别应产生哪些结果？",
            "构造条件成立及不成立的对照输入，比较响应和状态。")
