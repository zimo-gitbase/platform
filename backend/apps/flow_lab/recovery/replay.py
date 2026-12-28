"""Freeze the independently approved schedule and replay only against registered local builds."""
import hashlib
import json
from pathlib import Path
from pprint import pformat

from .. import oracle, probe
from ..exploration import checks, browser
from . import driver, settlement

ADAPTER = driver.ADAPTER
TITLE = driver.TITLE


def version():
    files = [__file__, driver.__file__, settlement.__file__, checks.__file__, oracle.__file__, probe.__file__]
    return hashlib.sha256(b"".join(Path(f).read_bytes() for f in files)).hexdigest()[:16]


def make(point, trace):
    if version()!=point.study.fingerprint:
        raise ValueError("补偿适配器已变化，请重新采集")
    if not driver.valid_evidence(trace["key"],trace["steps"]):
        raise ValueError("恢复路径缺少连续证据")
    rules = point.decision.get("path_rules")
    checks.validate(trace,rules)
    return {"mode":"journey","adapter":driver.ADAPTER,"version":point.study.fingerprint,
            "scenario":trace["key"],"role":driver.ROLE,"actions":[s["action"] for s in trace["steps"]],
            "decision_ref":point.decision["decision_ref"],"rules":rules}


def render(code, check):
    name = code.lower().replace("-","_")
    literal = pformat(check, width=100, sort_dicts=True).replace("\n","\n    ")
    return (checks.MARKER + "\nfrom apps.flow_lab.recovery.replay import exercise_recovery\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {literal}\n"
            f"    result = exercise_recovery(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def exercise_recovery(instance, target, spec, name):
    import pytest
    if (target not in checks.TARGETS or spec["adapter"]!=driver.ADAPTER
            or spec["version"]!=version() or spec["scenario"] not in driver.SCHEDULES):
        pytest.skip("版本或路径未登记，需重新核对")
    try:
        trace = driver.drive(instance,spec["scenario"],corrected=checks.TARGETS[target])
    except browser.NotReproducible as exc:
        pytest.skip(str(exc))
    if [s["action"] for s in trace["steps"]]!=spec["actions"]:
        pytest.skip("无法还原已复核的故障时序")
    differences = oracle.compare(trace["steps"],spec["rules"])
    result = {**spec,"build":target,"steps":trace["steps"],"differences":differences,
              "summary":"\n".join(oracle.describe(d) for d in differences)}
    Path(name+".flow.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
    return result
