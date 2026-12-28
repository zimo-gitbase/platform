"""Independently check a saved local ticket acceptance. No app, DB, test script or browser is run."""
import argparse
import hashlib
import json
from pathlib import Path
from pprint import pformat

HERE = Path(__file__).resolve().parent
DEFAULT_SAMPLE = HERE.parents[1] / "docs/crossmodule-consistency/sample"
PHASES = ("sold", "paid", "retry_pending", "settled")
ACTIONS = ("并发购票", "支付票款", "取消并观察回执丢失", "重投退款事件")
PATHS = {"ticket-redelivery": 4, "ticket-overlap": 1, "ticket-paid": 2, "ticket-lost-ack": 3}
ROLE, ADAPTER, PRICE = "票务运营", "walk-tickets", 3600


class Rejected(ValueError):
    """A corrupt or incomplete record is not an acceptance outcome."""


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def same(left, right):
    # JSON's true is not the numeric 1; Python's ordinary == would silently accept it.
    return json.dumps(left, ensure_ascii=False, sort_keys=True, allow_nan=False) == json.dumps(
        right, ensure_ascii=False, sort_keys=True, allow_nan=False)


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), f"{path.name}: duplicate JSON key")
        return obj
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def indexed(rows, key, label):
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), label)
    values = {row[key]: row for row in rows}
    require(len(values) == len(rows), f"{label}: duplicate {key}")
    return values


def sale(step, checkpoint, build):
    label = "concurrent sale"
    raw = indexed(step["requests"], "request_id", label + " / browser")
    server = indexed(checkpoint["requests"], "request_id", label + " / server")
    require(set(server) == set(raw) == {"buy-A", "buy-B"}, label + ": pair mismatch")
    for key, row in server.items():
        client = raw[key]
        require(client["path"] == "/tickets" and client["build"] == build, label + ": endpoint/build")
        require(all(same(client[k], row[k]) for k in ("http", "result", "ticket_id")),
                label + ": browser and server disagree on " + key)
        require(all(type(row[k]) is int for k in ("start_us", "end_us")) and
                0 <= row["start_us"] < row["end_us"], label + ": invalid server interval")
    require(sorted((r["http"], r["result"]) for r in server.values()) == [(201, "accepted"), (409, "sold_out")],
            label + ": need one accepted and one sold out")
    winner = next(r for r in server.values() if r["http"] == 201)
    require(winner["ticket_id"] == "T1", label + ": wrong ticket")
    overlap = min(r["end_us"] for r in server.values()) - max(r["start_us"] for r in server.values())
    require(overlap > 0 and same(step["api"]["overlap_us"], overlap), label + ": no measured overlap")
    require(same(step["api"]["successes"], 1) and
            step["api"]["statuses"] == ",".join(str(server[k]["http"]) for k in sorted(server)),
            label + ": HTTP summary is not tied to the two paired observations")
    return overlap


