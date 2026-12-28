"""Review only typed, scoped observations. A linked clue is not acceptance evidence."""
from collections import defaultdict

from .cross_verify import normalize_endpoint_path
from .evidence_outcomes import contract_checks


def review_claims(drafts, index):
    facts = {f["id"]: f for f in index["facts"]}
    ops = {f"{m} {normalize_endpoint_path(d['target_ref'])}" for d in drafts
           for m in d.get("methods", []) if m != "ANY"}
    contracts, issues = defaultdict(list), []
    for f in facts.values():
        if f["kind"] == "接口契约":
            contracts[f["operation"]].append(f)
            if f["operation"] not in ops:
                issues.append(dict(origin_key="", module="接口契约", category="omission",
                    description=f"{f['operation']} 只有契约线索或未进入清单，请核对适用版本", fact_ids=[f["id"]]))

    for draft in drafts:
        notes, seen = [], set()
        draft["review_notes"] = notes
        def flag(category, message, *sources):
            ids = list(dict.fromkeys(f["id"] for f in sources))
            key = category, message, tuple(ids)
            if key in seen:
                return
            seen.add(key)
            issues.append(dict(origin_key=draft["origin_key"], module=draft["module"], category=category,
                               description=message, fact_ids=ids))
            notes.append({"message": message, "fact_ids": ids})
            if category == "contradiction":
                draft["review_state"], draft["confidence"] = "conflict", "low"
            elif category == "no_evidence" and draft.get("review_state") != "conflict":
                draft["review_state"] = "unknown"

        linked = [facts[k] for k in draft.get("fact_ids", []) if k in facts]
        direct = [facts[k] for k in draft.get("direct_fact_ids", []) if k in facts]
        rule = draft.get("rule")
        # Even a unique structured but unlocated branch is only a reference. It may
        # expose a disagreement between records, never verify the candidate.
        branch_refs = [facts[x["fact_id"]] for x in draft.get("fact_links", [])
                       if x.get("relation") == "branch_reference" and x["fact_id"] in facts]
        if not linked:
            flag("no_evidence", "本次没有能定位到当前命题的依据；未匹配来源保持未关联")
            continue
        if rule:
            branches = [f for f in direct if f["kind"] == "源码分支"]
            if branches:
                flag("scenario_gap", "源码定位了条件及结果，未取得该分支触发条件和结果的独立对照记录", *branches)
            elif branch_refs:
                flag("no_evidence", "有相同结构的分支记录，但触发条件的源码位置或版本未定位，未实测", *branch_refs)
            else:
                flag("no_evidence", "无法唯一定位当前分支的来源及版本，不能用同名接口替代", *linked)
            compare = branches + branch_refs
            if compare and draft.get("evidence_assessment", {}).get("route_binding") == "ambiguous":
                flag("scenario_gap", "能定位本源码分支，但路径模板对应关系未确定，不跨来源比对契约或运行结果", *compare)
                compare = []
        elif not direct:
            flag("no_evidence", "现有界面、契约或测试引用只是上下文，未定位该候选描述的具体行为", *linked[:8])
            continue
        elif draft.get("methods"):
            compare = [f for f in direct if f["kind"] == "网络观察"]
            if not compare:
                flag("scenario_gap", "缺少当前操作的有效响应记录，角色及执行结果待核实", *direct[:8])
        else:
            # A schema declaration or a page render says nothing about side effects.
            continue
        for observed in compare:
            status = rule.get("http_status") if rule else observed.get("http_status")
            if type(status) is not int or not 100 <= status <= 599:
                continue
            specs = contracts.get(observed.get("operation"), [])
            if "comparable_contract_ids" in observed:
                eligible = set(observed["comparable_contract_ids"])
                if specs and not eligible:
                    flag("scenario_gap", "同展示路径的契约无法与当前记录的具体路由匹配", observed, *specs)
                specs = [spec for spec in specs if spec["id"] in eligible]
            if not rule:
                referenced = {f["id"] for f in linked if f["kind"] == "接口契约"}
                specs = [s for s in specs if s["id"] in referenced]
            for category, _, message, applied in contract_checks(dict(observed, http_status=status), specs):
                flag(category, message, *applied, observed)
    return issues
