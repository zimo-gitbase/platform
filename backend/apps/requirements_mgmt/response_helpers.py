"""Proofs for simple, locally defined response wrappers. Never import inspected code."""
from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath


_CONSTRUCTORS = {
    "django.http.JsonResponse": "status", "django.http.response.JsonResponse": "status",
    "django.http.HttpResponse": "status", "django.http.response.HttpResponse": "status",
    "rest_framework.response.Response": "status", "starlette.responses.JSONResponse": "status_code",
    "fastapi.responses.JSONResponse": "status_code",
}
_PRIVATE = re.compile(r"passw|secret|token|credential|api_?key|cookie|authorization|private|https?://|[\w.%+-]+@[\w.-]+\.\w+|[a-zA-Z0-9_-]{36,}|\b\d{7,}\b", re.I)


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and (prefix := _name(node.value)):
        return prefix + "." + node.attr
    return ""


def _params(fn):
    return fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs


def _shadow(fn, name):
    # Treat any local rebinding as ambiguous, even inside unexecuted branches.
    if name in {a.arg for a in _params(fn)}:
        return True
    if any(a and a.arg == name for a in (fn.args.vararg, fn.args.kwarg)):
        return True
    for node in ast.walk(fn):
        if (isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del))
                and _name(node).split(".")[0] == name):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)) and node is not fn and node.name == name:
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name.split(".")[0]) == name or a.name == "*" for a in node.names):
            return True
    return False