def observations(steps, length, build):
    """Check the evidence structure, not whether the independent business rule passes."""
    require(isinstance(steps, list) and len(steps) == length, "missing or extra witnessed step")
    prev = None
    overlap = None
    for i, step in enumerate(steps):
        label = f"{build} step {i + 1}: "
        cp, db = step["checkpoint"], step["db"]
        require(step.get("storage") != "unobserved" and cp.get("complete") is True,
                label + "evidence unavailable")
        require(step["action"] == ACTIONS[i] and step["role"] == ROLE, label + "wrong action or role")
        require(cp["phase"] == db["checkpoint"] == PHASES[i] and cp["build"] == build,
                label + "wrong phase or build")
        require(all(view["build"] == build for view in (step["before_ui"], step["ui"], step["reload"])),
                label + "wrong DOM build")
        require(all(view["checkpoint"] == PHASES[i] for view in (step["ui"], step["reload"])),
                label + "wrong visible checkpoint")
        require(all(r["build"] == build for r in step["requests"]), label + "wrong HTTP build")
        if prev is None:
            before = step["before"]
            require(before["checkpoint"] == "open" and same([before["remaining"], before["tickets"],
                    before["paid_cents"], before["refund_count"], before["refund_cents"]], [1, 0, 0, 0, 0]),
                    label + "initial state")
            overlap = sale(step, cp, build)
        else:
            require(same(step["before"], prev["db"]), label + "broken state transition")
            prior = prev["checkpoint"]
            require(same(indexed(prior["requests"], "request_id", label), indexed(cp["requests"], "request_id", label)),
                    label + "sale history changed")
            require(len(step["requests"]) == 1, label + "missing HTTP observation")
            wire = step["requests"][0]
            require((wire["path"], wire["http"], wire["result"]) == (
                    ("/pay", 200, "paid"), ("/cancel", 202, "enqueued"), ("/retry", 202, "redelivered"))[i - 1]
                    and same(step["api"], {k: v for k, v in wire.items() if k != "path"}),
                    label + "HTTP observation and projection disagree")
            require((wire["ticket_id"] == "T1" and same(wire["paid_cents"], PRICE)) if i == 1 else
                    (wire["event_id"] == cp["event_id"] and same(wire["amount_cents"], PRICE)),
                    label + "HTTP response not linked to purchase/outbox")
            for field, identity in (("deliveries", "attempt"), ("refund_entries", "entry_id")):
                old, current = (indexed(c[field], identity, label + field) for c in (prior, cp))
                require(all(k in current and same(row, current[k]) for k, row in old.items()),
                        label + field + " history changed")
        require(same(db["tickets"], 1), label + "ticket row count")
        require(same(db["paid_cents"], PRICE if i else 0), label + "payment ledger")
        event = cp["event_id"]
        require(event == db["event_id"], label + "outbox identity")
        attempts = cp["deliveries"]
        entries = cp["refund_entries"]
        require(isinstance(attempts, list) and isinstance(entries, list), label + "missing evidence")
        require(same(db["deliveries"], len(attempts)) and same(db["refund_count"], len(entries)),
                label + "row counts disagree")
        if i < 2:
            require(not event and not attempts and not entries, label + "premature refund")
        else:
            require(event == "refund-T1" and len(attempts) == i - 1, label + "missing original or retry")
            by_attempt = indexed(attempts, "attempt", label + "attempt")
            require(set(by_attempt) == set(range(1, i)), label + "missing/duplicate delivery attempt")
            for j in range(1, i):
                row = by_attempt[j]
                require(same(row["attempt"], j) and row["event_id"] == event and
                        row["outcome"] == ("lost_ack" if j == 1 else "acknowledged") and
                        same(row["amount_cents"], PRICE), label + "delivery identity, result or amount")
            require(len(entries) >= 1 and (i != 2 or len(entries) == 1), label + "initial refund not witnessed")
        ids = indexed(entries, "entry_id", label + "refund ledger")
        require(all(key not in ("", None) for key in ids), label + "missing ledger key")
        for row in entries:
            require(row["event_id"] == event and same(row["amount_cents"], PRICE),
                    label + "ledger identity or amount")
        total = sum(row["amount_cents"] for row in entries)
        require(same(db["refund_cents"], total), label + "ledger sum mismatch")
        receipt = PRICE if i == 3 else 0
        require(all(same(layer["receipt_cents"], receipt) for layer in (db, step["ui"], step["reload"])),
                label + "immediate/refresh/stored receipt disagree")
        prev = step
    return overlap


def expected_script(code, spec):
    # A known, data-only generator template. Do not eval/exec/import the exported script.
    name = code.lower().replace("-", "_")
    literal = pformat(spec, width=100, sort_dicts=True).replace("\n", "\n    ")
    return ("# platform-discovered-path-v1\nfrom apps.flow_lab.crossmodule.replay import exercise\n\n"
            f"def test_{name}(base_url, order_browser):\n"
            f"    spec = {literal}\n"
            f"    result = exercise(order_browser, base_url, spec, {name!r})\n"
            "    assert not result['differences'], result['summary']\n")


def assess(study, archive, policy):
    """Return compact audit findings or fail closed. Adapter implementation is never imported."""
    try:
        return _assess(study, archive, policy)
    except (KeyError, IndexError, TypeError) as exc:
        raise Rejected(f"missing/malformed evidence: {exc}") from exc


