"""Test an explicitly stated equality against witnessed traces without inferring an oracle."""
from ..exploration.graph import canonical
from ..crossmodule import evidence

LABELS = {"inputs":"输入", "before":"初始数据", "first_ui":"首步页面", "first_api":"首步响应",
          "api":"末步响应","db":"末步数据","ui":"末步页面","reload":"刷新后"}


def values(trace):
    first, last = trace["steps"][0], trace["steps"][-1]
    sources = {"inputs":first.get("inputs",{}), "before":first.get("before",{}),
               "first_ui":first["ui"], "first_api":first["api"],
               **{k:last.get(k,{}) for k in ("api","ui","db","reload")}}
    return {f"{group}.{key}":v for group,fields in sources.items() for key,v in fields.items()
            if type(v) in (int,str,bool) and key and "." not in key}


def catalog(traces):
    observed = {key for t in traces for key in values(t)}
    # Named evidence channels are available as *questions* even in a redacted export.
    # Never manufacture a scalar reading to offer the question.
    known = ({"db.refund_cents", "ui.receipt_cents", "reload.receipt_cents"}
             if any("checkpoint" in s for t in traces for s in t["steps"]) else set())
    options = sorted(observed | known)
    return {"fields":[{"key":key,"label":LABELS[key.split(".")[0]]+" · "+key.split(".")[1]+("（未观测）" if key not in observed else "")} for key in options],
            "actions":list(dict.fromkeys(t["steps"][-1]["action"] for t in traces)),
            "roles":list(dict.fromkeys(t["steps"][-1]["role"] for t in traces))}


def suggestions(traces):
    """Surface disagreements between same-named fields. Never copy them to a review."""
    candidates = {}
    for trace in traces:
        last = trace["steps"][-1]
        http = last["api"].get("http")
        if type(http) is not int or not (200<=http<300 or http>=400):
            continue
        readings = values(trace)
        if "checkpoint" in last:
            summary = evidence.summarize(last)
            # Only contemporaneous, settled observations; comparing the initial page
            # to the final ledger would merely rediscover a normal state transition.
            if (summary["phase"] == "settled" and summary["status"] != "insufficient"
                    and readings.get("ui.receipt_cents") != readings.get("db.refund_cents")):
                definition = (last["role"], last["action"], "success" if http<300 else "rejected",
                              "ui.receipt_cents", "db.refund_cents")
                candidates[definition] = candidates.get(definition, 0) + 1
            continue
        groups = [("first_ui","db"), ("inputs","db"), ("api","ui"), ("api","db"), ("ui","reload")]
        if http>=400:
            groups.insert(0,("before","db"))
        for a,b in groups:
            for left,value in readings.items():
                layer,name = left.split(".")
                right = b+"."+name
                if (layer!=a or name in ("http","view","text","message") or right not in readings
                        or type(readings[right]) is not type(value) or value==readings[right]):
                    continue
                definition = (last["role"],last["action"],"success" if http<300 else "rejected",left,right)
                candidates[definition] = candidates.get(definition,0)+1
    ranked = sorted(candidates,key=candidates.get,reverse=True)
    return [{"spec":dict(zip(("role","action","outcome","left","right"),key)),
             "count":candidates[key]} for key in ranked[:6]]


def context(trace):
    steps = trace["steps"]
    return canonical([steps[0].get("before"), steps[0].get("before_ui", {}),
                      [(s["role"],s["action"],s.get("outage",False)) for s in steps]])


def match_control(failed, passed):
    if not failed["steps"][0].get("before"):
        return None
    left = failed["steps"][0].get("inputs",{})
    eligible = []
    for other in passed:
        right = other["steps"][0].get("inputs",{})
        if left.keys()!=right.keys() or context(failed)!=context(other):
            continue
        changed = [k for k in left if canonical(left[k])!=canonical(right[k])]
        if len(changed)!=1:
            continue
        key, = changed
        a,b = left[key], right[key]
        numeric = type(a) is type(b) is int
        distance = abs(a-b) if numeric else float("inf")
        eligible.append((distance,other["key"],{"key":other["key"],"field":key,
                                              "control":b,"counter":a}))
    return min(eligible)[2] if eligible else None


def compare(traces, spec):
    options = catalog(traces)
    keys = {f["key"] for f in options["fields"]}
    if (not isinstance(spec,dict) or set(spec)!={"left","right","action","role","outcome"}
            or not all(isinstance(v,str) for v in spec.values())
            or spec["left"]==spec["right"] or not {spec["left"],spec["right"]} <= keys
            or spec["action"] not in options["actions"] or spec["role"] not in options["roles"]
            or spec["outcome"] not in ("success","rejected")):
        raise ValueError("请选择已采集的两个不同字段、角色、操作和响应范围")
    support, violations, unknown = [], [], []
    for trace in traces:
        last = trace["steps"][-1]
        code = last["api"].get("http")
        if last["action"]!=spec["action"] or last["role"]!=spec["role"]:
            continue
        if type(code) is not int:
            unknown.append({"key":trace["key"],"reason":"缺少响应码"})
            continue
        if not (200<=code<300 if spec["outcome"]=="success" else 400<=code<=599):
            continue
        if "checkpoint" in last:
            summary = evidence.summarize(last)
            relation = {spec["left"].split(".")[1], spec["right"].split(".")[1]}
            if (summary["status"] == "insufficient"
                    or (relation == {"refund_cents","receipt_cents"} and summary["phase"] != "settled")):
                reason = " ".join(summary["reasons"]) or "尚未到最终确认检查点，不能核对最终回执"
                unknown.append({"key":trace["key"], "reason":reason})
                continue
        data = values(trace)
        left,right = data.get(spec["left"]), data.get(spec["right"])
        if left is None or right is None or type(left) is not type(right):
            unknown.append({"key":trace["key"],"reason":"缺少字段或类型不同"})
        elif left==right:
            support.append(trace)
        else:
            violations.append((trace,left,right))
    counters = [{"key":t["key"],"inputs":t["steps"][0].get("inputs",{}),
                 "left":a,"right":b,"control":match_control(t,support)} for t,a,b in violations]
    counters.sort(key=lambda c: (not c["control"],
        abs(c["control"]["counter"]-c["control"]["control"])
        if c["control"] and type(c["control"]["counter"]) is type(c["control"]["control"]) is int
        else float("inf")))
    return {"spec":spec, "support":[t["key"] for t in support], "unknown":unknown,
            "counterexamples":counters,"excluded":len(traces)-len(unknown)-len(counters)-len(support)}
