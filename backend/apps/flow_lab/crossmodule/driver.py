"""Observe the registered ticket desk from Chromium and two read-only service ledgers.

A request, a worker attempt, a refund posting and an acknowledged receipt are
four different things. The collector records them separately; it never decides
how many refunds *should* have been made, nor accepts URLs, SQL or arbitrary steps.
"""
from contextlib import contextmanager
from sqlite3 import Error as DatabaseError
from urllib.parse import urlsplit

from .. import probe
from ..exploration.browser import NotReproducible
from .evidence import validate_run


ADAPTER = "walk-tickets"
ROLE = "票务运营"
TITLE = "票务退款"
ACTIONS = ("并发购票", "支付票款", "取消并观察回执丢失", "重投退款事件")
SCENARIOS = {
    "ticket-redelivery": ("丢失回执后重投退款事件", 4),
    "ticket-overlap": ("最后一张票的两个同时请求", 1),
    "ticket-paid": ("购票成功后付款", 2),
    "ticket-lost-ack": ("已记账、回执未到达", 3),
}
PATHS = ("/tickets", "/pay", "/cancel", "/retry")
RESPONSE_FIELDS = {
    "/tickets": ("request_id", "result", "ticket_id"),
    "/pay": ("result", "ticket_id", "paid_cents"),
    "/cancel": ("result", "event_id", "amount_cents"),
    "/retry": ("result", "event_id", "amount_cents"),
}
DB_FIELDS = {"state", "checkpoint", "remaining", "tickets", "paid_cents", "refund_count",
             "refund_cents", "receipt_cents", "deliveries", "event_id"}
ROW_FIELDS = {
    "requests": {"request_id", "start_us", "end_us", "http", "result", "ticket_id"},
    "deliveries": {"attempt", "event_id", "outcome", "amount_cents"},
    "refund_entries": {"entry_id", "event_id", "amount_cents"},
}


def _select_scalars(data, names, source):
    if not isinstance(data, dict) or not set(names) <= data.keys():
        raise NotReproducible(f"{source} 证据缺失或被截断")
    if any(type(data[k]) not in (int, str) for k in names):
        raise NotReproducible(f"{source} 字段不是可比较的标量")
    return {k: data[k] for k in sorted(names)}


def _allow(url, method, port):
    """Permit only the fixed routes on this fixture instance, including its exact port."""
    parsed = urlsplit(url)
    paths = {"/", "/desk"} if method == "GET" else set(PATHS) if method == "POST" else set()
    return (parsed.scheme == "http" and parsed.netloc == f"127.0.0.1:{port}" and
            not parsed.query and not parsed.fragment and parsed.path in paths)


@contextmanager
def _session(browser, corrected):
    from playwright.sync_api import Error as PlaywrightError
    from . import fixture

    with fixture.tickets(corrected=corrected) as app:
        port = app.server_port
        page = browser.new_page(locale="zh-CN", service_workers="block")
        try:
            page.set_default_timeout(6500)
            page.route("**/*", lambda route: route.continue_() if _allow(
                route.request.url, route.request.method, port) else route.abort())
            page.goto(f"http://127.0.0.1:{port}/")
            _ready(page, 1)
            yield page, app
        except PlaywrightError as exc:
            raise NotReproducible("浏览器没有取得完整票务检查点；不能判定结果") from exc
        finally:
            page.close()


def _ready(page, seq):
    page.locator(f'output#status[data-seq="{seq}"]').wait_for()


def _view(page):
    # Each projection is sampled in one DOM turn. A missing number is unknown, not zero.
    sample = page.evaluate("""() => {
      const one = selector => {
        const x = document.querySelectorAll(selector);
        return x.length === 1 ? x[0].innerText.trim() : null;
      };
      const status = document.querySelector('output#status');
      const controls = [], disabled = [];
      for (const b of document.querySelectorAll('button')) {
        if (!b.getClientRects().length || getComputedStyle(b).visibility !== 'visible') continue;
        const name = (b.getAttribute('aria-label') || b.innerText).trim();
        (b.matches(':disabled,[aria-disabled=true]') ? disabled : controls).push(name);
      }
      return {view:one('h1'), text:one('output#status'),
              state:one('output#status'),
              build:one('[data-build]'), checkpoint:one('[data-checkpoint]'),
              paid_cents:one('[data-paid-cents]'), receipt_cents:one('[data-receipt-cents]'),
              controls, disabled, seq:status?.dataset.seq};
    }""")
    if not all(isinstance(sample.get(k), str) and sample[k] for k in
               ("view", "text", "state", "build", "checkpoint", "paid_cents", "receipt_cents", "seq")):
        raise NotReproducible("可见票务页面字段缺失；不以接口或数据库代替页面证据")
    try:
        seq = int(sample.pop("seq"))
        for field in ("paid_cents", "receipt_cents"):
            sample[field] = int(sample[field])
    except (TypeError, ValueError) as exc:
        raise NotReproducible("可见票务金额或页面序号无法读取") from exc
    controls, disabled = sample.pop("controls"), sample.pop("disabled")
    return sample, controls, disabled, seq


def _storage(app, include_rows=False):
    from . import fixture

    try:
        db = _select_scalars(fixture.snapshot(app.path), DB_FIELDS, "持久化状态")
        if not include_rows:
            return db
        rows = fixture.evidence(app.path)
    except (DatabaseError, OSError) as exc:
        raise NotReproducible("票务库或退款账本不可读，持久化证据未观测") from exc
    if not isinstance(rows, dict) or any(not isinstance(rows.get(k), list) for k in ROW_FIELDS):
        raise NotReproducible("服务端请求、投递或账本明细未完整采集")
    return db, {k: [_select_scalars(row, fields, k) for row in rows[k]] for k, fields in ROW_FIELDS.items()}


