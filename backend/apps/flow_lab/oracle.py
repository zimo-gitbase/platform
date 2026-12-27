"""Evaluate reviewer-supplied assertions and report differences with their step and layer."""
import json
from pathlib import Path

from . import probe
from .analysis import FIELD_TYPES, fields, title

MARKER = "# platform-reviewed-flow-v1"


def validate(trace, rules):
    if not isinstance(rules,list) or not 1 <= len(rules) <= 48:
        raise ValueError("每个流程需要 1 到 48 项独立业务断言")
    unique = set()
    for rule in rules:
        if not isinstance(rule,dict) or set(rule) != {"step","field","expected"}:
            raise ValueError("断言需要 step、field、expected")
        step, field, value = rule["step"], rule["field"], rule["expected"]
        if type(step) is not int or not 1 <= step <= len(trace["steps"]):
            raise ValueError("步骤编号无效")
        if not isinstance(field,str) or field not in fields(trace["steps"][step-1]):
            raise ValueError("该步骤不存在此观测字段")
        if (step,field) in unique:
            raise ValueError("同一步骤的字段不能重复断言")
        unique.add((step,field))
        if (type(value) is not FIELD_TYPES[field] or len(str(value)) > 120
                or isinstance(value,str) and not value.strip()
                or isinstance(value,int) and abs(value)>9007199254740991):
            raise ValueError(f"第 {step} 步 {field} 的预期类型或取值无效")
        if field == "api.http" and not 100 <= value <= 599:
            raise ValueError("HTTP 状态码应为 100 至 599")


def compare(steps, rules):
    differences = []
    for rule in rules:
        index, field, expected = rule["step"], rule["field"], rule["expected"]
        group, name = field.split(".")
        observation = steps[index-1][group]
        actual = observation.get(name)
        if name not in observation or type(actual) != type(expected) or actual != expected:
            differences.append({**rule,"actual":actual,"missing":name not in observation})
    return differences


def describe(diff):
    actual = "字段缺失" if diff["missing"] else str(diff["actual"])
    return f"第 {diff['step']} 步 {diff['field']} 预期 {diff['expected']}，实际 {actual}"


def make_check(trace, decision):
    validate(trace, decision["rules"])
    return {"mode":"flow", "adapter":"orders", "version":probe.version(), "scenario":trace["key"],
            "decision_ref":decision["decision_ref"], "rules":decision["rules"],
            "actions":[{k:row[k] for k in ("action","role","outage")} for row in trace["steps"]]}


def case_steps(check):
    rows = []
    for i, action in enumerate(check["actions"], 1):
        expectations = [f"{r['field']} = {r['expected']}" for r in check["rules"] if r["step"] == i]
        rows.append({"action":title(action), "expected":"，".join(expectations) or "仅采集观察，未设置判定"})
    return rows


def render(code, check):
    import pprint
    name = code.lower().replace("-", "_")
    return (MARKER + "\nfrom apps.flow_lab.oracle import exercise\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {pprint.pformat(check, width=94, sort_dicts=False).replace(chr(10),chr(10)+'    ')}\n"
            f"    result = exercise(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def exercise(browser, target, spec, name):
    import pytest
    builds = {"order://"+b:b for b in probe.shop.BUILDS}
    if target not in builds:
        pytest.skip("请选择隔离订单版本 order://reference 或已登记的样例版本")
    if spec["version"] != probe.version():
        pytest.skip("样例或执行器已变化，需重新采集和复核")
    steps = probe.record(browser, builds[target], spec["actions"])
    differences = compare(steps, spec["rules"])
    result = {"scenario":spec["scenario"], "version":spec["version"], "build":builds[target],
              "decision_ref":spec["decision_ref"], "steps":steps, "rules":spec["rules"],
              "differences":differences, "summary":"\n".join(describe(d) for d in differences)}
    Path(name+".flow.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