class WrapperProofs:
    def __init__(self, load, resolve_module):
        self.load, self.resolve_module = load, resolve_module
        self.cache = {}
        self.targets = {}

    def _symbols(self, file):
        if file in self.cache:
            return self.cache[file]
        table = {}
        self.cache[file] = table
        loaded = self.load(file)
        if not loaded:
            return table

        def put(key, value):
            table[key] = value if key not in table else None
        for stmt in loaded[1].body:
            if isinstance(stmt, ast.ImportFrom):
                parent = list(PurePosixPath(file).parts[:-1])
                if stmt.level > len(parent):
                    continue
                base = ".".join(parent[:len(parent)-stmt.level+1] + (stmt.module or "").split(".")).strip(".") if stmt.level else (stmt.module or "")
                for alias in stmt.names:
                    if alias.name == "*":
                        table.clear()
                        return table
                    put(alias.asname or alias.name, ("import", ".".join(x for x in (base, alias.name) if x)))
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    name = alias.asname or alias.name.split(".")[0]
                    put(name, ("import",alias.name if alias.asname else name))
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                put(stmt.name, ("local",stmt))
            else:
                for node in ast.walk(stmt):
                    if isinstance(node, (ast.Name,ast.Attribute)) and isinstance(node.ctx, (ast.Store,ast.Del)):
                        put(_name(node).split(".")[0],None)
                    if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef,ast.ExceptHandler)):
                        put(node.name,None)
                    if isinstance(node,(ast.Import,ast.ImportFrom)):
                        for alias in node.names:
                            if alias.name == "*":
                                table.clear()
                                return table
                            put(alias.asname or alias.name.split(".")[0],None)
        return table

    def _target(self, file, fn, expr):
        name = _name(expr)
        key = (file,fn.lineno,name)
        if key in self.targets:
            return self.targets[key]
        self.targets[key] = result = self._resolve(file,fn,name)
        return result

    def _resolve(self,file,fn,name):
        head, _, remainder = name.partition(".")
        if not head or _shadow(fn, head):
            return None
        binding = self._symbols(file).get(head)
        if not binding:
            return None
        kind,value = binding
        if kind == "local":
            return ("local",file,value) if not remainder else None
        path = value + ("." + remainder if remainder else "")
        module, _, symbol = path.rpartition(".")
        target = self.resolve_module(module)
        if target:
            hit = self._symbols(target).get(symbol)
            return ("local",target,hit[1]) if hit and hit[0] == "local" else None
        return ("constructor",file,path) if path in _CONSTRUCTORS else None

    def _bind(self, file, helper_file, helper, call):
        args = helper.args
        positional = args.posonlyargs + args.args
        if args.vararg or args.kwarg or len(call.args) > len(positional) or any(isinstance(x,ast.Starred) for x in call.args):
            return None
        supplied = {p.arg:(a,file,"literal") for p,a in zip(positional,call.args)}
        known = {a.arg for a in _params(helper)}
        for kw in call.keywords:
            if (kw.arg not in known or kw.arg in supplied
                    or kw.arg in {x.arg for x in args.posonlyargs}):
                return None
            supplied[kw.arg] = (kw.value,file,"literal")
        defaults = {p.arg:d for p,d in zip(positional[len(positional)-len(args.defaults):],args.defaults)}
        defaults.update({p.arg:d for p,d in zip(args.kwonlyargs,args.kw_defaults) if d is not None})
        for param in known - supplied.keys():
            if param not in defaults:
                return None
            supplied[param] = (defaults[param],helper_file,"helper_default")
        return supplied

    def _proof(self, file, fn, stmt):
        if not isinstance(stmt,ast.Return) or not isinstance(stmt.value,ast.Call):
            return None
        call = stmt.value
        target = self._target(file,fn,call.func)
        if not target:
            return None
        kind, wrapper_file, helper = target
        bound, anchors = {}, []
        if kind == "local":
            # A decorated, dynamic, multi-return or nested wrapper cannot be
            # evaluated safely. Leave it unresolved rather than guess a status.
            if helper.decorator_list or isinstance(helper,ast.AsyncFunctionDef):
                return None
            body = helper.body[1:] if ast.get_docstring(helper) is not None else helper.body
            if len(body) != 1 or not isinstance(body[0],ast.Return) or not isinstance(body[0].value,ast.Call):
                return None
            bound = self._bind(file,wrapper_file,helper,call)
            if bound is None:
                return None
            call = body[0].value
            target = self._target(wrapper_file,helper,call.func)
            if not target or target[0] != "constructor":
                return None
            anchors = [{"file_path":wrapper_file,"line_number":helper.lineno,"kind":"helper_definition"},
                       {"file_path":wrapper_file,"line_number":body[0].lineno,"kind":"helper_return"}]
        if any(kw.arg is None for kw in call.keywords):
            return None
        _, _, ctor = target
        kwargs = [kw.value for kw in call.keywords if kw.arg == _CONSTRUCTORS[ctor]]
        if len(kwargs)!=1:
            return None

        def literal(expr):
            location, reason = wrapper_file, "literal"
            if isinstance(expr,ast.Name) and expr.id in bound:
                expr,location,reason = bound[expr.id]
            if isinstance(expr,ast.Constant):
                return expr.value, {"file_path":location,"line_number":expr.lineno,"kind":reason}
            return None,None

        status, anchor = literal(kwargs[0])
        if type(status) is not int or not 100 <= status <= 599:
            return None
        result = {"http_status":status,"status_evidence":[*anchors,anchor,{"file_path":wrapper_file,"line_number":call.lineno,"kind":"http_response"}]}
        data = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg in ("data","content")),None)
        if isinstance(data,ast.Dict):
            for key,value in zip(data.keys,data.values):
                if isinstance(key,ast.Constant) and key.value in ("error","message","detail","reason"):
                    msg,_ = literal(value)
                    if (isinstance(msg,str) and 0 < len(msg)<=160 and not _PRIVATE.search(msg)
                            and not re.search(r"[<>\n\r\t|{}]|\x00",msg)):
                        result["message_field"],result["message"] = key.value,msg
                        break
        return result

    def resolver(self,file,fn):
        cache = {}
        def resolve(stmt):
            if id(stmt) not in cache:
                cache[id(stmt)] = self._proof(file,fn,stmt)
            return cache[id(stmt)]
        return resolve