def _read_response(response, path):
    if urlsplit(response.url).path != path:
        raise NotReproducible("实际接口与被点击的控件不对应")
    try:
        row = _select_scalars(response.json(), ("build", *RESPONSE_FIELDS[path]), "HTTP 响应")
        if path == "/tickets":
            posted = response.request.post_data_json
            if not isinstance(posted, dict) or posted.get("request_id") != row["request_id"]:
                raise NotReproducible("购票请求的编号与其自身 HTTP 响应不一致")
    except (ValueError, UnicodeError) as exc:
        raise NotReproducible("未取得可读取的 JSON 请求/响应") from exc
    return {"path": path, "http": response.status, **row}


def _pair(replies, entries):
    """Join two independent witnesses by ID. Never independently sort statuses and results."""
    if len(replies) != 2 or len(entries) != 2:
        raise NotReproducible("并发操作没有两份完整的浏览器响应和服务端记录")
    actual = {r["request_id"]: r for r in replies}
    logged = {r["request_id"]: r for r in entries}
    if set(actual) != set(logged) or set(actual) != {"buy-A", "buy-B"}:
        raise NotReproducible("两个并发请求的关联编号有缺失或重复")
    for request_id, row in logged.items():
        if any(row[k] != actual[request_id][k] for k in ("http", "result", "ticket_id")):
            raise NotReproducible("服务端记录与同一编号的实际浏览器响应矛盾")
        if (type(row["start_us"]) is not int or type(row["end_us"]) is not int or
                not 0 <= row["start_us"] < row["end_us"]):
            raise NotReproducible("请求的单调时钟区间缺失或无效")
    overlap = min(r["end_us"] for r in entries) - max(r["start_us"] for r in entries)
    if overlap <= 0:
        raise NotReproducible("没有观测到两个购票请求的处理区间重叠")
    ordered = [actual[k] for k in sorted(actual)]
    return {"successes": sum(200 <= r["http"] < 300 for r in ordered),
            "statuses": ",".join(str(r["http"]) for r in ordered), "overlap_us": overlap}


def _step(page, app, index, build):
    name, path = ACTIONS[index], PATHS[index]
    before_ui, controls, disabled, seq = _view(page)
    before = _storage(app)
    button = page.get_by_role("button", name=name, exact=True)
    if controls.count(name) != 1 or button.count() != 1 or not button.is_enabled():
        raise NotReproducible(f"操作「{name}」不可用或控件不唯一")
    captured = []

    def record(response):
        if response.request.method == "POST" and _allow(response.url, "POST", app.server_port):
            captured.append(response)

    page.on("response", record)
    try:
        button.click()
        _ready(page, seq + 1)  # A dispatch HTTP 202 is *not* the worker's completion checkpoint.
        replies = [_read_response(r, path) for r in captured]
    finally:
        page.remove_listener("response", record)
    ui, next_controls, next_disabled, _ = _view(page)
    db, events = _storage(app, include_rows=True)
    if index == 0:
        api = _pair(replies, events["requests"])
    elif len(replies) == 1:
        api = {k: v for k, v in replies[0].items() if k != "path"}
    else:
        raise NotReproducible("未取得此操作唯一的 HTTP 回执")

    # No copied values: GET /desk rehydrates the view in a new document from the receipt store.
    page.reload()
    _ready(page, 1)
    reload_ui, _, _, _ = _view(page)
    observed_build = ui["build"]
    if observed_build != build or any(s["build"] != observed_build for s in (before_ui, reload_ui, *replies)):
        raise NotReproducible("实际页面或响应的构建标识与所选样例不一致")
    checkpoint = {"complete": True, "build": observed_build, "phase": db["checkpoint"],
                  "event_id": db["event_id"], **events}
    return {"role": ROLE, "action": name, "before_ui": before_ui, "before": before,
            "controls": controls, "disabled": disabled, "requests": replies, "api": api,
            "ui": ui, "db": db, "reload": reload_ui, "next_controls": next_controls,
            "next_disabled": next_disabled, "checkpoint": checkpoint}


def replay(browser_instance, scenario, corrected=False):
    """Re-run exactly this registered prefix in a new context with fresh ticket/ledger stores."""
    if type(scenario) is not str or scenario not in SCENARIOS or type(corrected) is not bool:
        raise NotReproducible("未登记的票务路径或构建")
    title, count = SCENARIOS[scenario]
    with _session(browser_instance, corrected) as (page, app):
        steps = [_step(page, app, i, "corrected" if corrected else "observed") for i in range(count)]
    # The same integrity gate applies to collection and formal replay. A truncated
    # ledger is unknown, while two actually witnessed credits remain an observation.
    try:
        validate_run(steps, scenario, corrected)
    except ValueError as exc:
        raise NotReproducible(f"票务检查点无法相互印证：{exc}") from exc
    return {"key": scenario, "title": title, "steps": steps}


def explore(limit=4):
    if type(limit) is not int or not 1 <= limit <= len(SCENARIOS):
        raise ValueError("票务路径上限为 1 到 4")
    with probe.chromium() as browser:
        traces = [replay(browser, key) for key in list(SCENARIOS)[:limit]]
    return traces, {"limit": limit, "scheduled": len(SCENARIOS), "remaining": len(SCENARIOS) - len(traces),
                    "roles": [ROLE], "scenarios": [{"key": k, "title": v[0], "actions": list(ACTIONS[:v[1]])}
                                                  for k, v in SCENARIOS.items()]}
