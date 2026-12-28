"""Optional, two-stage semantic discovery over the current run's typed facts.

No source files, runtime values, raw messages, paths, identifiers of customers, or
historical requirements are sent to a model. Models select structured propositions;
the platform builds the actual draft and its evidence/verification boundaries.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
from collections import Counter, defaultdict

_MAX_BATCHES = 4
_DEFAULT_BATCHES = 3
_GROUPS_PER_BATCH = 3
_FACTS_PER_GROUP = 8
_MAX_SYMBOLS = 8
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "IPC"}
_PRIVATE = re.compile(r"passw|secret|token|credential|api.?key|cookie|auth|private|session|email|phone|address|account|ssn|bearer|signature|identity|uuid|user.?id|access.?key", re.I)
_SYMBOL = re.compile(r"[A-Za-z][A-Za-z_]{0,35}\Z")
_SYNTAX = {"get", "len", "int", "str", "bool", "float", "list", "dict", "set", "tuple", "isinstance", "self", "request", "data", "body", "payload", "params", "query"}
_ASSERTION = re.compile(r"已(?:经)?(?:确认|验证|验收|通过|证明)|保证|确保|必然|一定|必须|应当|严格要求|百分之|"
                        r"管理员|超级用户|VIP|权限提升|密码|令牌|凭据|鉴权密钥|邮箱|手机号|银行卡|"
                        r"第[零一二三四五六七八九十百千万两]|[零一二三四五六七八九十百千万两]+(?:次|秒|小时|天|条|元|个|岁|倍|小时|分钟|毫秒|百分比)", re.I)
_OPERATORS = {
    ast.Eq:"equals", ast.NotEq:"not_equal", ast.Lt:"less", ast.LtE:"at_most", ast.Gt:"greater",
    ast.GtE:"at_least", ast.In:"member_of", ast.NotIn:"not_member", ast.Is:"identity_check",
    ast.IsNot:"not_identity", ast.Not:"negation", ast.And:"and", ast.Or:"or",
    ast.Add:"add", ast.Sub:"subtract", ast.Mult:"multiply", ast.Div:"divide", ast.FloorDiv:"integer_divide",
    ast.Mod:"remainder", ast.Pow:"power"
}
# Exact generic vocabulary only: never transmit arbitrary element text or state values.
_SAFE_STATES = {"draft","pending","running","done","completed","active","inactive","enabled","disabled",
                "failed","success","cancelled","canceled","ready","approved","rejected","archived"}
_ACTIONS = {
    "save":"save","保存":"save","提交":"submit","submit":"submit","取消":"cancel","cancel":"cancel",
    "查看":"view","view":"view","预览":"preview","preview":"preview","刷新":"refresh","refresh":"refresh",
    "搜索":"search","search":"search","查询":"query","query":"query","筛选":"filter","filter":"filter",
    "新建":"create","create":"create","编辑":"edit","edit":"edit","删除":"delete","delete":"delete",
    "确认":"confirm","confirm":"confirm","下载":"download","download":"download",
}
_DIMENSIONS = {
    "validation": ("输入约束", "alternate_input", "固定其他条件，分别核对约束两侧的输入、反馈及对象是否发生意外变化；独立确认允许范围。"),
    "calculation": ("计算规则", "independent_result", "准备可独立计算的隔离输入，对照实际结果与业务方确认的计算口径；不以实现值本身作预期。"),
    "persistence": ("数据变更", "read_after_operation", "在获准的隔离环境记录操作前状态、操作后状态与重新读取的结果，区分调用与真实持久化。"),
    "failure_handling": ("失败反馈", "independent_failure", "用获准的隔离场景对照正常与失败条件，记录用户可见反馈及数据结果；源码状态不是验收预期。"),
    "state_semantics": ("状态含义", "compare_state", "在独立约定的状态场景下比较操作前后及重新读取的结果；明确哪些状态变化属于业务完成。"),
    "result_semantics": ("结果含义", "independent_result", "用可独立核实的对象比较实际返回、可见页面与独立预期；字段存在不代表正确。"),
    "interaction": ("交互效果", "idle_comparison", "在授权隔离页面比较空闲与明确操作的变化；仅有请求时间相关性不证明操作原因或结果。"),
}
_SOURCE_KIND = {"源码分支", "服务源码观察", "接口契约"}
_SERVICE_MAP = {
    "service_calculation": "calculation",
    "service_persistence": "persistence",
    "service_raise": "failure_handling",
    "service_return": "result_semantics",
}


def _symbol(value):
    return value if isinstance(value,str) and _SYMBOL.fullmatch(value) and not _PRIVATE.search(value) and value.lower() not in _SYNTAX else ""


def _symbols(values):
    return list(dict.fromkeys(s for value in values if (s := _symbol(value))))[:_MAX_SYMBOLS]


def _expression_shape(text):
    """Project AST to identifier and operator names only, not source or literal values."""
    if not isinstance(text,str) or len(text)>700 or _PRIVATE.search(text):
        return {}, []
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError,ValueError,RecursionError):
        return {}, []
    names, operations = [], []
    for node in ast.walk(tree):
        if type(node) in _OPERATORS:
            operations.append(_OPERATORS[type(node)])
        elif isinstance(node, ast.Attribute):
            names.append(node.attr)
        elif isinstance(node,ast.Name):
            names.append(node.id)
        elif isinstance(node,ast.Call):
            if isinstance(node.func,ast.Attribute) and node.func.attr=="get":
                if node.args and isinstance(node.args[0],ast.Constant):
                    names.append(node.args[0].value)
            if isinstance(node.func,ast.Name) and node.func.id=="isinstance":
                operations.append("type_check")
        elif isinstance(node,ast.Subscript) and isinstance(node.slice,ast.Constant):
            names.append(node.slice.value)
    fields = _symbols(names)
    return {"symbols":fields, "operators":list(dict.fromkeys(operations))[:8]}, fields


def _http(code):
    return code if type(code) is int and 100<=code<=599 else None


def _located(fact,index):
    return (fact.get("run_id")==index.get("run_id") and bool(fact.get("version"))
            and fact.get("source_id") not in (None,"") and bool(fact.get("source_version"))
            and bool(fact.get("file_path")) and type(fact.get("line_number")) is int
            and fact["line_number"]>0 and bool(fact.get("file_version")))


def _projection(f,index):
    """Strict allowlist. There is no path/raw-detail field in outbound payloads."""
    if f.get("method") not in _METHODS or not f.get("path") or f.get("run_id")!=index.get("run_id") or not f.get("version"):
        return None
    kind=f.get("kind")
    if kind in _SOURCE_KIND and f.get("scope")=="source":
        if not _located(f,index):
            return None
        info={"family":"source"}
        dimensions=[]
        fields=[]
        if kind=="源码分支":
            rule=f.get("rule")
            if not isinstance(rule,dict):
                return None
            shape,fields=_expression_shape(rule.get("condition"))
            info.update(shape)
            if rule.get("kind")=="guard":
                code=_http(rule.get("http_status"))
                if not code:
                    return None
                info.update(type="guard",observed_response_status=code)
                if code>=400:
                    dimensions.append("failure_handling")
                if code in (400,422) and fields and shape.get("operators"):
                    dimensions.append("validation")
            elif rule.get("kind")=="state":
                field=_symbol(rule.get("field"))
                if not field:
                    return None
                fields=list(dict.fromkeys([field]+fields))[:_MAX_SYMBOLS]
                state=rule.get("value")
                info.update(type="response_state",symbols=fields)
                if isinstance(state,str) and state.lower() in _SAFE_STATES:
                    info["source_state"]=state.lower()
                dimensions+=["state_semantics","result_semantics"]
        elif kind=="服务源码观察":
            service=f.get("service_kind")
            dimension=_SERVICE_MAP.get(service)
            if not dimension:
                return None
            shape,fields=_expression_shape(f.get("condition"))
            info.update(type=dimension,**shape)
            if service=="service_calculation":
                # Parse the scanner's typed calculation display, then project syntax.
                # Never send or preserve the raw expression in the outbound record.
                prefix="源码计算："
                detail=f.get("detail")
                if isinstance(detail,str) and detail.startswith(prefix):
                    calc,names=_expression_shape(detail[len(prefix):])
                    info["symbols"]=_symbols([*fields,*names])
                    info["operators"]=list(dict.fromkeys(info.get("operators",[])+calc.get("operators",[])))[:8]
                    fields=info["symbols"]
            dimensions.append(dimension)
        else:
            fields=_symbols(f.get("required_query") or [])
            if not fields or f.get("query_contract_complete") is not True:
                return None
            info.update(type="declared_required_query",symbols=fields)
            dimensions.append("validation")
        if not dimensions:
            return None
        info["dimensions"]=dimensions
        return info, fields, ("source",str(f["source_id"]),f["source_version"],f["method"],f["path"])
    if (kind=="状态观察" and f.get("scope")=="runtime" and f.get("action_kind") in {"click","navigate"}
            and f.get("action_id") and f.get("from_sig") and f.get("to_sig")
            and f.get("state_change") in {"changed","unchanged"} and f.get("assertion_result")=="not_checked"):
        # Only fixed vocabulary; arbitrary page labels, usernames and URLs stay local.
        info={"family":"runtime","type":"state_observation",
              "observed_action":f["action_kind"],"observed_change":f["state_change"],
              "dimensions":["interaction"]}
        label=_ACTIONS.get(str(f.get("action_label") or "").strip().lower())
        if label:
            info["known_action_label"]=label
        return info, [], ("runtime",str(index.get("run_id")),str(f["action_id"]),f["method"],f["path"])
    return None


def _groups(drafts,index):
    endpoint={}
    for d in drafts:
        methods=d.get("methods")
        if (isinstance(methods,list) and len(methods)==1 and methods[0] in _METHODS
                and not d.get("rule") and not d.get("model_semantics") and d.get("target_ref")
                and d.get("evidence_assessment",{}).get("route_binding")!="ambiguous"
                and d.get("cross_status")!="conflict"):
            key=methods[0],d["target_ref"]
            # Avoid using an unrelated candidate/module for the same operation.
            endpoint.setdefault(key,[]).append(d)
    groups=defaultdict(list)
    seen=set()
    runtime_requests={(f.get("action_id"),f.get("request_id"),f.get("method"),f.get("path"),f.get("outcome"))
                      for f in index.get("facts",[]) if isinstance(f,dict) and f.get("kind")=="网络观察"
                      and f.get("run_id")==index.get("run_id") and f.get("same_origin") is True
                      and f.get("request_id") and f.get("action_id") and f.get("outcome") in ("response","http_error")}
    for f in index.get("facts",[]):
        if not isinstance(f,dict) or not isinstance(f.get("id"),str) or f["id"] in seen:
            continue
        seen.add(f["id"])
        base=endpoint.get((f.get("method"),f.get("path")),[])
        if len(base)!=1:
            continue
        if f.get("kind")=="状态观察" and (f.get("action_id"),f.get("request_id"),f.get("method"),f.get("path"),f.get("outcome")) not in runtime_requests:
            continue
        p=_projection(f,index)
        if p:
            info,symbols,scope=p
            groups[scope].append((f,info,symbols,base[0]))
    ordered=[sorted(groups[key],key=lambda row:row[0]["id"]) for key in sorted(groups)]
    windows=[]
    for offset in range(0,max((len(g) for g in ordered),default=0),_FACTS_PER_GROUP):
        windows.extend(g[offset:offset+_FACTS_PER_GROUP] for g in ordered if len(g)>offset)
    return len(ordered),windows


def _configured_chat():
    # Explicit run-level consent is checked before looking at configuration.
    from apps.core.llm_config import get_global_llm_config
    from .prd_engine import _llm_chat_json
    cfg=get_global_llm_config()
    if cfg.get("api_base") and cfg.get("api_key") and cfg.get("model"):
        return _llm_chat_json
    if all(os.environ.get(k) for k in ("MAGPIE_API_BASE","MAGPIE_API_KEY","MAGPIE_MODEL")):
        return _llm_chat_json
    return None


def _call(chat,system,payload):
    try:
        return chat(system,json.dumps(payload,ensure_ascii=False),use_strong=True,timeout=25)
    except Exception:
        # No response body, key, endpoint or exception detail in project history.
        return None


def _records(rows):
    # All input fact groups have one unique operation and source/revision (or one action).
    specs={}
    wire=[]
    for n, rows_in_group in enumerate(rows):
        scope=f"g{n}"
        info={}
        wire_facts=[]
        for i,(fact,p,symbols,base) in enumerate(rows_in_group):
            ref=f"{scope}f{i}"
            info[ref]=(fact,p,symbols,base)
            wire_facts.append(dict(ref=ref,**p))
        specs[scope]=info
        wire.append({"scope":scope,"method":rows_in_group[0][0]["method"],"facts":wire_facts})
    return specs,wire


def _hypothesis(text, symbols, subject, dimension):
    """Accept a bounded Chinese review question, never a new executable criterion.

    No URL, markup, quoted literal, unbound identifier, numeric quantity, role or
    assertion of business success. Free-form semantics remain an inference even
    when a second model agrees; its truth cannot be proved by text validators.
    """
    if (not isinstance(text,str) or text != text.strip() or not 10<=len(text)<=100
            or not text.endswith(("？","?")) or not re.search("[\u3400-\u9fff]{4,}",text)
            or not re.fullmatch(r"[\u3400-\u9fffA-Za-z_ ，。、；：？?（）-]+",text)
            or _PRIVATE.search(text) or _ASSERTION.search(text)
            or not re.search(r"是否|如何|哪些|什么|何时|哪种",text)):
        return False
    if subject and subject not in text:
        return False
    # Require a concrete dimension-related question, not generic praise or a
    # request to improve the software as a whole.
    clue={
        "validation":r"输入|字段|条件|校验|格式|提供|缺失|填写|反馈",
        "calculation":r"计算|数量|公式|精度|结果",
        "persistence":r"数据|保存|记录|变更|状态|读取",
        "failure_handling":r"失败|异常|反馈|错误|拒绝|条件",
        "state_semantics":r"状态|变化|条件|返回|结果",
        "result_semantics":r"结果|返回|字段|显示|反馈|条件",
        "interaction":r"操作|点击|页面|变化|结果|反馈",
    }[dimension]
    if not re.search(clue,text):
        return False
    allowed=set(symbols)
    # Pass only the already selected identifiers; other English words might
    # introduce arbitrary entities, new state labels or values.
    if set(re.findall(r"[A-Za-z_]+",text))-allowed:
        return False
    return True


def _proposals(result,specs):
    """Validate references and dimensions against schema and support, never against title similarity."""
    if not isinstance(result,list):
        return [],1
    proposals, seen=[],set()
    counts=Counter()
    rejected=max(0,len(result)-2*len(specs))
    for row in result[:2*len(specs)]:
        if (not isinstance(row,dict) or set(row)!={"scope","dimension","subject","refs","hypothesis"}
                or not all(isinstance(row[k],str) for k in ("scope","dimension","subject"))
                or row["scope"] not in specs or row["dimension"] not in _DIMENSIONS
                or not isinstance(row["refs"],list) or not 1<=len(row["refs"])<=4
                or not all(isinstance(k,str) for k in row["refs"])):
            rejected+=1;continue
        if counts[row["scope"]]>=2:
            rejected+=1;continue
        rows=specs[row["scope"]]
        if len(set(row["refs"]))!=len(row["refs"]) or not set(row["refs"])<=rows.keys():
            rejected+=1;continue
        selected=[rows[k] for k in row["refs"]]
        # Every cited fact, not merely one, must support the selected dimension.
        if not all(row["dimension"] in p.get("dimensions",[]) for _,p,_,_ in selected):
            rejected+=1;continue
        symbols=set().union(*(set(s) for _,_,s,_ in selected))
        if row["subject"] and (row["subject"] not in symbols
                               or any(s and row["subject"] not in s for _,_,s,_ in selected)):
            rejected+=1;continue
        if symbols and not row["subject"]:
            rejected+=1;continue
        if not _hypothesis(row["hypothesis"],symbols,row["subject"],row["dimension"]):
            rejected+=1;continue
        key=(row["scope"],row["dimension"],row["subject"],tuple(sorted(row["refs"])))
        if key in seen:
            rejected+=1;continue
        seen.add(key)
        counts[row["scope"]]+=1
        proposals.append((dict(row,id=f"h{len(proposals)}"),selected))
    return proposals,rejected


def _review(result,proposals):
    # Reject duplicates, unmatched or altered references and unsupported challenge kinds.
    if not isinstance(result,list):
        return [],len(proposals)
    grouped=defaultdict(list)
    for row in result:
        if (isinstance(row,dict) and isinstance(row.get("id"),str)):
            grouped[row["id"]].append(row)
    accepted=[]
    for p,selected in proposals:
        items=grouped.get(p["id"],[])
        if len(items)!=1:
            continue
        r=items[0]
        if (set(r)!={"id","decision","refs","challenge","hypothesis"} or r["decision"]!="retain_hypothesis"
                or r["hypothesis"]!=p["hypothesis"]
                or not isinstance(r["refs"],list) or not all(isinstance(x,str) for x in r["refs"])
                or set(r["refs"])!=set(p["refs"]) or len(r["refs"])!=len(p["refs"])
                or r["challenge"]!=_DIMENSIONS[p["dimension"]][1]):
            continue
        accepted.append((p,selected,r["challenge"]))
    return accepted,len(proposals)-len(accepted)


def _local_description(f):
    if f["kind"]=="源码分支":
        # This is local rendering of already captured, typed evidence, not model input.
        rule=f["rule"]
        condition=rule.get("condition") or "返回分支"
        if rule.get("kind")=="guard":
            return f"源码条件 {condition} → HTTP {rule['http_status']}（未证明该条件已执行）"
        return f"源码条件 {condition} → 响应字段 {rule.get('field')} = {rule.get('value')}（不是业务验收）"
    if f["kind"]=="接口契约":
        return "契约声明的必填查询字段："+"、".join(_symbols(f.get("required_query",[])))
    if f["kind"]=="服务源码观察":
        meaning={"service_calculation":"计算表达式","service_persistence":"数据操作调用",
                 "service_raise":"抛出分支","service_return":"返回表达式"}.get(f.get("service_kind"),"服务调用")
        return f"定位到{meaning}（执行结果未知），具体内容见此事实记录。"
    return f"运行观察：{f.get('action_kind')}；页面状态记录为 {f.get('state_change')}，未作业务断言。"


def _draft(proposal,selected,challenge,index):
    ident=sorted(f["id"] for f,_,_,_ in selected)
    primary,_,_,base=selected[0]
    dimension=proposal["dimension"]
    label,_,check=_DIMENSIONS[dimension]
    # Identity depends on the chosen scoped source statements, not model wording or run order.
    key=hashlib.sha256(json.dumps([primary["method"],primary["path"],dimension,proposal["subject"],ident],
                                  ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:20]
    origin="mine:model_hypothesis:"+key
    subject=(" · "+proposal["subject"]) if proposal["subject"] else ""
    title=f"模型待核假设 · {label}{subject} · {primary['method']} {primary['path']} · {key[:8]}"
    question=f"此操作的{label}{subject}应满足什么独立业务预期，当前实现是否与其一致？"
    fact_ids=[]
    refs=[]
    evs=[]
    content=[f"**模型提出的待人工复核假设：**{proposal['hypothesis']}",
             f"{question} 这是模型形成的可疑问解释，不是正式需求，也未通过验收。",
             "**本次依据（事实仅证明其自身所述范围）：**"]
    for f,p,_,_ in selected:
        fid=f["id"]
        relation="model_hypothesis_basis"
        refs.append({"fact_id":fid,"fact_version":f["version"],"relation":relation})
        fact_ids.append(fid)
        detail=_local_description(f)
        content.append(f"- [{fid}] {detail}")
        if f.get("scope")=="source":
            evs.append({"source_type":"code_ast","source_id":f["source_id"],"repo_role": "backend",
                        "source_ref":f"{f['file_path']}:{f['line_number']}","file_path":f["file_path"],
                        "line_number":f["line_number"],"snippet":detail[:400],"confidence":"low","content_hash":""})
        else:
            evs.append({"source_type":"runtime_state","repo_role":"runtime","source_ref":f"runtime:fact:{fid}",
                        "file_path":"","line_number":None,"snippet":detail,"confidence":"low","content_hash":""})
    content.extend(["**独立反证方向：** "+check,"**缺口：** 未取得独立的业务意图、授权角色与预期结果；保留为待选技术线索。"])
    return {"origin_key":origin,"module":base["module"],"category":"FR","priority":"P1",
            "title":title[:280],"summary":f"{label}{subject}（待人工确认）","content":"\n\n".join(content),
            "user_story":question,"acceptance_criteria":"- "+check,"confidence":"low","cross_status":"incomplete",
            "semantic_kind":"technical_lead","intent_status":"unconfirmed","candidate_origin":"model_hypothesis",
            "target_ref":primary["path"],"methods":[primary["method"]],"non_goals":"","open_questions":[question,proposal["hypothesis"]],
            "evidences":evs,"fact_ids":fact_ids,"fact_links":[{"fact_id":r["fact_id"],"relation":r["relation"],"direct":False} for r in refs],
            "direct_fact_ids":[],"review_state":"unknown","observations":[],
            "evidence_assessment":{"coverage_kind":"reference_only","claim_scope":"model_hypothesis","business_verified":False,
                                  "route_binding":"not_disputed","direct_kinds":[]},
            "model_semantics":{"state":"hypothesis_only","dimension":dimension,"subject":proposal["subject"],
                               "challenge":challenge,"facts":refs,"hypothesis":proposal["hypothesis"],
                               "assertion_result":"not_checked","critic_scope":"model_review_not_business_verification"}}


def generate_semantic_candidates(drafts, fact_index, *, enabled=False, allow_fact_transfer=False,
                                 chat=None, max_batches=_DEFAULT_BATCHES, cancel_check=None, cursor=None):
    """Append only retained, reference-checked hypotheses; never mutate existing drafts.

    Explicit consent and configured provider are required. Limits count actual model
    batches, not product requirements. Unvisited groups and rejected proposals stay visible.
    """
    stats={"status":"disabled","eligible_groups":0,"eligible_operation_scopes":0,
           "attempted_groups":0,"processed_groups":0,"unprocessed_groups":0,"next_cursor":None,
           "calls":0,"proposed":0,"retained":0,"rejected":0,"duplicates":0,"facts_deferred":0,
           "message":"未明确启用模型语义挖掘；未发送事实。"}
    if enabled is not True or allow_fact_transfer is not True:
        return stats
    if type(max_batches) is not int or max_batches<1:
        return {**stats,"status":"invalid_budget","message":"模型处理预算无效；未发送事实。"}
    if cancel_check and cancel_check():
        return {**stats,"status":"cancelled","message":"任务已取消；未发送事实。"}
    try:
        chat=chat or _configured_chat()
    except Exception:
        chat=None
    if not chat:
        return {**stats,"status":"no_configuration","message":"模型未配置；保留全部静态草案，未发送事实。"}
    operation_count,groups=_groups(drafts,fact_index)
    stats["eligible_groups"]=len(groups)
    stats["eligible_operation_scopes"]=operation_count
    fingerprint=hashlib.sha256(json.dumps([fact_index.get("run_id"),[
        [(f["id"],f["version"]) for f,_,_,_ in g] for g in groups]],sort_keys=True).encode()).hexdigest()
    offset=0
    if cursor is not None:
        if (not isinstance(cursor,dict) or set(cursor)!={"fingerprint","offset"}
                or cursor["fingerprint"]!=fingerprint or type(cursor["offset"]) is not int
                or not 0<=cursor["offset"]<=len(groups)):
            return {**stats,"status":"invalid_cursor","message":"续跑范围或事实版本已变化；请从本次事实重新开始，未发送事实。"}
        offset=cursor["offset"]
    budget=min(max_batches,_MAX_BATCHES)*_GROUPS_PER_BATCH
    eligible=groups[offset:offset+budget]
    existing={d.get("origin_key") for d in drafts}
    stats["status"]="complete"
    for start in range(0,len(eligible),_GROUPS_PER_BATCH):
        if cancel_check and cancel_check():
            stats["status"]="cancelled";break
        batch=eligible[start:start+_GROUPS_PER_BATCH]
        stats["attempted_groups"]+=len(batch)
        specs,wire=_records(batch)
        stats["calls"]+=1
        proposed=_call(chat,
            "你仅根据结构化事实提出待人工核实的业务假设。禁止猜测具体业务规则、角色、数值、预期和验收结论。"
            "每项仅选择组内所有引用均支持的 dimension；subject 必须是所选事实的 symbols 之一，事实没有符号时填空字符串。"
            "hypothesis 用 10 至 100 字的中文疑问句，结合选中字段符号、条件类型和结果，概括需要人工核实的具体业务含义，"
            "以是否或如何提问，不给出验收结论、数值、角色、额外实体、英文新标识符、URL、引用值或 HTML；"
            "不要只复述维度名称。输出 JSON 数组，每项只有 scope、dimension、subject、refs、hypothesis，"
            "每组最多两项，可返回空数组。",
            wire)
        valid,rejected=_proposals(proposed,specs)
        stats["proposed"]+=len(valid)
        stats["rejected"]+=rejected
        if proposed is None or not isinstance(proposed,list):
            stats["status"]="partial_provider_failure"
            break
        if not valid:
            stats["processed_groups"]+=len(batch)
            continue
        if cancel_check and cancel_check():
            stats["status"]="cancelled";break
        critic=[{"proposal":p,"facts":[dict(ref=ref,**specs[p["scope"]][ref][1]) for ref in p["refs"]],
                 "allowed_challenge":_DIMENSIONS[p["dimension"]][1]} for p,_ in valid]
        stats["calls"]+=1
        reviewed=_call(chat,
            "独立反证角色：检查候选是否只由列出的每条结构化事实支持为待核假设，"
            "完整检查 hypothesis 的措辞与所选事实是否相符；是否引入未知角色、业务值、条件或额外推断。"
            "若不支持或缺证据则拒绝，不宣称业务成立。输出 JSON 数组，每项只有 id、decision、refs、challenge、hypothesis；"
            "decision 只能为 retain_hypothesis 或 reject；refs 和 hypothesis 必须原样引用，challenge 只能抄给定 allowed_challenge。",
            critic)
        accepted,rejected=_review(reviewed,valid)
        stats["rejected"]+=rejected
        if reviewed is None or not isinstance(reviewed,list):
            stats["status"]="partial_provider_failure"
            break
        if cancel_check and cancel_check():
            stats["status"]="cancelled";break
        for p,selected,challenge in accepted:
            d=_draft(p,selected,challenge,fact_index)
            if d["origin_key"] in existing:
                stats["duplicates"]+=1;continue
            drafts.append(d)
            existing.add(d["origin_key"])
            for f,_,_,_ in selected:
                links=f.setdefault("links",[])
                if d["origin_key"] not in links:
                    links.append(d["origin_key"])
            stats["retained"]+=1
        stats["processed_groups"]+=len(batch)
    finished=offset+stats["processed_groups"]
    stats["unprocessed_groups"]=len(groups)-finished
    stats["facts_deferred"]=sum(len(g) for g in groups[finished:])
    stats["next_cursor"]={"fingerprint":fingerprint,"offset":finished} if finished<len(groups) else None
    stats["total_processed_groups"]=finished
    if stats["status"]=="complete" and (stats["unprocessed_groups"] or stats["facts_deferred"]):
        stats["status"]="budget_limited"
    fact_index["unlinked"]=sum(not f.get("links") for f in fact_index.get("facts",[]))
    summary=fact_index.get("link_summary")
    if isinstance(summary,dict):
        summary["unlinked_by_kind"]=dict(sorted(Counter(f.get("kind","unknown") for f in fact_index["facts"] if not f.get("links")).items()))
        relations=summary.setdefault("relations",{})
        coverage=summary.setdefault("candidates_by_coverage",{})
        count=sum(len(d.get("fact_links",[])) for d in drafts if d.get("candidate_origin")=="model_hypothesis")
        relations["model_hypothesis_basis"]=count
        coverage["reference_only"]=sum(d.get("evidence_assessment",{}).get("coverage_kind")=="reference_only" for d in drafts)
    stats["message"] = (
        f"累计处理 {stats['total_processed_groups']}/{stats['eligible_groups']} 个同范围事实组；"
        f"保留 {stats['retained']} 条待核假设，拒绝 {stats['rejected']} 项；"
        f"剩余未处理事实组 {stats['unprocessed_groups']}，相关事实 {stats['facts_deferred']}。"
        "这些数字只表示模型处理进度，不代表业务覆盖率或验收通过。"
    )
    if stats["status"] == "partial_provider_failure":
        stats["message"] += " 模型调用或输出失败，静态草案及此前已保留候选不受影响。"
    elif stats["status"] == "cancelled":
        stats["message"] += " 本次模型处理已取消。"
    return stats

