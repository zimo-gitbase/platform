"""Translate located observations into reviewable hypotheses, never acceptance decisions.

Only inspect source files already identified by the scanner. No target is imported,
no request is replayed, and no example, historical requirement or response value is read.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path

from .conditions import describe
from .django_routes import _method_body
from .ui_bindings import button_bindings

VERB = r"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)"
METHOD_TAG = re.compile(rf"(?:^|[：:；;，,。\n/]\s*)({VERB}(?:\s*[/、]\s*{VERB})*)(?![A-Za-z0-9_])\s*[:：]?")
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_PRIVATE = re.compile(r"token|secret|password|passwd|credential|api_?key|cookie|authorization|private_?key", re.I)
_STATE = {"status", "state", "phase", "stage", "mode"}
_AUTO = {"initial_load", "initial load", "navigation", "navigate", "page_load", "unknown", "page load"}
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def field_names(values):
    """Identifiers only: no values, redacted keys, dotted paths, or ad-hoc labels."""
    return list(dict.fromkeys(x for x in values or []
                              if isinstance(x, str) and _FIELD.fullmatch(x) and not _PRIVATE.search(x)))


def _method(ep):
    if ep.get("method"):
        return str(ep["method"]).upper()
    known = set().union(*(ep.get(k) or [] for k in ("be_methods", "fe_methods", "rt_methods"))) - {"ANY"}
    return known.pop() if len(known) == 1 else "ANY"


def _safe_note(text):
    # Freeform implementation comments are quoted as declarations, never instructions.
    parts = []
    for piece in re.split(r"[\n；;]+", str(text or "")):
        piece = re.sub(r"^(?:/[^\s：:]+)\s*[:：]?\s*", "", piece.strip())
        piece = re.sub(r"\s+", " ", piece).strip(" /，,；;：:。")
        if len(piece) < 2 or len(piece) > 300 or re.search(
                r"https?://|[{}<>|]|=>|(?:bearer|secret|passw\w*|token|api_?key)\s*[:=]\s*\S|[\w.%+-]+@[\w.-]+\.\w+", piece, re.I):
            continue
        if not re.search(r"[A-Za-z\u3400-\u9fff]", piece):
            continue
        if piece not in parts:
            parts.append(piece)
    return "；".join(parts)[:240]


def scoped_note(text, method, shared):
    """Select a documented method clause, not a neighbouring verb's operation."""
    raw = str(text or "").strip()
    tags = list(METHOD_TAG.finditer(raw))
    if not tags:
        return (_safe_note(raw), method != "ANY" and not shared)
    own = []
    for i, match in enumerate(tags):
        verbs = re.findall(VERB, match[1])
        if method in verbs:
            fragment = raw[match.end():tags[i + 1].start() if i + 1 < len(tags) else None]
            note = _safe_note(fragment)
            if note:
                own.append(note)
    if own:
        return "；".join(own)[:240], True
    # A neighbouring method's comment must never become this operation's title,
    # story or empirical check. An unbound method can retain a labelled context.
    return (_safe_note(raw), False) if method == "ANY" else ("", False)


def _label(value):
    text = " ".join(str(value or "").split())
    if (not 2 <= len(text) <= 70 or text.casefold() in _AUTO or re.search(
            r"[@<>|{}=]|https?://|\b\d{6,}\b|[A-Za-z0-9_-]{44,}", text, re.I)):
        return ""
    return text


def condition_checks(rule):
    """Use the expression as the test dimension, not the response status as a business oracle."""
    expr = rule.get("condition") or ""
    if rule["kind"] == "state":
        field = rule["field"]
        where = f"在 {expr} 对应的条件下" if expr else "定位到该返回分支后"
        return ("响应字段", f"响应中的 {field} 代表什么，是否还应改变持久化数据？",
                f"{where}，记录实际响应字段 {field}；仅在独立规则要求落库时另行读取隔离对象核对，返回值本身不能证明落库。")
    # No assumption of a particular unit or integer-only API.
    boundary = re.search(r"(?:[<>]=?|[!=]={1,2})\s*(-?\d{1,12})$", expr)
    if boundary:
        n = int(boundary[1])
        return ("输入边界", f"表达式 {expr} 涉及的单位、精度和允许范围由哪项独立规则定义？",
                f"固定其他条件，对照 {expr}；若输入为整数且值可合法构造，比较 {n-1}、{n}、{n+1}，"
                "否则按该输入实际精度选择界值两侧；记录实际响应与可见状态。")
    # A business value such as action == "role" is not an identity predicate.
    # AST limits this to identifiers and attributes; unsupported languages stay neutral.
    try:
        fields = {n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(ast.parse(expr, mode="eval"))
                  if isinstance(n, (ast.Name, ast.Attribute))}
    except (SyntaxError, ValueError, RecursionError):
        fields = set()
    mentions_identity = fields & {"is_authenticated", "has_permission", "role", "roles", "permissions"}
    access = rule.get("http_status") in (401, 403) and mentions_identity
    label = "访问条件" if access else "条件分支"
    return (label, f"当 {expr} 成立与不成立时，业务约定的可见结果分别是什么？",
            f"用已授权的隔离场景让 {expr} 分别成立和不成立，其余条件保持一致，比较实际响应和页面或对象的可见变化；不以源码状态码作为预期。")