def _assess(study, archive, policy):
    require(study["adapter"] == ADAPTER and archive["format"] == "ticket-acceptance/v1", "unknown adapter/format")
    traces = indexed(study["traces"], "key", "exploration")
    require(set(traces) == set(PATHS), "missing explored checkpoint path")
    for key, length in PATHS.items():
        observations(traces[key]["steps"], length, "observed")
    trace = traces["ticket-redelivery"]
    history = study["comparisons"]["history"]
    cases = indexed([{"action": c["spec"]["action"], "comparison": c} for c in history], "action", "questions")
    require(set(cases) == set(ACTIONS[2:]), "missing comparison of pending or settled stage")
    for number, action in enumerate(ACTIONS[2:]):
        answer = cases[action]["comparison"]
        require(answer["spec"] == {"action": action, "role": ROLE, "left": "reload.receipt_cents",
                                   "right": "db.refund_cents", "outcome": "success"}
                and not answer["support"] and answer["excluded"] == 3, "wrong scope for comparison")
        if number == 0:
            require(not answer["counterexamples"] and len(answer["unknown"]) == 1 and
                    answer["unknown"][0]["key"] == "ticket-lost-ack", "pending treated as confirmed mismatch")
        else:
            counters = answer["counterexamples"]
            require(len(counters) == 1 and not answer["unknown"], "settled comparison was not evidential")
            require(counters[0]["key"] == trace["key"] and counters[0]["left"] == trace["steps"][-1]["reload"]["receipt_cents"]
                    and counters[0]["right"] == trace["steps"][-1]["db"]["refund_cents"], "incorrect settled counterexample")
    decision = archive["decision"]
    approval = decision["decision"]
    rules = [dict(step=n, field=f, expected=v) for n, f, v in policy["rules"]]
    require(decision["id"] == trace["point"] and decision["study_id"] == study["id"] and decision["published_at"],
            "review does not refer to witnessed path")
    require(approval["decision_ref"] == policy["独立判定依据"] and same(approval["path_rules"], rules)
            and approval["resolution"] == policy["冲突处理依据"], "independent decision changed")
    frozen = archive["frozen"]
    snapshot = frozen["snapshot"]
    require(len(snapshot["cases"]) == 1, "not a single frozen case")
    item = snapshot["cases"][0]
    version = frozen["testcase_version"]
    code = frozen["code_version"]
    require(frozen["plan_id"] == decision["plan_id"] and snapshot["journey"] == study["id"]
            and item["testcase_id"] == decision["testcase_id"] == version["testcase_id"] and
            item["artifact_id"] == code["artifact_id"] and item["testcase_version"] == version["version_no"] ==
            code["based_on_testcase_version"] and code["version_no"] == item["code_version"] and
            item["language"] == "py" and not item["blocked_reason"], "frozen version identity")
    require(len(item["requirement_refs"]) == 1 and item["requirement_refs"][0]["version"] ==
            decision["requirement_version"] and item["requirement_refs"][0]["id"] == decision["requirement_id"], "requirement version")
    spec = version["test_data"]["reviewed_check"]
    expected = {"mode": "journey", "adapter": ADAPTER, "version": study["version"],
                "scenario": trace["key"], "role": ROLE, "actions": list(ACTIONS),
                "decision_ref": policy["独立判定依据"], "rules": rules}
    require(same(expected, spec) and version["test_data"]["behavior_review_id"] == decision["id"],
            "frozen test was not the reviewed test")
    require(code["content"] == expected_script(item["code"], spec), "frozen script changed")
    audit = {}
    ids = set()
    for key, build, status in (("failure_run", "observed", "failed"), ("corrected_run", "corrected", "passed")):
        run = archive[key]
        require(same([run["total"], run["passed"], run["failed"], run["skipped"]], [1, int(status == "passed"),
                int(status == "failed"), 0]) and len(run["details"]) == 1, build + ": execution counts")
        detail = run["details"][0]
        result = detail["flow"]
        require(detail["testcase_id"] == item["testcase_id"] and detail["code"] == item["code"] and
                detail["status"] == status and result["build"] == "lab://" + build and
                all(same(result[k], v) for k, v in expected.items()), build + ": replay identity")
        ids.add((run["run_id"], detail["result_id"]))
        overlap = observations(result["steps"], 4, build)
        differences = []
        for rule in rules:
            group, attr = rule["field"].split(".")
            actual = result["steps"][rule["step"] - 1][group][attr]
            if not same(actual, rule["expected"]):
                differences.append({**rule, "actual": actual, "missing": False})
        require(same(differences, result["differences"]) and bool(differences) == (status == "failed"),
                build + ": independent outcome disagrees")
        last = result["steps"][-1]["db"]
        require((last["refund_count"], last["refund_cents"]) == ((2, 7200) if build == "observed" else (1, 3600)),
                build + ": missing expected ledger counterexample/control")
        if status == "failed":
            bug = detail["defect"]
            require(bug["created"] is True and bug["id"] > 0 and len(differences) == 2,
                    "failed run missing a linked defect")
        else:
            require(not detail.get("defect"), "passing result linked a new defect")
        audit[build] = {"overlap_us": overlap, "entries": last["refund_count"], "refund_cents": last["refund_cents"],
                        "receipt_cents": last["receipt_cents"], "differences": len(differences)}
    require(len({r for r, _ in ids}) == len({d for _, d in ids}) == 2, "replays reused the same run/result")
    require(archive["page_errors"] == [] and same(archive["formal"], {"total": 2, "passed": 1, "failed": 1,
            "skipped": 0, "pass_rate": 0.5}) and same(archive["defects"], 1), "report counts or browser errors")
    partial = indexed(archive["incomplete"], "key", "incomplete controls")
    require(set(partial) == {"no-ledger", "cut-window"}, "missing an incomplete control")
    for control in partial.values():
        row = control["consistency"]
        require(row["status"] == "insufficient" and row["reasons"] and row["duplicate_refund"] is None
                and row["refund_count"] is None and row["refund_cents"] is None and not control["case_id"]
                and not control["plan_id"], "incomplete evidence incorrectly treated as known")
    require(same(archive["after_import"], {"executions": archive["formal"], "defects": archive["defects"]}),
            "non-executable imports changed the formal report")
    return audit


