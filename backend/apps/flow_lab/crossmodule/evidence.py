"""Data-only checkpoint evidence. Correlation is not an independently approved oracle.

The request intervals come from one persisted server clock. Refund attempts and ledger
entries are separate append-only observations, joined by event ID, not by amount alone.
No URL, replay directive, expression or expected business value is accepted here.
"""
import re

SAFE_INT = 2**53 - 1
MAX_ROWS = 32
PHASES = ("sold", "paid", "retry_pending", "settled")
ACTIONS = ("并发购票", "支付票款", "取消并观察回执丢失", "重投退款事件")
DEPTH = {"ticket-overlap": 1, "ticket-paid": 2, "ticket-lost-ack": 3, "ticket-redelivery": 4}
BUILDS = ("observed", "corrected")
PATHS = ("/tickets", "/pay", "/cancel", "/retry")
SERVER = {"request_id", "start_us", "end_us", "http", "result", "ticket_id"}
DELIVERY = {"attempt", "event_id", "outcome", "amount_cents"}
ENTRY = {"entry_id", "event_id", "amount_cents"}
WIRE = (
    {"path", "http", "build", "request_id", "result", "ticket_id"},
    {"path", "http", "build", "result", "ticket_id", "paid_cents"},
    {"path", "http", "build", "result", "event_id", "amount_cents"},
    {"path", "http", "build", "result", "event_id", "amount_cents"},
)
CHECKPOINT = {"complete", "reason", "build", "phase", "event_id", "requests", "deliveries", "refund_entries"}
DB_COUNTS = ("remaining", "tickets", "paid_cents", "refund_count", "refund_cents", "receipt_cents", "deliveries")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def integer(value, low=0, high=SAFE_INT):
    return type(value) is int and low <= value <= high


