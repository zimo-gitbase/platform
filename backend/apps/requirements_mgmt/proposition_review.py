"""Compare typed claims with the current run's facts. Never infer business approval."""
from collections import defaultdict

from .conditions import describe


def review_claims(drafts, index):
    facts = {f["id"]: f for f in index["facts"]}
    operations_with_candidates = {f"{method} {d['target_ref']}" for d in drafts
                                  for method in d.get("methods", []) if method != "ANY"}
    contracts = defaultdict(list)
    issues = []
    for fact in facts.values():
        if fact["kind"] == "接口契约":
            contracts[fact["operation"]].append(fact)
            if fact["operation"] not in operations_with_candidates:
                issues.append(dict(origin_key="", module="接口契约", category="omission",
                                   description=f"{fact['operation']} 只有契约线索或未进入清单，请核对适用版本",
                                   fact_ids=[fact["id"]]))

    for draft in drafts:
        notes = draft["review_notes"] = []

        def flag(category, message, *sources):
            keys = [f["id"] for f in sources]
            issues.append(dict(origin_key=draft["origin_key"], module=draft["module"],
                               category=category, description=message, fact_ids=keys))
            notes.append({"message": message, "fact_ids": keys})
            if category == "contradiction":
                draft["review_state"] = "conflict"
                draft["confidence"] = "low"
            elif category == "no_evidence" and draft["review_state"] != "conflict":
                draft["review_state"] = "unknown"

        linked = [facts[k] for k in draft.get("fact_ids", []) if k in facts]
        if not linked:
            flag("no_evidence", "本次事实库没有可定位的直接依据")
            continue
        if not draft.get("methods"):
            continue
        operations = {f"{m} {draft['target_ref']}" for m in draft["methods"] if m != "ANY"}
        direct = [f for f in linked if f.get("operation") in operations]
        if not direct:
            flag("no_evidence", "未找到能同时对应方法和路径的证据")
            continue
        rule = draft.get("rule")
        if rule:
            direct = [f for f in direct if f["kind"] == "源码分支" and f["detail"] == describe(rule)]
            if not direct:
                flag("no_evidence", "无法定位当前条件及结果，不能用同名接口替代")
                continue
            flag("scenario_gap", "未取得该分支触发条件和结果的独立对照记录", *direct)
        elif not any(f["kind"] == "网络观察" and f.get("http_status") for f in direct):
            flag("scenario_gap", "缺少当前操作的有效响应记录，角色及执行结果待核实", *direct)

        for fact in direct:
            if fact["kind"] not in ("网络观察", "源码分支"):
                continue
            status = rule.get("http_status") if rule else fact.get("http_status")
            if not status:
                continue
            for spec in contracts[fact["operation"]]:
                allowed = {s.upper() for s in spec["responses"]}
                if allowed and allowed.isdisjoint({"DEFAULT", str(status), str(status)[0]+"XX"}):
                    flag("contradiction", f"{fact['kind']}中的 HTTP {status} 未在同方法契约中声明，需核对版本与错误处理",
                         spec, fact)
                query = fact.get("query_keys")
                # The runner keeps up to twenty keys. A full buffer cannot prove absence.
                if query is not None and len(query) < 20 and 200 <= status < 300:
                    missing = sorted(set(spec["required_query"]) - {k.removesuffix("[redacted]") for k in query})
                    if missing:
                        flag("contradiction", f"成功响应对应的请求未见契约必填查询参数 {', '.join(missing)}，需核实默认值或代理补全",
                             spec, fact)
    return issues
