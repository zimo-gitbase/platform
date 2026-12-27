"""Freeze only a witnessed path and separately supplied business decisions."""
import hashlib
import json
from pathlib import Path
from pprint import pformat

from . import browser
from .. import oracle, probe, analysis

MARKER = "# platform-discovered-path-v1"
TARGETS = {"lab://observed":False, "lab://corrected":True}
LAYERS = {"ui":"页面", "api":"响应", "db":"数据库", "log":"事件", "reload":"刷新后"}
NAMES = {"state":"状态","view":"页面名","http":"HTTP","event":"事件名","text":"文本",
         "available":"可借数量","returns":"归还次数", **analysis.NAMES}


def version(adapter):
    if adapter not in browser.ADAPTERS:
        raise ValueError("未注册的探索适配器")
    source = browser.library if adapter == "walk-library" else probe.shop
    files = [Path(__file__), Path(browser.__file__), Path(source.__file__), Path(oracle.__file__), Path(probe.__file__)]
    return hashlib.sha256(b"".join(file.read_bytes() for file in files)).hexdigest()[:16]


def trace_for(point):
    if not point.study_id or point.study.adapter not in browser.ADAPTERS:
        return None
    return next(t for t in point.study.traces if f"flow-{point.study_id}-{t['key']}" == point.scenario_key)


def choices(trace):
    return [{"step":i, "field":layer+"."+key, "numeric":type(value) is int,
             "label":f"第 {i} 步 · {label} · {NAMES.get(key,key)}"}
            for i, step in enumerate(trace["steps"],1) for layer,label in LAYERS.items()
            for key,value in step.get(layer,{}).items() if type(value) in (str,int)]


def validate(trace, rules):
    if not isinstance(rules,list) or not 1 <= len(rules) <= 24:
        raise ValueError("请填写 1 到 24 条独立业务断言")
    fields = {(c["step"],c["field"]):c["numeric"] for c in choices(trace)}
    seen = set()
    for rule in rules:
        if not isinstance(rule,dict) or set(rule) != {"step","field","expected"}:
            raise ValueError("请填写步骤、观测字段和预期")
        i, field, value = rule["step"], rule["field"], rule["expected"]
        if type(i) is not int or type(field) is not str or (i,field) not in fields or (i,field) in seen:
            raise ValueError("步骤或字段不存在，或重复填写了同一条断言")
        seen.add((i,field))
        if fields[i,field]:
            if type(value) is not int or abs(value)>9007199254740991 or field=="api.http" and not 100<=value<=599:
                raise ValueError("请填写有效的整数预期")
        elif not isinstance(value,str) or not value.strip() or len(value)>120:
            raise ValueError("文本预期需为 1 到 120 字")
    if not any(i == len(trace["steps"]) for i,_ in seen):
        raise ValueError("请为路径最后一步填写验收断言")


def make(point, trace):
    adapter = point.study.adapter
    if point.study.fingerprint != version(adapter):
        raise ValueError("采集适配器已变更，请重新探索")
    rules = point.decision.get("path_rules")
    validate(trace,rules)
    return {"mode":"journey","adapter":adapter,"version":point.study.fingerprint,"scenario":trace["key"],
            "role":trace["steps"][0]["role"],"actions":[s["action"] for s in trace["steps"]],
            "decision_ref":point.decision["decision_ref"],"rules":rules}


def case_steps(check):
    rows = []
    for i, action in enumerate(check["actions"],1):
        values = [f"{r['field']} = {r['expected']}" for r in check["rules"] if r["step"] == i]
        rows.append({"action":action,"expected":"，".join(values) or "记录自此步骤起的状态变化"})
    return rows


def render(code, check):
    name = code.lower().replace("-","_")
    literal = pformat(check, width=100, sort_dicts=False).replace("\n","\n    ")
    return (MARKER + "\nfrom apps.flow_lab.exploration.checks import exercise\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {literal}\n"
            f"    result = exercise(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def exercise(browser_instance, target, spec, name):
    import pytest
    if target not in TARGETS or spec["version"] != version(spec["adapter"]):
        pytest.skip("未选登记版本或适配器已变化，请重新核对")
    try:
        steps = browser.replay(browser_instance, spec["adapter"], spec["role"], spec["actions"], TARGETS[target])
    except browser.NotReproducible as exc:
        pytest.skip(str(exc))
    differences = oracle.compare(steps,spec["rules"])
    result = {**spec, "build":target, "steps":steps, "differences":differences,
              "summary":"\n".join(oracle.describe(d) for d in differences)}
    Path(name + ".flow.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
    return result
