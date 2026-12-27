"""Observe the disposable order system. Neither the collector nor the explorer takes an oracle."""
import hashlib
import inspect
import json
import os
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

from . import order_fixture as shop

LABEL = {"create":"提交订单", "pay":"付款", "cancel":"取消订单", "ship":"发货",
         "checkout_pair":"两人争抢库存", "pay_cancel":"付款与取消并发"}
STATES = {"未下单":"empty", "待付款":"new", "已付款":"paid", "已发货":"shipped", "已取消":"cancelled"}
ROLES = {"buyer":"买家", "guest":"访客", "warehouse":"仓库"}
MUTANTS = {"stock":"取消后库存未恢复", "double":"重复退款", "lost":"接口成功但事务未写入",
           "projection":"页面已取消但订单未更新", "oversell":"并发超卖"}


def version():
    # Replays fail closed when the adapter changes under a frozen plan.
    files = [Path(__file__), Path(shop.__file__), Path(__file__).with_name("oracle.py")]
    return hashlib.sha256(b"".join(file.read_bytes() for file in files)).hexdigest()[:16]


class Unavailable(RuntimeError):
    pass


@contextmanager
def chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise Unavailable("请安装 Python Playwright 和 Chromium") from exc
    with sync_playwright() as pw:
        executable = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or pw.chromium.executable_path
        if not Path(executable).is_file():
            raise Unavailable("找不到 Chromium，请配置 CHROMIUM_PATH")
        browser = pw.chromium.launch(executable_path=executable)
        try:
            yield browser
        finally:
            browser.close()


def _parallel(server, action):
    pair = [("create",1),("create",2)] if action == "checkout_pair" else [("pay",1),("cancel",1)]
    barrier = threading.Barrier(len(pair))

    def send(item):
        verb, slot = item
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=6)
        try:
            conn.connect()
            barrier.wait(timeout=5)
            conn.request("POST", "/orders/" + verb, headers={"X-Sample-Slot":str(slot)})
            response = conn.getresponse()
            return {"path":"/orders/" + verb, "status":response.status, "slot":slot, **json.loads(response.read())}
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(send, pair))


def _goto(page, server):
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    page.locator('#state[data-seq="1"]').wait_for()


def _observe(page, server, action, role, outage):
    before = shop.snapshot(server.path)
    server.role, server.outage = role, outage
    if action in ("checkout_pair","pay_cancel"):
        replies = _parallel(server, action)
        api = {"successes":sum(200 <= r["status"] < 300 for r in replies),
               "statuses":",".join(str(s) for s in sorted(r["status"] for r in replies))}
        _goto(page, server)
    else:
        if action not in shop.ACTIONS:
            raise ValueError("不支持的样例动作")
        path = "/orders/" + action
        seq = int(page.locator("#state").get_attribute("data-seq"))
        with page.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as got:
            page.locator(f'[data-action="{action}"]').click()
        page.locator(f'#state[data-seq="{seq+1}"]').wait_for()
        api = {"http":got.value.status, **got.value.json()}
        replies = [{"path":path, **api}]
    visible = page.locator("#state").inner_text()
    return {"action":action, "role":role, "outage":outage, "before":before,
            "api":api, "requests":replies, "ui":{"state":STATES.get(visible, visible), "text":visible},
            "db":shop.snapshot(server.path)}


def record(browser, build, actions, screenshot=None):
    with shop.shop(build) as server:
        page = browser.new_page(viewport={"width":900,"height":540}, locale="zh-CN")
        page.set_default_timeout(6000)
        try:
            _goto(page, server)
            steps = []
            for step in actions:
                steps.append(_observe(page, server, **step))
            if screenshot:
                page.screenshot(path=screenshot)
            return steps
        finally:
            page.close()


def variations(controls):
    """Construct interventions from the available UI actions, without expected outcomes."""
    normal = [name for name in controls if name != "ship"]
    if not all(v in normal for v in ("create", "pay", "cancel")):
        raise Unavailable("页面缺少流程所需的提交、付款或取消控件")
    core = normal[:normal.index("cancel")+1]
    if core != ["create","pay","cancel"]:
        raise Unavailable("样例操作顺序已变化，请核对适配器")
    create, pay, cancel = core
    paths = [
        ("paid", "付款后取消", core),
        ("unpaid", "未付款取消", [create, cancel]),
        ("retry", "重复取消", core + [cancel]),
        ("guest", "访客尝试取消", core),
        ("outage", "退款故障后重试", core + [cancel]),
        ("last", "争抢最后一件库存", ["checkout_pair"]),
        ("cross", "付款与取消同时发生", [create, "pay_cancel"]),
    ]
    if "ship" in controls:
        paths.append(("shipped", "发货后取消", [create, pay, "ship", cancel]))
    for key, title, verbs in paths:
        actions = []
        for i, verb in enumerate(verbs):
            role = "guest" if key == "guest" and verb == cancel else "warehouse" if verb == "ship" else "buyer"
            actions.append(dict(action=verb, role=role, outage=key == "outage" and i == 2))
        yield key, title, actions


def explore():
    with chromium() as browser:
        with shop.shop("reference") as server:
            page = browser.new_page()
            try:
                _goto(page, server)
                controls = page.locator("button[data-action]").evaluate_all("buttons => buttons.map(b => b.dataset.action)")
            finally:
                page.close()
        traces = []
        for key, title, actions in variations(controls):
            steps = record(browser, "reference", actions)
            traces.append({"key":key, "title":title, "steps":steps})
    return traces


def source_refs():
    lines, start = inspect.getsourcelines(shop.transition)
    return [{"ref":f"order_fixture.py:{start+i}", "note":line.strip()[:170]}
            for i,line in enumerate(lines) if "UPDATE inventory" in line or "INSERT INTO refunds" in line
            or "INSERT INTO payments" in line or "UPDATE orders" in line]