def _node_dict(node):
    if not isinstance(node, ast.Dict):
        return {}
    return {k.value: v for k, v in zip(node.keys, node.values)
            if isinstance(k, ast.Constant) and field_names([k.value])}


def _source_anchor(impl):
    return {k: impl[k] for k in ("source_id", "repo_role", "file_path", "line_number")
            if impl.get(k) is not None}


class SourceReader:
    """A bounded, per-run parse cache. Match the function AND its declared source line."""
    def __init__(self, roots):
        self.roots = roots
        self.files = {}
        self.views = {}

    def _file(self, src):
        fp, sid = src.get("file_path"), src.get("source_id")
        # A supplied ID must not fall back to another checkout of the same role.
        root = self.roots.get(sid) if sid is not None else self.roots.get(src.get("repo_role"))
        if not root or not fp:
            return None
        try:
            p = (Path(root) / fp).resolve()
            if p.is_relative_to(Path(root).resolve()) and p.is_file() and p.stat().st_size <= 2 * 1024 * 1024:
                return p
        except (OSError, ValueError, RuntimeError):
            pass
        return None

    def controls(self, cs):
        chain = cs.get("call_chain") or []
        first = chain[0] if chain and isinstance(chain[0], dict) else {}
        # caller is supplied only for a unique, visible top-level declaration.
        caller = cs.get("caller") or (first.get("caller") if first.get("file_path") == cs.get("file_path")
                                      and first.get("line_number") == cs.get("line_number") else None)
        line = cs.get("line_number")
        if not caller or type(line) is not int or not str(cs.get("file_path", "")).endswith(".vue"):
            return []
        p = self._file(cs)
        if not p:
            return []
        if p not in self.views:
            try:
                self.views[p] = button_bindings(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                self.views[p] = (), {}
        bounds, by = self.views[p]
        if not bounds or not bounds[0] <= line <= bounds[1]:
            return []
        return [(n, label, caller) for n, raw in by.get(caller, []) if (label := _label(raw))]

    def function(self, impl):
        fp, handler, line = impl.get("file_path"), impl.get("handler"), impl.get("line_number")
        if not fp or not fp.endswith(".py") or not handler or not line:
            return None
        p = self._file(impl)
        if not p:
            return None
        if p not in self.files:
            defs = self.files[p] = {}
            try:
                module = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
                for fn in module.body:
                    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        for loc in (fn, *fn.decorator_list):
                            defs[fn.name, loc.lineno] = fn
            except (OSError, ValueError, SyntaxError, RecursionError, RuntimeError):
                return None
        return self.files[p].get((handler, line))


def _method_nodes(fn, impl, method):
    statements = fn.body
    args = fn.args.posonlyargs + fn.args.args
    if impl.get("platform") == "django" and args:
        statements = _method_body(fn.body, args[0].arg, method)

    def walk(node):
        if isinstance(node, _SCOPES):
            return
        # A remaining opaque method guard cannot justify method-specific field attribution.
        if isinstance(node, ast.If) and any(isinstance(c, ast.Attribute) and c.attr == "method"
                                            for c in ast.walk(node.test)):
            return
        yield node
        for child in ast.iter_child_nodes(node):
            yield from walk(child)

    for stmt in statements:
        yield from walk(stmt)


def _stub(fn, impl, method):
    """Explicit placeholder or no-op body, not "no return keys implies unimplemented"."""
    stmts = fn.body
    args = fn.args.posonlyargs + fn.args.args
    if impl.get("platform") == "django" and args:
        stmts = _method_body(stmts, args[0].arg, method)
    stmts = [v for v in stmts if not (isinstance(v, ast.Expr) and isinstance(v.value, ast.Constant)
                                       and isinstance(v.value.value, str))]
    if len(stmts) != 1:
        return None
    stmt = stmts[0]
    if isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                                       and stmt.value.value is Ellipsis):
        return stmt.lineno, "该方法体只有占位语句"
    if isinstance(stmt, ast.Raise):
        exc = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
            return stmt.lineno, "该方法体直接抛出 NotImplementedError"
    if isinstance(stmt, ast.Return) and (stmt.value is None or (isinstance(stmt.value, ast.Constant)
                                        and stmt.value.value is None) or (isinstance(stmt.value, ast.Dict)
                                        and not stmt.value.keys)):
        return stmt.lineno, "该方法体只有空返回；不能据此确认注释里的业务效果"
    return None


