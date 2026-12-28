"""Infer state edges and candidate counterexamples from observations, never expected values."""
from collections import defaultdict
import json

from .probe import LABEL, ROLES
from .crossmodule import evidence

NAMES = {"state":"状态", "stock":"库存", "orders":"订单数", "paid":"实付分", "refunds":"退款笔数",
         "refunded":"退款分", "net":"净收分", "http":"HTTP", "statuses":"响应码组合", "successes":"成功数", "text":"可见文本",
         "remaining":"余票", "tickets":"票数", "paid_cents":"支付金额（分）", "refund_count":"退款流水笔数",
         "refund_cents":"实际退款合计（分）", "receipt_cents":"回执金额（分）", "deliveries":"投递次数",
         "event_id":"事件标识", "checkpoint":"检查点", "overlap_us":"服务端处理重叠（微秒）",
         "result":"响应结果", "ticket_id":"票号", "amount_cents":"派发金额（分）"}
LAYERS = {"api":"接口", "ui":"页面", "db":"数据库", "reload":"刷新后"}
FIELD_TYPES = {"api.http":int, "api.statuses":str, "api.state":str, "api.successes":int,
               "ui.state":str, "ui.text":str, "db.state":str,
               **{"db."+k:int for k in ("stock", "orders", "paid", "refunds", "refunded", "net")},
               **{"db."+k:int for k in evidence.DB_COUNTS}, "db.event_id":str, "db.checkpoint":str,
               **{layer+"."+k:int for layer in ("ui","reload") for k in ("paid_cents","receipt_cents")},
               "api.overlap_us":int, "api.result":str, "api.ticket_id":str, "api.event_id":str,
               "api.paid_cents":int, "api.amount_cents":int}


def title(step):
    action = LABEL.get(step["action"], step["action"])
    role = ROLES.get(step["role"], step["role"])
    return f"{role} · {action}" + ("（退款服务不可用）" if step.get("outage") and "checkpoint" not in step and "at_us" not in step else "")


def fields(step):
    return [key for key,typ in FIELD_TYPES.items() if type(step.get(key.split(".")[0],{}).get(key.split(".")[1])) is typ]


def diff(step):
    return [k for k,v in step.get("db",{}).items() if k in step.get("before",{}) and step["before"][k] != v]


def propose(trace):
    steps = trace["steps"]
    verbs = [s["action"] for s in steps]
    trigger = title(steps[-1])
    changed = sorted({NAMES.get(x, x) for s in steps for x in diff(s) if x != "state"})
    impact = "、".join(changed) or "关联数据"
    last = steps[-1]
    if "at_us" in last and "投递次数" in last["db"]:
        question = "补偿应在哪个检查点可见？确认丢失后允许再次入账吗？何时应人工接管？"
        counter = (f"末次投递检查后页面累计退款 {last['ui']['回执分']} 分，账本累计退款 "
                   f"{last['db']['refunded']} 分，待确认 {last['db']['待确认']} 条。"
                   "只检查页面可能漏掉重复入账或积压。")
        return {"question":question, "counterexample":counter,
                "risk":"末票可能被多次受理。退款事件积压会延迟到账，重复入账可能使退款超过实付。",
                "verification":" → ".join(verbs) + "。核对并发区间、受理数、同一事件的投递次数、回执、流水及库存。"}
    elif "checkpoint" in last:
        observed = evidence.summarize(last)
        reasons = " ".join(observed["reasons"])
        if observed["status"] == "insufficient":
            question = "还缺哪个独立来源或后续检查点，才能区分尚未完成、回执丢失和未记账？"
            counter = reasons
        elif observed["phase"] == "settled":
            question = "同一事件重投后，独立支付流水与公开回执应按什么业务口径核对？允许分笔退款吗？"
            counter = reasons or "应尝试寻找重复入账、流水遗漏或回执金额不同的对照轨迹。"
        elif observed["phase"] == "sold":
            question = "两个服务端请求区间重叠时，各个请求结果和已售票数应满足什么约束？"
            counter = "同批响应的成功数与持久化票数不同，或只看到客户端同时发送而没有服务端重叠。"
        else:
            question = "支付确认对应哪张票？支付回执与独立支付记录应如何核对？"
            counter = "页面显示支付成功，但找不到该票的支付记录。"
    elif last.get("storage")=="unobserved":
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
        summary = evidence.summarize(step) if "checkpoint" in step else None
        for group, kind in (("api","api"),("ui","ui"),("db","data"),("log","log"),("reload","ui")):
            if group not in step:
                continue
            payload = step[group]
            label = {"reload":"刷新后", "log":"事件记录"}.get(group,"")
            row = {"ref":f"{prefix}/{i}/{group}", "kind":kind, "facet":"data" if group == "db" else facet,
                   "note":f"第 {i} 步 {title(step)} · {label}" + json.dumps(payload, ensure_ascii=False)[:950]}
            if summary and summary["status"] == "insufficient":
                row["note"] += "；证据边界：" + " ".join(summary["reasons"])[:190]
            elif (summary and summary["phase"] == "settled" and group in ("ui", "reload", "db")):
                # Compare *actual* receipt projections to the independent journal, not to an inferred rule.
                amount = summary["refund_cents"] if group == "db" else payload["receipt_cents"]
                row.update(signal=f"step{i}.settled_refund_cents", value=amount)
            elif "state" in payload:
                row.update(signal=f"step{i}.state", value=payload["state"])
            if summary and summary["phase"] in evidence.PHASES:
                if group == "db" and summary["event_id"]:
                    cp = step["checkpoint"]
                    row["note"] += "；同一事件的投递与独立账本 " + json.dumps(
                        {k:cp[k] for k in ("event_id", "deliveries", "refund_entries")}, ensure_ascii=False)
                if group == "api" and summary["phase"] == "sold":
                    row["note"] += "；按编号关联实际响应与服务端起止时间（微秒） " + json.dumps(
                        step["checkpoint"]["requests"], ensure_ascii=False)
            row["note"] = row["note"][:1199]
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
            optional = {"outage","before_ui","log","reload","inputs","checkpoint","requests"} | inventories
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
            if "checkpoint" in step:
                evidence.validate_shape(step)
            elif "requests" in step:
                raise ValueError("分项响应需要对应的检查点")
            http = step["api"].get("http")
            if http is None and "checkpoint" in step and "http" not in step["api"]:
                # A concurrent batch has *two* actual status codes, not one aggregate HTTP.
                api = step["api"]
                if (not {"statuses", "successes"} <= api.keys()
                        or not isinstance(api["statuses"],str)
                        or not re.fullmatch(r"[1-5][0-9]{2},[1-5][0-9]{2}",api["statuses"])
                        or not evidence.integer(api["successes"], 0, 2)):
                    raise ValueError("并发阶段需要有界的响应码组合和成功数")
            elif not evidence.integer(http, 100, 599):
                raise ValueError("缺少实际 HTTP 状态")
    return raw
