"""Typed outcome evidence shared by discovery, cross-referencing and review.

Only transport observations can be measured automatically here. Source guards
describe expectations; neither matching HTTP codes nor response names execute
a source branch or verify a side effect.
"""

def response_status(row):
    """Reject a status saved on a blocked/failed/non-HTTP request."""
    value = row.get("status", row.get("http_status"))
    if type(value) is not int or not 100 <= value <= 599:
        return None
    if row.get("same_origin") is False:
        return None
    outcome = row.get("outcome")
    if outcome not in (None, "", "response", "http_error"):
        return None
    if outcome and ((value >= 400) != (outcome == "http_error")):
        return None
    return value


def public_keys(value):
    if not isinstance(value, list):
        return [], False
    valid = all(isinstance(k, str) and len(k) <= 100 for k in value)
    return list(dict.fromkeys(k[:100] for k in value if isinstance(k, str)))[:40], valid and len(value) <= 40


def network_outcome(row, ordinal):
    """Safe, request-level transport metadata. Never keep request/response values."""
    status = response_status(row)
    actual = row.get("status")
    outcome = ("http_error" if status >= 400 else "response") if status else (
        "transport_failure" if row.get("outcome") == "transport_failure" or row.get("error") else "unknown")
    capture = row.get("body_capture")
    if capture not in ("keys_only", "not_json", "unavailable", "no_response"):
        capture = "unspecified"
    result = dict(request_ordinal=ordinal, request_id=str(row["request_id"])[:100] if row.get("request_id") else "",
                  action_id=str(row["action_id"])[:100] if row.get("action_id") else "",
                  http_status=status, outcome=outcome, body_capture=capture,
                  business_verified=False, rule_verified=False,
                  actual_outcome_type="http_response" if status else outcome)
    if row.get("same_origin") is False:
        result["same_origin"] = False
    if status:
        # No response-body names when decoding explicitly failed or didn't happen.
        if capture in ("keys_only", "unspecified") and isinstance(row.get("response_keys"), list):
            names, _ = public_keys(row["response_keys"])
            result["response_keys"] = names
    for field in ("query_keys", "body_keys"):
        if isinstance(row.get(field), list):
            names, lossless = public_keys(row[field])
            result[field] = names
            if field == "query_keys":
                complete = row.get("query_keys_complete")
                result["query_keys_complete"] = (complete and lossless) if isinstance(complete, bool) else None
    if actual is not None and status is None and type(actual) is int and 100 <= actual <= 599:
        result["scope_issue"] = "status_not_supported_by_transport_record"
    for name in ("deployment_source_id", "deployment_commit", "source_commit"):
        if row.get(name):
            result[name] = row[name]
    return result


def applicable_contracts(fact, specs):
    """Do not silently compare a deployed revision against a different one."""
    if fact.get("scope") == "source":
        source, rev = fact.get("source_id"), fact.get("source_version")
    else:
        source = fact.get("deployment_source_id")
        rev = fact.get("deployment_commit") or fact.get("source_commit")
    if source is not None and rev:
        same = [s for s in specs if s.get("source_id") == source]
        if same:
            return [s for s in same if s.get("source_version") == rev or s.get("commit") == rev]
    if rev and fact.get("scope") != "source" and source is None:
        matched = [s for s in specs if s.get("commit") == rev or s.get("source_version") == rev]
        if matched:
            return matched
        if all(s.get("commit") for s in specs):
            return []
    return specs


def contract_checks(observed, specs):
    """Compare one status and request to all applicable contract alternatives.

    A missing parameter only contradicts a contract if both the request key
    capture and the applicable contract parameter set are known to be complete.
    """
    if not specs:
        return []
    applied = applicable_contracts(observed, specs)
    status = observed.get("http_status")
    if status is None:
        return []
    if not applied:
        return [("scenario_gap", "contract_version", "方法与路径相同，但证据的来源版本与契约不一致，不作矛盾判定", specs)]
    findings = []
    decisions = set()
    for spec in applied:
        allowed = {str(s).upper() for s in spec.get("responses", [])}
        decisions.add(None if not allowed else not allowed.isdisjoint({"DEFAULT", str(status), str(status)[0] + "XX"}))
    if decisions == {False}:
        prefix = "实测 HTTP" if observed.get("scope") != "source" else "源码预期 HTTP"
        findings.append(("contradiction", "response_contract", f"{prefix} {status} 未在所比契约声明；需核对适用版本与错误约定", applied))
    elif False in decisions and len(decisions) > 1:
        findings.append(("scenario_gap", "contract_alternatives", f"不同契约对 HTTP {status} 的声明不一致或不完整，适用版本待核对", applied))
    if not (200 <= status < 300 and isinstance(observed.get("query_keys"), list)):
        return findings
    keys = {k.removesuffix("[redacted]") for k in observed["query_keys"] if isinstance(k, str)}
    required = [{k for k in s.get("required_query", []) if isinstance(k, str)} for s in applied]
    common = set.intersection(*required) - keys
    disputed = set.union(*required) - keys - common
    if disputed:
        findings.append(("scenario_gap", "contract_alternatives", "不同契约对必填查询参数 " + "、".join(sorted(disputed)) + " 的要求不一致", applied))
    if common:
        fields = "、".join(sorted(common))
        if not all(s.get("query_contract_complete", True) for s in applied):
            findings.append(("scenario_gap", "query_contract_partial", f"契约含未解析的参数引用，无法确认 {fields} 在此操作是否必填", applied))
        elif observed.get("query_keys_complete") is True:
            findings.append(("contradiction", "required_query", f"成功响应的完整请求键清单缺少契约必填查询参数 {fields}，需核实部署或代理补全", applied))
        elif observed.get("query_keys_complete") is False or len(observed["query_keys"]) < 20:
            findings.append(("scenario_gap", "query_capture_partial", f"采集的查询键未见 {fields}，但键清单完整性未证实，不能判定违反契约", applied))
    return findings


def expected_rule_outcome(rule):
    """Source-level proposition. Trigger and actual execution are unresolved."""
    typ = rule.get("kind")
    outcome = {"type": "unknown"}
    if typ == "guard" and type(rule.get("http_status")) is int:
        outcome = {"type": "http_status", "value": rule["http_status"]}
        if rule.get("message_field") and rule.get("message"):
            outcome["source_message"] = {"field": rule["message_field"], "value": rule["message"]}
    if typ == "state":
        outcome = {"type": "response_field_value", "field": rule.get("field"), "value": rule.get("value")}
    return dict(trigger_expression=rule.get("condition") or "", outcome=outcome, scope="source",
                trigger_execution="unknown", result_verification="unknown", business_verified=False)
