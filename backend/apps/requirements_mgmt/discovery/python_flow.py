"""Bounded, non-executing backend data-flow evidence for registered Python endpoints.

A route match is a source candidate, not a deployed server fingerprint. Model
declarations and ORM calls are static facts; never claim a database was queried.
"""
from __future__ import annotations
import ast
import re
from collections import deque

from .python_routes import FUNCTIONS, class_value, dotted, find, literal, kw
from .contracts import SENSITIVE

READ = {"all", "filter", "exclude", "get", "first", "last", "exists", "count", "aggregate",
        "values", "values_list", "order_by", "distinct", "select_related", "prefetch_related"}
WRITE = {"create", "update", "delete", "bulk_create", "bulk_update", "get_or_create", "update_or_create"}
CHAIN = READ | WRITE
LIMITS = {"max_length", "max_digits", "decimal_places", "unique", "null", "blank",
          "primary_key", "db_index"}
IDENT = re.compile(r"^[A-Za-z_]\w{0,79}$")


def safe_name(value):
    return isinstance(value, str) and bool(IDENT.fullmatch(value)) and not SENSITIVE.search(value)


def safe_expr(node):
    if node is None:
        return ""
    allowed = (ast.Name, ast.Attribute, ast.Subscript, ast.Constant, ast.Load, ast.Compare,
               ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.List, ast.Tuple, ast.Call, ast.keyword,
               ast.cmpop, ast.boolop, ast.unaryop, ast.operator, ast.Slice)
    nodes = list(ast.walk(node))
    if len(nodes) > 70 or any(not isinstance(n, allowed) for n in nodes):
        return ""
    # Only short, ordinary literals when not in sensitive conditions. Never send
    # arbitrary strings, free text, credentials, connection strings or payloads.
    for n in nodes:
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            if not re.fullmatch(r"[A-Za-z0-9_. -]{0,24}", n.value) or SENSITIVE.search(n.value):
                return ""
        if isinstance(n, (ast.Name, ast.Attribute)) and SENSITIVE.search(dotted(n)):
            return ""
    text = ast.unparse(node)
    return text if len(text) <= 210 and not SENSITIVE.search(text) else ""


def walk(node):
    """Walk a function body but not nested functions/classes."""
    if not node:
        return
    pending = [node]
    while pending:
        n = pending.pop()
        yield n
        pending.extend(reversed([c for c in ast.iter_child_nodes(n)
                                 if not isinstance(c, (*FUNCTIONS, ast.ClassDef, ast.Lambda))]))


def condition_effect(stmt, unit):
    if isinstance(stmt, ast.Return):
        v = stmt.value
        if isinstance(v, ast.Call):
            call = unit.canonical(v.func)
            if call in ("django.http.JsonResponse", "django.http.response.JsonResponse",
                        "rest_framework.response.Response", "starlette.responses.JSONResponse",
                        "fastapi.responses.JSONResponse"):
                status_arg = kw(v, "status") or kw(v, "status_code")
                status = literal(status_arg) if status_arg is not None else 200
                if isinstance(status, int) and 100 <= status <= 599:
                    return {"kind": "http_response", "status": status, "effect": f"返回 HTTP {status}"}
        value = safe_expr(v)
        return {"kind": "return", "effect": "返回 " + value if value else "提前返回（返回内容未解析）"}
    if isinstance(stmt, ast.Raise):
        if isinstance(stmt.exc, ast.Call):
            exc = dotted(stmt.exc.func).rsplit(".", 1)[-1]
            if safe_name(exc):
                status = literal(kw(stmt.exc, "status_code"))
                return {"kind": "exception", "effect": "抛出 " + exc,
                        **({"status": status} if type(status) is int and 100 <= status <= 599 else {})}
        return {"kind": "exception", "effect": "抛出异常（类型待确认）"}
    return None