def _inspect_function(fn, impl, method):
    """Literal source shapes, never executed wire fields. Unknown wrapper stays unknown."""
    params = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
    for node in _method_nodes(fn, impl, method):
        if isinstance(node, ast.Return) and node.value:
            expr = node.value
            # A literal dictionary in a wrapper is NOT evidence of that wrapper's output.
            wrapped = isinstance(expr, ast.Call) and expr.args
            values = _node_dict(expr.args[0] if wrapped else expr)
            if values:
                keys = list(values)
                yield ("source_return_argument" if wrapped else "source_return_fields", node.lineno,
                       {"fields": keys}, ("返回调用的字典参数含 " if wrapped else "return 字典声明 ")
                       + "、".join(keys))
                for k, v in values.items():
                    if isinstance(v, ast.Name) and v.id in params and field_names([v.id]):
                        yield ("source_projection", node.lineno, {"field": k, "parameter": v.id},
                               f"返回表达式将形参 {v.id} 放在字段 {k}")
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            value = node.value.value
            for t in node.targets:
                if not isinstance(t, ast.Attribute) or not isinstance(t.value, ast.Name) or not field_names([t.attr]):
                    continue
                if type(value) is bool or (t.attr in _STATE and isinstance(value, str)
                        and re.fullmatch(r"[\w-]{1,26}", value) and not _PRIVATE.search(value)):
                    assignment = f"{t.value.id}.{t.attr} = {value!r}"
                    yield "source_assignment", node.lineno, {"field": t.attr, "expression": assignment}, f"源码有赋值 {assignment}"


def handler_scopes(modules):
    seen = defaultdict(set)
    for mod in modules:
        for ep in mod.get("endpoints") or []:
            for impl in ep.get("implementations") or []:
                seen[_key(impl)].add(_method(ep))
    return seen


def _key(impl):
    return (impl.get("source_id"), impl.get("repo_role"), impl.get("file_path"),
            impl.get("line_number"), impl.get("handler"))


