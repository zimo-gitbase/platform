"""Infer state edges and candidate counterexamples from observations, never expected values."""
from collections import defaultdict
import json

from .probe import LABEL, ROLES

NAMES = {"state":"状态", "stock":"库存", "orders":"订单数", "paid":"实付分", "refunds":"退款笔数",
         "refunded":"退款分", "net":"净收分", "http":"HTTP", "statuses":"响应码组合", "successes":"成功数", "text":"可见文本"}
LAYERS = {"api":"接口", "ui":"页面", "db":"数据库"}
FIELD_TYPES = {"api.http":int, "api.statuses":str, "api.state":str, "api.successes":int,
               "ui.state":str, "ui.text":str, "db.state":str,
               **{"db."+k:int for k in ("stock", "orders", "paid", "refunds", "refunded", "net")}}


def title(step):
    action = LABEL.get(step["action"], step["action"])
    role = ROLES.get(step["role"], step["role"])
    return f"{role} · {action}" + ("（退款服务不可用）" if step.get("outage") else "")


def fields(step):
    return [key for key in FIELD_TYPES if key.split(".")[1] in step.get(key.split(".")[0],{})]


def diff(step):
    return [k for k,v in step.get("db",{}).items() if k in step["before"] and step["before"][k] != v]


def propose(trace):
    steps = trace["steps"]
    verbs = [s["action"] for s in steps]
    trigger = title(steps[-1])
    changed = sorted({NAMES.get(x, x) for s in steps for x in diff(s) if x != "state"})
    impact = "、".join(changed) or "关联数据"
    last = steps[-1]
    if last.get("storage")=="unobserved":
        question = f"{trigger} 后页面和接口是否表达同一结果？持久化状态仍需独立核查。"
        counter = "接口与页面的提示相同，但后续读取不能复现该状态。"
    elif ("choice" in trace and last["api"].get("http")==201
          and steps[0]["ui"].get("人数")!=last["db"].get("人数")):
        question = "核对弹窗中的参观人数是否必须全部登记？领队也占用名额吗？"
        counter = f"核对时 {steps[0]['ui']['人数']} 人，读回预约表为 {last['db']['人数']} 人，需核对名额与凭证。"
    elif last.get("reload") and "state" in last["ui"] and last["ui"]["state"] != last["reload"]["state"]:
        question = f"{trigger} 后刷新，哪个业务状态应被保留？哪些关联写入需要同时生效？"
        counter = f"即时显示{last['ui']['state']}，刷新显示{last['reload']['state']}，两次读取结果不同。"
    elif last["api"].get("http") in (401,403):
        question = f"{trigger} 需要什么权限？拒绝后哪些数据必须保持原样？"
        counter = "页面报告无权操作，关联记录仍发生变更。"
    elif any(s.get("outage") for s in steps):
        question = "依赖失败时哪些写入必须回滚？恢复后允许重试几次？"
        counter = "首次失败已释放库存，重试又释放一次或重复退款。"
    elif "guest" in {s["role"] for s in steps}:
        question = "只读角色尝试相同操作时，哪些数据必须保持原样？"
        counter = "接口提示拒绝，后台仍发生写入。"
    elif "successes" in last["api"]:
        question = "同时提交时允许哪些终态？库存下限、成功笔数和资金净额分别如何约束？"
        counter = "两个请求都成功却只占用了一个资源，或已取消订单仍有净扣款。"
    elif len(set(verbs)) < len(verbs):
        question = "同一动作重复提交后，哪几项业务副作用只能发生一次？"
        counter = "页面两次显示成功，关联记录或金额多变动一次。"
    elif last["api"].get("http", 0) >= 400:
        question = f"在 {last['before']['state']} 下应拒绝该操作吗？失败后有哪些副作用？"
        counter = "返回错误码，但关联记录实际已经改变。"
    else:
        question = f"{trigger} 后，{impact}应如何变化？页面、响应与持久化结果需要何时一致？"
        counter = f"界面显示完成，但{impact}仍处于操作前的值。"
    return {"question":question, "risk":f"{trigger} 涉及{impact}，可能发生跨模块状态不一致。",
            "counterexample":counter, "verification":" → ".join(title(s) for s in steps) + "，逐步核对接口、可见状态与读库结果。"}


def model(traces):
    edges, groups = [], defaultdict(list)
    repeated = set()
    for trace in traces:
        seen = set()
        for i, step in enumerate(trace["steps"], 1):
            pair = (step["action"], step["role"])
            if pair in seen:
                repeated.add(step["action"])
            seen.add(pair)
            ref = f"{trace['key']}/{i}"
            edge = {"ref":ref, "from":step.get("before",{}).get("state"), "action":step["action"],
                    "role":step["role"], "to":step.get("db",{}).get("state"), "outage":step.get("outage", False),
                    "changed":diff(step), "status":step["api"].get("http", step["api"].get("statuses"))}
            edges.append(edge)
            groups[edge["action"]].append(edge)
    questions = []
    for action, rows in groups.items():
        roles = defaultdict(set)
        for r in rows:
            if r["from"] is not None:
                roles[(r["from"], r["outage"])].add(r["role"])
        sources = {r["from"] for r in rows if r["from"] is not None}
        label = LABEL.get(action, action)
        gaps = []
        if not any(len(value) > 1 for value in roles.values()):
            gaps.append("未对照其他角色")
        if not sources:
            gaps.append("未采集操作前后的持久化状态")
        elif len(sources) == 1:
            gaps.append("未覆盖其他前置状态")
        if not any(r["outage"] for r in rows):
            gaps.append("依赖不可用时的恢复方式待确认")
        if action not in repeated:
            gaps.append("重复操作及幂等性待验证")
        if gaps:
            questions.append({"action":label, "refs":[r["ref"] for r in rows], "gaps":gaps})
    return {"edges":edges, "questions":questions}


