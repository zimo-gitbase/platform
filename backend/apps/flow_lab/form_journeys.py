"""Dispatcher for frozen button journeys and multi-page form journeys.

Keep the original adapter code and its fingerprint stable for existing plans.
"""
import hashlib
import json
from pathlib import Path
from pprint import pformat

from . import oracle, probe
from .exploration import browser, checks
from .forms import driver, museum

ADAPTERS = {**{k:v[0] for k,v in browser.ADAPTERS.items()}, driver.ADAPTER: driver.TITLE}


def version(adapter):
    if adapter != driver.ADAPTER:
        return checks.version(adapter)
    files = [__file__, driver.__file__, museum.__file__, checks.__file__, oracle.__file__, probe.__file__]
    return hashlib.sha256(b"".join(Path(f).read_bytes() for f in files)).hexdigest()[:16]


def trace_for(point):
    if not point.study_id or point.study.adapter not in ADAPTERS:
        return None
    trace = next((t for t in point.study.traces if f"flow-{point.study_id}-{t['key']}"==point.scenario_key),None)
    if not trace:
        raise ValueError("复核记录缺少对应路径")
    return trace


def make(point, trace):
    if point.study.adapter != driver.ADAPTER:
        return checks.make(point, trace)
    if version(driver.ADAPTER)!=point.study.fingerprint:
        raise ValueError("表单适配器已变更，请重新采集")
    rules = point.decision.get("path_rules")
    checks.validate(trace, rules)
    return {"mode":"journey","adapter":driver.ADAPTER,"version":point.study.fingerprint,
            "scenario":trace["key"], "role":driver.ROLE, "inputs":trace["steps"][0]["inputs"],
            "choice":trace["choice"], "actions":[s["action"] for s in trace["steps"]],
            "decision_ref":point.decision["decision_ref"],"rules":rules}


def render(code, check):
    if check.get("adapter")!=driver.ADAPTER:
        return checks.render(code, check)
    name = code.lower().replace("-","_")
    literal = pformat(check, width=100, sort_dicts=False).replace("\n","\n    ")
    return (checks.MARKER + "\nfrom apps.flow_lab.journeys import exercise_form\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {literal}\n"
            f"    result = exercise_form(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def valid_form(data):
    steps = data["steps"]
    choice = data.get("choice")
    if len(steps)!=2 or type(choice) is not int or data.get("role")!=driver.ROLE:
        return False
    options = steps[0].get("next_controls")
    if (not isinstance(options,list) or not 0 <= choice < len(options)
            or options[choice]!=steps[1].get("action") or options!=steps[1].get("controls")
            or not data.get("inputs") or data["inputs"]!=steps[0].get("inputs")
            or steps[0]["db"]!=steps[1]["before"] or steps[0]["ui"]!=steps[1].get("before_ui")):
        return False
    if any(not isinstance(layer,dict) or type(layer.get("人数")) is not int for layer in (
            data["inputs"], steps[0]["ui"], steps[0]["api"], steps[1]["ui"],
            steps[1]["api"], steps[1]["db"], steps[1].get("reload",{}))):
        return False
    for i, step in enumerate(steps):
        route = "/preview" if i==0 else ("/confirm" if choice==0 else "/cancel")
        if step["requests"] != [{"path":route, **step["api"]}]:
            return False
    return True


def exercise_form(browser_instance, target, spec, name):
    import pytest
    if (target not in checks.TARGETS or spec["adapter"]!=driver.ADAPTER
            or spec["version"]!=version(driver.ADAPTER)):
        pytest.skip("未选登记版本或表单适配器已变化")
    try:
        trace = driver.drive(browser_instance,spec["inputs"],spec["choice"],
                             corrected=checks.TARGETS[target],expected=spec["actions"])
    except browser.NotReproducible as exc:
        pytest.skip(str(exc))
    differences = oracle.compare(trace["steps"],spec["rules"])
    result = {**spec, "build":target,"steps":trace["steps"],"differences":differences,
              "summary":"\n".join(oracle.describe(d) for d in differences)}
    Path(name+".flow.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
    return result