def endpoint_behavior(ep, reader, scopes):
    method, path = _method(ep), ep["path"]
    ref = f"{method} {path}" if method != "ANY" else f"方法未定 {path}"
    obs = []

    def add(kind, detail, source=None, **extra):
        row = {"kind": kind, "detail": detail, "method": method, "path": path, **(source or {}), **extra}
        if row not in obs:
            obs.append(row)

    for impl in ep.get("implementations") or []:
        if impl.get("method") not in (None, method, "ANY"):
            continue
        src = _source_anchor(impl)
        name = impl.get("handler") or ""
        if name and re.fullmatch(r"[A-Za-z][\w.]{1,90}", name) and not _PRIVATE.search(name):
            add("handler_symbol", f"处理器标识 {name}", src, symbol=name)
        fn = reader.function(impl)
        # No file contents? Retain the scanner's note as context, not proof about the operation.
        doc = ast.get_docstring(fn) if fn is not None else impl.get("doc_summary")
        if doc:
            note, own = scoped_note(doc, method, len(scopes.get(_key(impl), [])) > 1)
            if note:
                kind = "handler_doc" if (own and fn is not None and impl.get("method") == method) else "handler_context"
                anchor = {**src, "line_number": fn.body[0].lineno} if fn is not None else src
                add(kind, note, anchor)
        if fn is not None and method != "ANY" and impl.get("method") == method:
            stub = _stub(fn, impl, method)
            if stub:
                add("implementation_gap", stub[1], {**src, "line_number": stub[0]})
            for kind, line, payload, detail in _inspect_function(fn, impl, method):
                add(kind, detail, {**src, "line_number": line}, **payload)
        for rule in impl.get("conditions") or []:
            if rule.get("kind") in ("state", "guard") and rule.get("line_number") and impl.get("method") == method:
                add("source_condition", "源码分支（未证明已执行）：" + describe(rule),
                    {**src, "line_number": rule["line_number"]})
    for cs in ep.get("call_sites") or []:
        if cs.get("file_path") and cs.get("method") in (None, method):
            add("call_site", "前端调用点（非运行记录）", _source_anchor(cs))
            for line, label, caller in reader.controls(cs):
                add("ui_event_binding", f"按钮「{label}」声明绑定 {caller}；其函数内有此调用",
                    {**_source_anchor(cs), "line_number": line}, label=label, caller=caller,
                    call_line=cs["line_number"])
    for k, kind, label in (("query_keys", "query_fields", "查询字段线索"),
                           ("body_keys", "body_fields", "请求体字段线索"),
                           ("rt_response_keys", "runtime_response_fields", "采集到的响应字段名")):
        keys = field_names(ep.get(k))
        if keys:
            add(kind, label + "：" + "、".join(keys), fields=keys)
    actions = list(dict.fromkeys(label for raw in ep.get("rt_actions") or [] if (label := _label(raw))))
    if actions:
        add("runtime_action_context", "采集时处于操作窗口：" + "、".join(actions) + "（时间相关，不证明由该操作触发）", actions=actions)
    codes = [c for c in ep.get("rt_statuses") or [] if type(c) is int and 100 <= c <= 599]
    if codes:
        add("runtime_status", "本次网络响应状态：" + "、".join(map(str, codes)) + "；不代表业务验收通过", statuses=codes)
    if not obs:
        add("operation", "对照清单只给出此路径或方法，没有具体行为说明")

    by = defaultdict(list)
    for o in obs:
        by[o["kind"]].append(o)
    doc = "；".join(dict.fromkeys(o["detail"] for o in by["handler_doc"]))
    context = next((o["detail"] for o in by["handler_context"]), "")
    ins = [*by["query_fields"], *by["body_fields"]]
    source_shapes = [*by["source_return_fields"], *by["source_return_argument"]]
    wire = [k for o in by["runtime_response_fields"] for k in o["fields"]]
    source_keys = list(dict.fromkeys(k for o in source_shapes for k in o["fields"]))
    assignments = list(dict.fromkeys(o["expression"] for o in by["source_assignment"]))
    pairs = list(dict.fromkeys((o["parameter"], o["field"]) for o in by["source_projection"]))
    controls = list(dict.fromkeys(o["label"] for o in by["ui_event_binding"]))
    # An observed name, schema, status, or co-occurrence alone is only a technical lead.
    is_behavior = (method != "ANY" and not by["implementation_gap"] and bool(doc or assignments or pairs or controls))
    if by["implementation_gap"]:
        label = "实现缺口：" + (doc or by["implementation_gap"][0]["detail"])
    elif doc:
        label = doc
    elif controls:
        label = "界面操作：" + "、".join(controls)
    elif assignments:
        label = "状态赋值：" + "、".join(assignments)
    elif pairs:
        label = "形参与返回字段：" + "、".join(f"{a} → {b}" for a, b in pairs)
    elif context:
        label = "处理器说明：" + context
    elif wire:
        label = "响应字段：" + "、".join(wire)
    elif source_keys:
        label = "返回表达式中的字段：" + "、".join(source_keys)
    elif ins:
        label = ins[0]["detail"]
    elif by["handler_symbol"]:
        label = by["handler_symbol"][0]["detail"]
    elif by["call_site"]:
        label = "前端调用，业务效果未明"
    elif codes:
        label = "已观察请求，业务效果未明"
    else:
        label = "仅有操作标识"
    kind = "behavior_candidate" if is_behavior else "technical_lead"
    title = ("" if is_behavior else "技术线索 · ") + label[:52] + " · " + ref
    story = (f"待验证的行为：{label}。" if is_behavior else f"「{ref}」目前只是一条技术线索，不计作已确认的业务行为。")
    flow = []
    for o in obs:
        loc = o.get("file_path", "")
        if loc and o.get("line_number"):
            loc += f":{o['line_number']}"
        lead = {"handler_doc": "此方法的源码说明（未验收）：", "handler_context": "处理器/文件说明（未绑定到此方法）：",
                "source_projection": "源码：", "source_assignment": "源码：",
                "source_return_argument": "源码：", "source_return_fields": "源码："}.get(o["kind"], "")
        flow.append(lead + o["detail"] + (f"〔{loc}〕" if loc else ""))
    questions = []
    checks = []
    if method == "ANY":
        questions.append(f"{path} 接受哪些方法，各自对应什么可观察的行为？")
    for control in controls:
        checks.append(f"在已授权的隔离页面定位「{control}」，先记录空闲网络，再单独操作该按钮，比较 {ref} 是否出现以及可见结果；若可能产生外部副作用则跳过执行并注明。")
    if by["implementation_gap"]:
        checks.append("定位占位或空返回的实现行，核查是否有其他实现承载该行为；没有独立证据时保留为缺口，不列为已实现。")
    if doc:
        checks.append(f"先请业务方独立给出「{doc}」的适用场景和可见结果，再用获准的隔离对象对照；不要把这条源码说明本身当作预期。")
    for group in ins:
        field_type = "查询" if group["kind"] == "query_fields" else "请求体"
        keys = "、".join(group["fields"])
        checks.append(f"在同一隔离条件下，每次仅改变一个{field_type}字段（{keys}），记录输出差异；不能据此宣称字段必填或推定取值范围。")
    if actions:
        checks.append("分别记录页面空闲时和「" + "」「".join(actions)
                      + f"」操作窗口中的 {ref} 及页面变化；两边都有的请求不能归因为点击。")
    if wire or source_keys:
        shape = "、".join(wire or source_keys)
        checks.append((f"用同一对象核对响应里的 {shape} 与可独立读取的结果；字段存在不等于值正确。"
                       if wire else f"检查实际响应中是否出现 {shape}，核对类型及值；源码中的字典不等于线上响应契约。"))
    for parameter, field in pairs:
        checks.append(f"确认形参 {parameter} 的真实输入来源后，使用两组可区分的值，检查实际响应字段 {field} 是否随之变化。")
    if assignments:
        checks.append("在获准的隔离对象上分别记录操作前、操作后及重新读取的状态，对照源码中的 "
                      + "、".join(assignments) + "；区分内存赋值与实际持久化。")
    if (not checks or method == "ANY"):
        anchors = [o for o in obs if o.get("file_path")]
        anchor = anchors[0] if anchors else {}
        loc = anchor.get("file_path", "") + (f":{anchor['line_number']}" if anchor.get("line_number") else "")
        checks.insert(0, f"先{'从 ' + loc + ' ' if loc else ''}定位 {ref} 的调用入口与方法，再确认可观察结果；在入口未明确前不回放请求。")
    if source_keys and not wire:
        questions.append("返回表达式中哪些字段实际到达调用方，哪些会被包装器转换或省略？")
    if not is_behavior:
        questions.append("这条线索属于用户功能、后台支撑还是未使用的代码？需要独立入口和预期才可转为业务需求。")
    else:
        questions.append("谁在什么前置条件下需要这一行为？由业务方或独立规格定义哪种结果算完成。")
    hints = []
    for flag, topic, question in (
        ("has_auth", "访问控制", "哪个角色需要这个操作？独立权限规格如何规定？"),
        ("has_validation", "输入校验", "业务允许哪些输入？区分实际实现与独立规定的边界。"),
        ("has_cache", "缓存", "调用方什么时候应看见数据更新？"),
        ("has_range", "范围处理", "哪些范围由业务约定，单位和边界如何定义？"),
        ("has_fallback", "异常处理", "预期的失败提示和恢复方式是什么？"),
    ):
        if ep.get(flag):
            hints.append(topic)
            questions.append(question)
    if ep.get("issues"):
        questions.extend(ep["issues"])
    return {"title": title, "summary": label[:160], "story": story, "flow": "\n".join(flow),
            "checks": checks, "questions": questions, "observations": obs, "semantic_kind": kind,
            "intent_status": "unconfirmed",
            "rules": ("扫描提示（非业务规则）：" + "、".join(hints) + "。" if hints else "")
                     + "源码说明、字段、赋值和 HTTP 回包反映实现或观测；业务意图与验收预期尚未独立确认。"}