def observations(trace, prefix, sources=()):
    rows = []
    for i, step in enumerate(trace["steps"], 1):
        if step.get("inputs"):
            rows.append({"kind":"ui","facet":"boundary","ref":f"{prefix}/{i}/inputs",
                         "note":"实际输入 " + json.dumps(step["inputs"],ensure_ascii=False)[:950]})
        facet = ("concurrency" if "successes" in step["api"] else "permission" if step["role"] == "guest"
                 else "error" if step.get("outage") or step["api"].get("http", 0) >= 400 else "flow")
        for group, kind in (("api","api"),("ui","ui"),("db","data"),("log","log"),("reload","ui")):
            if group not in step:
                continue
            payload = step[group]
            label = {"reload":"刷新后", "log":"事件记录"}.get(group,"")
            row = {"ref":f"{prefix}/{i}/{group}", "kind":kind, "facet":"data" if group == "db" else facet,
                   "note":f"第 {i} 步 {title(step)} · {label}" + json.dumps(payload, ensure_ascii=False)[:950]}
            if "state" in payload:
                row.update(signal=f"step{i}.state", value=payload["state"])
            rows.append(row)
    changed = {k for step in trace["steps"] for k in diff(step)}
    for source in sources:
        tables = {"inventory":"stock", "orders":"state", "payments":"paid", "refunds":"refunds"}
        if (any(t in source["note"] and field in changed for t,field in tables.items())
                or "UPDATE device" in source["note"] and {"available","returns"} & changed
                or "INSERT INTO audit" in source["note"] and any("log" in s for s in trace["steps"])):
            rows.append({**source, "kind":"code", "facet":"dependency"})
    return rows


def import_traces(raw):
    """Strict data-only input for other applications. No URLs, code, SQL or replay directives."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
        raise ValueError("需要 1 至 20 条脱敏轨迹")
    import re
    seen = set()
    for trace in raw:
        if not isinstance(trace, dict) or set(trace) != {"key", "title", "steps"}:
            raise ValueError("轨迹应包含 key、title 和 steps")
        key = trace["key"]
        if not isinstance(key,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}",key) or key in seen:
            raise ValueError("轨迹标识不合法或重复")
        seen.add(key)
        if not isinstance(trace["title"],str) or not 1 <= len(trace["title"].strip()) <= 150:
            raise ValueError("请填写轨迹标题")
        if not isinstance(trace["steps"],list) or not 1 <= len(trace["steps"]) <= 20:
            raise ValueError("每条轨迹需要 1 至 20 步")
        for step in trace["steps"]:
            required = {"before","action","role","api","ui","db"}
            if isinstance(step,dict) and step.get("storage")=="unobserved":
                required = {"action","role","api","ui","storage"}
            inventories = {"controls","disabled","next_controls","next_disabled"}
            optional = {"outage","before_ui","log","reload","inputs"} | inventories
            if not isinstance(step,dict) or not required <= set(step) <= required | optional:
                raise ValueError("每步需要 action、role、api、ui，并提供 before 和 db 或标记 storage 为 unobserved")
            for key in inventories.intersection(step):
                names = step[key]
                if (not isinstance(names,list) or len(names)>30 or
                        any(not isinstance(n,str) or not 1<=len(n.strip())<=60 for n in names)):
                    raise ValueError("控件列表应包含最多 30 个简短名称")
            if type(step.get("outage",False)) is not bool:
                raise ValueError("outage 需要布尔值")
            for name in ("role","action"):
                if not isinstance(step[name],str) or not 1 <= len(step[name].strip()) <= 60:
                    raise ValueError("请提供动作和角色")
            if "inputs" in step and step is not trace["steps"][0]:
                raise ValueError("请把可比较的输入放在每条轨迹的首步")
            for group in ("before","api","ui","db","before_ui","log","reload","inputs"):
                if group not in step:
                    continue
                payload = step[group]
                if not isinstance(payload,dict) or not 1 <= len(payload) <= 20:
                    raise ValueError("每层应包含 1 至 20 个字段")
                for k, v in payload.items():
                    if not isinstance(k,str) or len(k)>60 or type(v) not in (int,bool,str) or len(str(v))>120:
                        raise ValueError("请提供有界的标量值")
                    if type(v) is int and abs(v)>9007199254740991:
                        raise ValueError("数字超出浏览器安全整数范围，请转换为字符串")
                    if group=="inputs" and (not k.strip() or "." in k):
                        raise ValueError("输入名称不能为空或含点号")
                if group in ("before","db","reload") and not isinstance(payload.get("state"),str):
                    raise ValueError("缺少前后状态")
                if "view" in payload and not isinstance(payload["view"],str):
                    raise ValueError("页面名需要文本")
            if type(step["api"].get("http")) is not int or not 100 <= step["api"]["http"] <= 599:
                raise ValueError("缺少实际 HTTP 状态")
    return raw