def check_partial(study, partial):
    # The negative controls must be visibly derived from this capture, not invented results.
    rows = indexed(partial["traces"], "key", "partial input")
    require(set(rows) == {"no-ledger", "cut-window"}, "missing partial inputs")
    source = indexed(study["traces"], "key", "study")["ticket-redelivery"]["steps"][-1]
    for key, trace in rows.items():
        require(len(trace["steps"]) == 1, "negative controls require one partial observation")
        step = trace["steps"][0]
        require(all(same(step[k], source[k]) for k in ("role", "action", "ui", "reload", "api", "requests"))
                and step["checkpoint"] == {"complete": False, "reason": trace["title"]},
                "partial inputs are not a faithful projection of the raw step")
        if key == "no-ledger":
            require(step.get("storage") == "unobserved" and "before" not in step and "db" not in step,
                    "missing storage was replaced with invented values")
        else:
            require(same(step["before"], source["before"]) and same(step["db"], source["db"]),
                    "truncated window should not change independently observed storage")


def source_fingerprint():
    """Optional check against *this checkout*. Historical records can also be examined alone."""
    lab = HERE.parents[1] / "backend/apps/flow_lab"
    paths = sorted((lab / "crossmodule").glob("*.py")) + [lab / "exploration/checks.py", lab / "oracle.py", lab / "probe.py"]
    fingerprint = hashlib.sha256()
    for path in paths:
        fingerprint.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return fingerprint.hexdigest()[:16]


def verify(folder, check_source=False):
    study = read(folder / "study.json")
    if check_source:
        require(study["version"] == source_fingerprint(), "current checkout differs from captured adapter")
    check_partial(study, read(folder / "partial-input.json"))
    return assess(study, read(folder / "acceptance.json"), read(HERE / "decision.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=DEFAULT_SAMPLE)
    parser.add_argument("--check-source", action="store_true", help="also match adapter fingerprint to this checkout")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.folder, args.check_source), ensure_ascii=False, indent=2))
    except (Rejected, ValueError, OSError) as exc:
        parser.exit(1, f"证据不足或不一致，不能验收：{exc}\n")