def identifier(s, empty=False):
    return type(s) is str and bool((empty and s == "") or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", s))


def _text(s):
    return type(s) is str and 1 <= len(s.strip()) <= 120 and all(c.isprintable() for c in s)


def _rows(rows):
    require(type(rows) is list and len(rows) <= MAX_ROWS, "证据记录必须是有界数组")


def _record(row, keys):
    require(type(row) is dict and set(row) == keys, "证据记录缺字段或含未登记字段")
    for key, value in row.items():
        if key in ("amount_cents", "paid_cents", "start_us", "end_us"):
            valid = integer(value)
        elif key == "attempt":
            valid = integer(value, 1)
        elif key == "http":
            valid = integer(value, 100, 599)
        elif key == "entry_id":
            valid = integer(value, 1) or identifier(value)
        elif key == "build":
            valid = value in BUILDS
        elif key == "path":
            valid = value in PATHS
        else:
            valid = identifier(value, empty=(key == "ticket_id"))
        require(valid, f"{key} 的证据值无效")


def validate_shape(step):
    """Reject unregistered structures at the import boundary; never execute imported rows.

    An incomplete checkpoint may leave sources absent instead of inventing empty rows.
    Well-formed but mutually inconsistent observations remain available for investigation.
    """
    cp = step.get("checkpoint")
    require(type(cp) is dict and set(cp) <= CHECKPOINT and type(cp.get("complete")) is bool,
            "检查点需要 complete 布尔值，只接受脱敏观察字段")
    if not cp["complete"] or "reason" in cp:
        require(_text(cp.get("reason")) and not any(c in cp["reason"] for c in ("<", ">", "://")),
                "未完成的检查点需要简短的纯文本原因")
    if cp["complete"]:
        require(CHECKPOINT - {"reason"} <= set(cp), "检查点缺少构建、阶段、事件或独立记录")
    if "phase" in cp:
        require(cp["phase"] in PHASES, "检查点阶段无效")
    if "build" in cp:
        require(cp["build"] in BUILDS, "检查点构建无效")
    if "event_id" in cp:
        require(identifier(cp["event_id"], empty=True), "检查点事件标识无效")
    for key, keys in (("requests", SERVER), ("deliveries", DELIVERY), ("refund_entries", ENTRY)):
        if key in cp:
            _rows(cp[key])
            for row in cp[key]:
                _record(row, keys)
    if "requests" in step:
        _rows(step["requests"])
        for row in step["requests"]:
            require(type(row) is dict and row.get("path") in PATHS, "只接受已登记端点的脱敏响应记录")
            _record(row, WIRE[PATHS.index(row["path"])])


def _by(rows, key):
    index = {r[key]: r for r in rows}
    require(len(index) == len(rows), f"{key} 不唯一，无法关联独立记录")
    return index


def _typed_equal(a, b):
    return type(a) is type(b) and a == b


def _project(row, names):
    return {k: row[k] for k in names}


def _ledger(cp, db):
    rows, journal = cp["refund_entries"], cp["deliveries"]
    event = cp["event_id"]
    _by(rows, "entry_id")
    attempts = _by(journal, "attempt")
    require(set(attempts) == set(range(1, len(journal)+1)), "事件投递尝试编号缺失或不连续")
    require(all(r["event_id"] == event for r in rows+journal), "回执事件与投递记录或退款流水未按同一事件关联")
    require(_typed_equal(db.get("event_id"), event), "持久化队列与检查点事件标识不一致")
    require((len(rows), sum(r["amount_cents"] for r in rows), len(journal)) ==
            (db["refund_count"], db["refund_cents"], db["deliveries"]), "独立流水或事件明细与读库汇总不一致")
    return attempts


def _pair(cp, responses):
    by_server = _by(cp["requests"], "request_id")
    require(len(by_server) == 2, "未观察到两条可区分的服务端购票记录")
    durable = list(by_server.values())
    require(all(r["end_us"] > r["start_us"] for r in durable), "服务端请求区间缺失或无效")
    overlap = min(r["end_us"] for r in durable) - max(r["start_us"] for r in durable)
    require(overlap > 0, "服务端处理区间未重叠，不能从客户端同时点击推出并发")
    if responses is not None:
        by_client = _by(responses, "request_id")
        require(set(by_client) == set(by_server), "浏览器与服务端的购票请求标识未逐一对应")
        for key, server in by_server.items():
            names = ("http", "result", "ticket_id")
            require(_project(server, names) == _project(by_client[key], names),
                    "同一请求标识的响应码、结果或票号与服务端记录不符")
    return by_server, overlap


def _step(step, build=None):
    require(type(step) is dict, "检查点步骤无效")
    validate_shape(step)
    cp = step["checkpoint"]
    require(cp["complete"], cp.get("reason", "检查点未完成"))
    require(step.get("storage") != "unobserved", "未观测持久化数据，不能推断没有退款")
    require(build is None or cp["build"] == build, "实际观察构建与登记目标不符")
    phase, build = cp["phase"], cp["build"]
    level = PHASES.index(phase)
    for source in ("api", "before_ui", "ui", "reload", "db", "before"):
        require(type(step.get(source)) is dict, f"缺少 {source} 来源")
    db = step["db"]
    require(all(integer(db.get(k), -SAFE_INT) for k in DB_COUNTS)
            and _text(db.get("state")) and db.get("checkpoint") == phase, "持久化检查点字段不完整")
    require(all(integer(step["before"].get(k), -SAFE_INT) for k in DB_COUNTS)
            and _text(step["before"].get("state")), "前置持久化快照不完整")
    for source in ("before_ui", "ui", "reload"):
        data = step[source]
        require(data.get("build") == build and _text(data.get("state")) and _text(data.get("view"))
                and _text(data.get("checkpoint")) and _text(data.get("text"))
                and integer(data.get("receipt_cents"), -SAFE_INT) and integer(data.get("paid_cents"), -SAFE_INT),
                f"{source} 缺少可见构建、页面或金额证据")
    responses = step.get("requests")
    require(type(responses) is list and len(responses) == (2 if level == 0 else 1)
            and all(r["path"] == PATHS[level] and r["build"] == build for r in responses),
            "浏览器实际响应不齐或端点、构建不匹配")
    by_server, overlap = _pair(cp, responses if level == 0 else None)
    api = step["api"]
    if level == 0:
        ordered = [by_server[k] for k in sorted(by_server)]
        require(api.get("statuses") == ",".join(str(r["http"]) for r in ordered)
                and _typed_equal(api.get("successes"), sum(200 <= r["http"] < 300 for r in ordered))
                and _typed_equal(api.get("overlap_us"), overlap), "购票响应汇总与已配对的服务端区间或实际响应不符")
    else:
        response, = responses
        require(all(_typed_equal(api.get(k), v) for k, v in response.items() if k != "path"),
                "接口摘要与实际响应未配对")
        if level == 1:
            require(response["ticket_id"] and any(r["ticket_id"] == response["ticket_id"] for r in by_server.values()),
                    "支付票号无法与购票结果关联")
    attempts = _ledger(cp, db)
    if level < 2:
        require(cp["event_id"] == "" and not attempts and not cp["refund_entries"], "未派发退款阶段出现无主事件记录")
    else:
        require(responses[0]["event_id"] == cp["event_id"] and len(attempts) == level - 1,
                "退款派发缺少可关联的投递事件或阶段不完整")
        require(attempts[1]["outcome"] == "lost_ack", "没有独立记录证明已处理后的回执丢失")
        require(any(r["event_id"] == cp["event_id"] for r in cp["refund_entries"]),
                "回执丢失但未观测到对应记账，不能断言退款服务已处理")
        if level == 3:
            require(attempts[2]["outcome"] == "acknowledged", "没有观察到重投确认，最终状态待查")
    return overlap


def validate_run(steps, scenario, corrected):
    """Registered replay only: authenticate target *consistency*, not business correctness.

    Product violations (e.g. two real rows for the same redelivery) are never made
    a prerequisite for either target. Only a separately reviewed rule can fail a case.
    """
    require(type(scenario) is str and scenario in DEPTH and type(corrected) is bool, "场景或构建未登记")
    require(type(steps) is list and len(steps) == DEPTH[scenario], "未观察到冻结场景的完整检查点")
    previous = None
    for i, step in enumerate(steps):
        _step(step, "corrected" if corrected else "observed")
        cp = step["checkpoint"]
        require(cp["phase"] == PHASES[i] and step.get("action") == ACTIONS[i], "跨模块检查点顺序或起点不符")
        require({r["request_id"] for r in cp["requests"]} == {"buy-A", "buy-B"}, "并非已登记的两个购票请求")
        require(all(type(r["entry_id"]) is int for r in cp["refund_entries"]), "独立账本缺少实际流水编号")
        require(step["before"].get("checkpoint") == (PHASES[i-1] if i else "open"), "前置检查点缺失或错误")
        if previous is not None:
            old = previous["checkpoint"]
            require(step["before"] == previous["db"], "前一阶段读库与下一阶段操作前快照不连续")
            require(_by(cp["requests"], "request_id") == _by(old["requests"], "request_id"),
                    "同一流程的购票请求证据发生改变")
            require(not old["event_id"] or old["event_id"] == cp["event_id"], "重投不是同一退款事件")
            for key, identity in (("deliveries", "attempt"), ("refund_entries", "entry_id")):
                new = _by(cp[key], identity)
                require(all(new.get(r[identity]) == r for r in old[key]), "累计事件或退款流水丢失或被改写")
        previous = step


def summarize(step):
    """Summarize evidence at this checkpoint. Never fill missing sources with zero."""
    result = {"status": "insufficient", "reasons": [], "phase": None, "overlap_us": None,
              "event_id": None, "duplicate_refund": None, "refund_count": None,
              "refund_cents": None, "receipt_cents": None, "ack": None}
    try:
        overlap = _step(step)
    except ValueError as exc:
        result["reasons"].append(str(exc))
        return result
    cp, db = step["checkpoint"], step["db"]
    phase, entries = cp["phase"], cp["refund_entries"]
    event = cp["event_id"] or None
    ack = max(cp["deliveries"], key=lambda r: r["attempt"])["outcome"] if cp["deliveries"] else None
    # Multiple partial postings might be legitimate. Count repeated full-value
    # entries for this particular observed event, not unrelated rows of the same amount.
    dispatched = step["requests"][0].get("amount_cents") if event else None
    duplicate = sum(r["amount_cents"] == dispatched for r in entries) > 1 if event else None
    result.update(status="observed", phase=phase, event_id=event, overlap_us=overlap,
                  duplicate_refund=duplicate, ack=ack,
                  refund_count=len(entries), refund_cents=sum(r["amount_cents"] for r in entries),
                  receipt_cents=step["reload"]["receipt_cents"])
    if phase == "retry_pending":
        result["status"] = "insufficient"
        result["reasons"].append("已观察同一事件记账及回执丢失；尚未取得重投后的最终回执，不能判定最终一致。")
    elif phase == "settled":
        if duplicate:
            result["status"] = "conflict"
            result["reasons"].append("同一退款事件出现多条等于派发全额的独立流水；应由业务方确认是否允许重复入账。")
        if ({r["amount_cents"] for r in cp["deliveries"]} != {dispatched} or result["refund_cents"] != dispatched):
            result["status"] = "conflict"
            result["reasons"].append("同一事件的派发金额、投递记录金额或实际入账合计不一致。")
        if len({result["refund_cents"], db["receipt_cents"], step["ui"]["receipt_cents"], result["receipt_cents"]}) > 1:
            result["status"] = "conflict"
            result["reasons"].append("已确认阶段的页面、刷新回执或持久化回执金额与独立退款流水不一致。")
    return result
