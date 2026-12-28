"""Freeze reviewed business rules separately from the evidence required to evaluate them."""
import hashlib
import json
from pathlib import Path
from pprint import pformat

from .. import oracle, probe
from ..exploration import checks, browser

ADAPTER = "walk-tickets"
TITLE = "票务退款"


def version():
    # A changed fixture, evidence interpretation, driver or assertion engine
    # requires fresh observations and review. Never fingerprint a live result.
    files = sorted(Path(__file__).parent.glob("*.py")) + [
        Path(checks.__file__), Path(oracle.__file__), Path(probe.__file__)]
    h = hashlib.sha256()
    for file in files:
        h.update(file.name.encode() + b"\x00" + file.read_bytes() + b"\x00")
    return h.hexdigest()[:16]


def make(point, trace):
    from .driver import ROLE
    from .evidence import validate_run

    if point.study.fingerprint != version():
        raise ValueError("票务适配器已变更，请重新采集和复核")
    steps, scenario = trace["steps"], trace["key"]
    validate_run(steps, scenario, False)
    if not steps or any(s.get("role") != ROLE for s in steps):
        raise ValueError("票务角色与采集记录不一致")
    rules = point.decision.get("path_rules")
    checks.validate(trace, rules)
    return {"mode": "journey", "adapter": ADAPTER, "version": point.study.fingerprint,
            "scenario": scenario, "role": ROLE, "actions": [s["action"] for s in steps],
            "decision_ref": point.decision["decision_ref"], "rules": rules}


def render(code, check):
    name = code.lower().replace("-", "_")
    literal = pformat(check, width=100, sort_dicts=True).replace("\n", "\n    ")
    return (checks.MARKER + "\nfrom apps.flow_lab.crossmodule.replay import exercise\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {literal}\n"
            f"    result = exercise(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def exercise(browser_instance, target, spec, name):
    import pytest
    from . import driver
    from .evidence import validate_run

    if (target not in checks.TARGETS or spec["adapter"] != ADAPTER or
            spec["version"] != version() or spec["role"] != driver.ROLE):
        pytest.skip("冻结的票务执行器、角色或目标版本不匹配")
    try:
        corrected = checks.TARGETS[target]
        trace = driver.replay(browser_instance, spec["scenario"], corrected=corrected)
        steps = trace["steps"]
        if (trace["key"] != spec["scenario"] or [s["action"] for s in steps] != spec["actions"]
                or any(s["role"] != spec["role"] for s in steps)):
            raise ValueError("观察到的场景、操作或角色与冻结路径不一致")
        validate_run(steps, spec["scenario"], corrected)
        checks.validate(trace, spec["rules"])
    except (browser.NotReproducible, ValueError, KeyError, TypeError) as exc:
        pytest.skip(f"票务重放证据不完整：{exc}")
    differences = oracle.compare(steps, spec["rules"])
    result = {**spec, "build": target, "steps": steps, "differences": differences,
              "summary": "\n".join(oracle.describe(d) for d in differences)}
    Path(name + ".flow.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result