class BackendFlow:
    def __init__(self, routes):
        self.routes = routes
        self.models = {}
        self._cache = {}

    def _model(self, unit, cls, seen=None):
        if not isinstance(cls, ast.ClassDef):
            return False
        key = unit.doc.source_id, unit.module, cls.name
        if key in self.models:
            return self.models[key]
        seen = set(seen or ())
        if key in seen or len(seen) >= 6:
            return False
        seen.add(key)
        result = False
        for base in cls.bases:
            if unit.canonical(base) in ("django.db.models.Model", "django.db.models.base.Model"):
                result = True
                break
            target, definition = self.routes.definition(unit, base)
            if target and definition and self._model(target, definition, seen):
                result = True
                break
        self.models[key] = result
        return result

    def _definition(self, unit, expr):
        try:
            return self.routes.definition(unit, expr)
        except (AttributeError, ValueError):
            return None, None

    def _model_schema(self, unit, cls):
        fields, constraints = [], []
        for stmt in cls.body:
            if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                continue
            name = stmt.targets[0] if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else getattr(stmt, "target", None)
            val = stmt.value
            if not isinstance(name, ast.Name) or not safe_name(name.id) or not isinstance(val, ast.Call):
                continue
            fn = unit.canonical(val.func)
            if not fn.startswith("django.db.models.") or not fn.rsplit(".", 1)[-1].endswith(("Field", "ForeignKey", "OneToOneField")):
                continue
            limits = {}
            for arg in val.keywords:
                a = literal(arg.value)
                if arg.arg in LIMITS and type(a) in (bool, int, float):
                    limits[arg.arg] = a
            for v in (kw(val, "validators").elts if isinstance(kw(val, "validators"), (ast.List, ast.Tuple)) else []):
                if isinstance(v, ast.Call) and unit.canonical(v.func) in ("django.core.validators.MinValueValidator","django.core.validators.MaxValueValidator") and v.args:
                    number=literal(v.args[0])
                    if type(number) in (int,float):
                        limits[unit.canonical(v.func).rsplit(".",1)[-1]]=number
            row={"field":name.id,"type":fn.rsplit(".",1)[-1],"constraints":limits,
                 "source":unit.ref(stmt,cls.name+"."+name.id)}
            if row["type"] in ("ForeignKey","OneToOneField"):
                on_delete=kw(val,"on_delete")
                if on_delete is not None:
                    policy=unit.canonical(on_delete).rsplit(".",1)[-1]
                    if safe_name(policy):row["on_delete"]=policy
            fields.append(row)
        meta=find(cls.body,"Meta")
        table=literal(class_value(meta,"db_table")) if isinstance(meta,ast.ClassDef) else None
        if not safe_name(table):table=None
        if isinstance(meta,ast.ClassDef):
            raw=class_value(meta,"constraints")
            if isinstance(raw,(ast.List,ast.Tuple)):
                for c in raw.elts:
                    if not isinstance(c,ast.Call):continue
                    typ=unit.canonical(c.func)
                    if typ=="django.db.models.UniqueConstraint":
                        seq=kw(c,"fields")
                        values=[literal(x) for x in seq.elts] if isinstance(seq,(ast.List,ast.Tuple)) else []
                        if values and all(safe_name(x) for x in values):
                            constraints.append({"kind":"unique_together","fields":values,
                                "conditional":kw(c,"condition") is not None,"source":unit.ref(c,cls.name+".Meta")})
                    elif typ=="django.db.models.CheckConstraint":
                        test=safe_expr(kw(c,"check") or kw(c,"condition"))
                        if test:constraints.append({"kind":"check","condition":test,"source":unit.ref(c,cls.name+".Meta")})
            raw=class_value(meta,"unique_together")
            if isinstance(raw,(ast.List,ast.Tuple)):
                groups=raw.elts
                if groups and all(isinstance(x,ast.Constant) for x in groups):groups=[raw]
                for group in groups:
                    values=[literal(x) for x in group.elts] if isinstance(group,(ast.List,ast.Tuple)) else []
                    if values and all(safe_name(x) for x in values):
                        constraints.append({"kind":"unique_together","fields":values,"conditional":False,
                                            "source":unit.ref(group,cls.name+".Meta")})
        return {"model":cls.name,"table":table,"source":unit.ref(cls,cls.name),
                "fields":fields,"constraints":constraints,"schema_basis":"declared_model","deployed_schema":"unknown"}

    def _orm(self, unit, node, shadowed):
        if not isinstance(node.func, ast.Attribute) or node.func.attr not in CHAIN:
            return None
        chain=[];current=node
        while isinstance(current,ast.Call) and isinstance(current.func,ast.Attribute) and current.func.attr in CHAIN:
            chain.append(current)
            current=current.func.value
        if not isinstance(current,ast.Attribute) or current.attr!="objects":
            return None
        expr=current.value
        root=dotted(expr).split(".")[0]
        if not root or root in shadowed or SENSITIVE.search(root):
            return None
        target,cls=self._definition(unit,expr)
        if not target or not self._model(target,cls):
            return None
        ops=[];fields=set()
        for call in reversed(chain):
            name=call.func.attr
            keys=[]
            for k in call.keywords:
                if safe_name(k.arg):
                    keys.append(k.arg)
                    fields.add(k.arg.split("__",1)[0])
            ops.append({"operation":name,"field_keys":keys,
                        "source":unit.ref(call,cls.name+".objects."+name)})
        model=self._model_schema(target,cls)
        return {"operation":node.func.attr,"access":"write_candidate" if node.func.attr in WRITE else "read_candidate",
                "chain":ops,"model":model["model"],"model_source":model["source"],"table":model["table"],
                "fields":[f for f in model["fields"] if f["field"] in fields],
                "constraints":[c for c in model["constraints"] if not c.get("fields") or set(c["fields"]) & fields],
                "basis":"bound_orm_model","execution":"unknown","deployed_schema":"unknown"}

    def describe(self, endpoint):
        key=endpoint.identity["route_id"]
        if key in self._cache:return self._cache[key]
        unit, cls = endpoint.unit, endpoint.node if isinstance(endpoint.node,ast.ClassDef) else None
        entry=find(cls.body,endpoint.action) if cls else endpoint.node
        out={"basis":"registered_route_static","execution":"unknown","functions":[],"calls":[],"rules":[],"database":[],"gaps":[]}
        if not isinstance(entry,FUNCTIONS):
            out["gaps"].append("inherited_handler_unresolved")
            self._cache[key]=out;return out
        queue=deque([(unit,entry,cls,0)])
        seen=set()
        while queue:
            u,fn,owner,depth=queue.popleft()
            token=(u.doc.source_id,u.module,fn.lineno)
            if token in seen:continue
            if len(seen)>=48:
                out["gaps"].append("backend_flow_budget");break
            seen.add(token)
            symbol=(owner.name+"." if owner else "")+fn.name
            out["functions"].append({"source":u.ref(fn,symbol),"basis":"registered_entry" if depth==0 else "bound_static_call"})
            nodes=[n for stmt in fn.body for n in walk(stmt)]
            parents={id(c):n for n in nodes for c in ast.iter_child_nodes(n)}
            local={n.id for n in nodes if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
            local.update(a.arg for a in ast.walk(fn.args) if isinstance(a,ast.arg))
            for n in nodes:
                if len(out["database"])+len(out["rules"])+len(out["calls"])>=400:
                    out["gaps"].append("backend_flow_budget");break
                if isinstance(n,ast.If):
                    cond=safe_expr(n.test)
                    if not cond:
                        out["gaps"].append("condition_not_resolved");continue
                    for positive,body in ((True,n.body),(False,n.orelse)):
                        for stmt in body:
                            effect=condition_effect(stmt,u)
                            if effect:
                                out["rules"].append({"condition":cond,"branch":positive,**effect,
                                    "source":u.ref(stmt,symbol),"basis":"static_branch","execution":"unknown"})
                                break
                            # Do not flatten a nested condition or loop into this condition.
                            if isinstance(stmt,(ast.If,ast.For,ast.While,ast.Try,ast.With)):break
                if not isinstance(n,ast.Call):continue
                parent=parents.get(id(n))
                # Keep the terminal call of a chained queryset, not duplicate inner calls.
                chained=isinstance(parent,ast.Attribute) and isinstance(parents.get(id(parent)),ast.Call) and parent.attr in CHAIN
                db=None if chained else self._orm(u,n,local)
                if db:
                    db["source"]=u.ref(n,symbol)
                    # Record the syntactically enclosing conditions, not executed predicates.
                    conds=[];cur=n
                    while id(cur) in parents:
                        p=parents[id(cur)]
                        if isinstance(p,ast.If) and (cur in p.body or cur in p.orelse):
                            cond=safe_expr(p.test)
                            conds.append({"condition":cond or "条件待解析","branch":cur in p.body})
                        cur=p
                    db["conditions"]=list(reversed(conds))
                    out["database"].append(db)
                    continue
                name=dotted(n.func)
                if not name:continue
                if name.startswith("self.") and name.count(".")==1 and owner:
                    dest=find(owner.body,name.split(".")[1]);target=u;target_cls=owner
                elif name.split(".")[0] not in local:
                    target,dest=self._definition(u,n.func);target_cls=None
                else:continue
                if not target or not isinstance(dest,FUNCTIONS):continue
                out["calls"].append({"caller":u.ref(n,symbol),"callee":target.ref(dest,dest.name),"basis":"bound_static_call","execution":"unknown"})
                if depth<3:queue.append((target,dest,target_cls,depth+1))
                else:out["gaps"].append("backend_call_depth")
        if not out["database"]:out["gaps"].append("database_access_not_resolved")
        out["gaps"]=sorted(set(out["gaps"]))
        self._cache[key]=out
        return out
