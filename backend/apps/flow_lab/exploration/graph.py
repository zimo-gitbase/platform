"""Compare observed transitions. No graph edge implies an acceptance rule."""
from collections import defaultdict
import json


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def screen(step, prior):
    data = step.get("before_ui" if prior else "ui", {})
    db = step.get("before" if prior else "db")
    return {"view":data.get("view", ""), "state":data.get("state"),
            "db":db, "controls":sorted(step.get("controls" if prior else "next_controls", [])),
            "disabled":sorted(step.get("disabled" if prior else "next_disabled", []))}


def graph(traces):
    nodes, edges, findings = {}, {}, []
    actions, witnesses, seen = set(), {}, set()
    branches, permissions = defaultdict(dict), defaultdict(dict)

    def node(role, value):
        key = canonical([role, value])
        if key not in nodes:
            nodes[key] = {"id":len(nodes)+1, "role":role, **value}
        return nodes[key]["id"]

    def finding(kind, question, *rows):
        findings.append({"kind":kind, "question":question,
                         "refs":[{"key":r["key"],"step":r["step"]} for r in rows]})

    for trace in traces:
        prior = None
        for i,s in enumerate(trace["steps"],1):
            role, name, http = s["role"], s["action"], s["api"].get("http")
            left, right = screen(s, True), screen(s, False)
            if left["db"] is None:
                # No persisted state means no evidence that two visits can be joined.
                left["witness"] = [trace["key"], i, "before"]
                right["witness"] = [trace["key"], i, "after"]
            if trace["steps"][0].get("inputs"):
                left["inputs"] = right["inputs"] = trace["steps"][0]["inputs"]
            start, end = node(role,left), node(role,right)
            row = {"key":trace["key"],"step":i,"from":start,"to":end,"role":role,"action":name,
                   "status":http or s["api"].get("statuses"),
                   "source":left["view"] or left["state"] or "未记录页面",
                   "target":right["view"] or right["state"] or "未记录页面"}
            if prior and prior[1] is not None and left["db"] is not None and canonical(prior[1]) != canonical(s["before"]):
                finding("记录断点", "前一步读库结果与下一步操作前不一致。期间是否有异步写入或缺失步骤？", prior[0],row)
            if prior and "before_ui" in s and any(
                    prior[2][k] != s["before_ui"][k] for k in ("view", "state")
                    if k in prior[2] and k in s["before_ui"]):
                finding("界面断点", "两步间的页面或状态发生变化。是否漏记了跳转、刷新或角色切换？",prior[0],row)
            prior = (row,right["db"],s["ui"])
            group = (start, name, end, row["status"], s.get("outage",False))
            actions.add((start,name))
            witnesses.setdefault(start,(trace["key"],i,"before"))
            witnesses.setdefault(end,(trace["key"],i,"after"))
            witness = (group,canonical([s.get(k,{}).get("state") for k in ("api","log","reload")]))
            if witness in seen:
                continue
            seen.add(witness)
            edges.setdefault(group,row)
            # Compare roles only for the same view, data, action and dependency availability.
            comparable = canonical([left["view"],left["state"],left["db"],left.get("inputs"),name,s.get("outage",False)])
            if isinstance(http,int) and left["db"] is not None:
                if 200 <= http < 300 or http in (401,403):
                    permissions[comparable][role, http] = row
            branches[(start,name,s.get("outage",False))][(end,row["status"])] = row
            if http and http >= 400 and left["db"] is not None and any(
                    canonical(v)!=canonical(s["db"][k]) for k,v in s["before"].items() if k in s["db"]):
                finding("失败后变更", f"「{name}」返回 {http} 却伴随数据变化。哪些写入应回滚？",row)
            if left["view"] and left["view"] != right["view"]:
                row["navigation"] = True
            if s.get("reload") and "state" in s["ui"] and s["reload"]["state"] != s["ui"]["state"]:
                finding("刷新后变化", f"「{name}」后页面为 {s['ui'].get('state')}，刷新后为 "
                        f"{s['reload']['state']}。应该以哪个状态为准，最迟何时一致？",row)
            if len({canonical(s[g]["state"]) for g in ("api","ui","db","log","reload")
                    if g in s and "state" in s[g]}) > 1:
                finding("跨层冲突", f"「{name}」的可见状态与其他来源不一致。核实响应、事件及数据提交时点。",row)
    for records in permissions.values():
        denied = [r for r in records.values() if r["status"] in (401,403)]
        allowed = [r for r in records.values() if 200 <= r["status"] < 300]
        pair = next(((a,d) for a in allowed for d in denied if a["role"] != d["role"]), None)
        if pair:
            a,d = pair
            finding("角色差异", f"同一前置条件下，「{a['action']}」对 {a['role']} 返回 "
                    f"{a['status']}，对 {d['role']} 返回 {d['status']}。权限边界是否符合约定？",a,d)
    for variants in branches.values():
        if len(variants) > 1:
            finding("结果分叉","同一可见前置条件下出现不同结果，是否还有隐藏条件、并发或同步延迟？",
                    *list(variants.values())[:5])
    missing = []
    for state in nodes.values():
        key,i,phase = witnesses[state["id"]]
        for label in dict.fromkeys(state["controls"]+state["disabled"]):
            if (state["id"],label) in actions:
                continue
            reason = "未记录操作"
            if label in state["disabled"]:
                reason = "控件禁用"
            elif state["controls"].count(label) > 1:
                reason = "同名控件"
            missing.append({"id":state["id"],"view":state["view"],"state":state["state"] if state["state"] is not None else "未记录",
                            "role":state["role"],"key":key,"step":i,"phase":phase,
                            "action":label,"reason":reason})
    return {"nodes":list(nodes.values()),"edges":list(edges.values()),"findings":findings,"missing":missing,
            "views":sorted({n["view"] for n in nodes.values() if n["view"]})}
