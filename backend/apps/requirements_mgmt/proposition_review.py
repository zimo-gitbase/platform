"""Review only typed, scoped observations. A linked clue is not acceptance evidence."""
from collections import defaultdict

from .cross_verify import normalize_endpoint_path


def _status_declared(spec, status):
    responses = {str(s).upper() for s in spec.get("responses", [])}
    if not responses:
        return None
    return not responses.isdisjoint({"DEFAULT", str(status), str(status)[0] + "XX"})


def _applicable(fact, specs):
    """Keep alternative contracts visible. Unrelated repos needn't share Git SHAs."""
    if fact.get("scope") == "source":
        source, rev = fact.get("source_id"), fact.get("source_version")
    else:
        source = fact.get("deployment_source_id")
        rev = fact.get("deployment_commit") or fact.get("source_commit")
    if source is not None and rev:
        same = [s for s in specs if s.get("source_id") == source]
        if same:
            return [s for s in same if s.get("source_version") == rev or s.get("commit") == rev]
    if rev and fact.get("scope") == "runtime" and source is None:
        matched = [s for s in specs if s.get("commit") == rev]
        if matched:
            return matched
        if all(s.get("commit") for s in specs):
            return []
    return specs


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
            if not specs:
                continue
            if not rule:
                # Only compare contracts selected for this unambiguous operation.
                referenced = {f["id"] for f in linked if f["kind"] == "接口契约"}
                specs = [s for s in specs if s["id"] in referenced]
                if not specs:
                    continue
            applied = _applicable(observed, specs)
            if not applied:
                flag("scenario_gap", "方法和路径相同，但证据的来源版本与契约不一致，不作矛盾判定", observed, *specs)
                continue
            decisions = {_status_declared(spec, status) for spec in applied}
            if decisions == {False}:
                flag("contradiction", f"{observed['kind']}中的 HTTP {status} 未在所比契约声明；请核对适用部署和错误约定",
                     *applied, observed)
            elif False in decisions and len(decisions) > 1:
                flag("scenario_gap", f"不同契约对 HTTP {status} 的声明不一致或不完整，适用版本待核对", *applied, observed)
            keys = observed.get("query_keys")
            if keys is None or not 200 <= status < 300:
                continue
            observed_keys = {k.removesuffix("[redacted]") for k in keys}
            required = [set(s.get("required_query", [])) for s in applied]
            common = set.intersection(*required) - observed_keys
            disputed = set.union(*required) - observed_keys - common
            if disputed:
                flag("scenario_gap", "不同契约对必填查询参数 " + "、".join(sorted(disputed)) + " 的要求不一致",
                     *applied, observed)
            if not common:
                continue
            fields = "、".join(sorted(common))
            complete = observed.get("query_keys_complete")
            if not all(s.get("query_contract_complete", True) for s in applied):
                flag("scenario_gap", f"契约含未解析的参数引用，无法确认 {fields} 在此操作是否必填",
                     *applied, observed)
            elif complete is True:
                flag("contradiction", f"成功响应的完整请求键清单缺少契约必填查询参数 {fields}，需核实部署或代理补全",
                     *applied, observed)
            elif complete is False or len(keys) < 20:
                flag("scenario_gap", f"采集的查询键未见 {fields}，但键清单完整性未证实，不能判定违反契约",
                     *applied, observed)
    return issues
