"""Bounded fault schedules. Browser HTTP, customer receipt and an independent journal read."""
from . import settlement
from .. import probe
from ..exploration.browser import NotReproducible

ADAPTER = "walk-recovery"
ROLE = "票务联调"
TITLE = "末票争抢与退款补偿"
SCHEDULES = {
    "redelivery": ("确认丢失后重投", "drop", "online"),
    "control": ("首次确认后再轮询", "online", "online"),
    "late": ("消费端离线后恢复", "offline", "online"),
    "pending": ("消费端持续离线", "offline", "offline"),
}
ACTIONS = {"drop":"入账后丢失确认", "offline":"断开消费端", "online":"在线消费待确认事件"}


def schedule(key):
    _, first, second = SCHEDULES[key]
    return [("两人争抢末票", ["/buy/A","/buy/B"]), ("出票服务故障", ["/issue"]),
            (ACTIONS[first], ["/tick/"+first]), (ACTIONS[second], ["/tick/"+second])]


def receipt(page):
    return {"view":page.locator("h1").inner_text(), "state":page.locator("output").inner_text(),
            "回执分":int(page.locator("strong").inner_text())}


def summarize(requests):
    if len(requests)==2:
        return {"statuses":"/".join(map(str, sorted(r["http"] for r in requests))),
                "successes":sum(200<=r["http"]<300 for r in requests)}
    return {k:requests[0][k] for k in ("http","state","回执分")}


def overlap(requests):
    return min(r["end_us"] for r in requests) - max(r["start_us"] for r in requests)


def valid_evidence(key, steps, corrected=False):
    """Verify collection completeness, not business correctness."""
    if key not in SCHEDULES or len(steps)!=4:
        return False
    previous = None
    for n, (step, (action, paths)) in enumerate(zip(steps,schedule(key))):
        requests = step["requests"]
        if (step.get("role")!=ROLE or step.get("action")!=action
                or [r.get("path") for r in requests]!=paths
                or type(step.get("at_us")) is not int or not isinstance(step.get("before_ui"),dict)):
            return False
        for r in requests:
            if (r.get("build")!=("corrected" if corrected else "observed")
                    or not all(type(r.get(k)) is int for k in ("start_us","end_us","http","回执分"))
                    or not (previous["at_us"] if previous else 0)<=r["start_us"]<r["end_us"]<=step["at_us"]
                    or not 100<=r["http"]<=599
                    or not all(type(r.get(k)) is str and r[k] for k in ("event","state","result"))):
                return False
        expected_log = {"序号":n,"event":requests[0]["event"],"结果":requests[0]["result"]} if n else None
        if ((len(paths)==2 and overlap(requests)<=0) or step.get("log")!=expected_log
                or step.get("outage") is not any(r["http"]>=500 for r in requests)
                or step["api"]!=summarize(requests)
                or any(type(step["api"][k])!=type(v) for k,v in summarize(requests).items())):
            return False
        if previous and (previous["db"]!=step["before"] or previous["ui"]!=step["before_ui"]):
            return False
        for layer in ("db","before","ui","before_ui"):
            data = step[layer]
            if type(data.get("state")) is not str or type(data.get("回执分")) is not int:
                return False
            if layer in ("db","before") and (type(data.get("买家")) is not str or any(
                    type(data.get(k)) is not int for k in ("stock","paid","refunds","refunded","net","投递次数","待确认"))):
                return False
            if layer in ("ui","before_ui") and not isinstance(data.get("view"),str):
                return False
            if layer in ("db","before"):
                ids = data.get("流水事件")
                if (not isinstance(ids,str) or (len(ids.split(",")) if ids else 0)!=data["refunds"]
                        or data["paid"]-data["refunded"]!=data["net"]):
                    return False
        previous = step
    event = steps[1]["log"]["event"]
    for step in steps[2:]:
        if step["log"]["event"] not in (event,"空队列"):
            return False
        ids = step["db"]["流水事件"]
        if ids and set(ids.split(","))!={event}:
            return False
    return True


def drive(browser, key, corrected=False):
    with settlement.ticket_office(corrected) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        page = browser.new_page(locale="zh-CN", service_workers="block")
        try:
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(origin+"/") else route.abort())
            page.set_default_timeout(8000)
            page.goto(origin+"/")
            steps = []
            for action, paths in schedule(key):
                before = settlement.snapshot(server.path)
                before_ui = receipt(page)
                requests = page.evaluate("""paths => Promise.all(paths.map(async path => {
                    const res = await fetch(path,{method:'POST',signal:AbortSignal.timeout(8000)})
                    return {path, http:res.status, ...await res.json()}
                }))""", paths)
                page.reload()
                steps.append({"role":ROLE,"action":action, "before":before, "before_ui":before_ui,
                              "requests":requests, "api":summarize(requests),
                              **({"log":settlement.log_entry(server.path)} if len(paths)==1 else {}),
                              "outage":any(r["http"]>=500 for r in requests),
                              "ui":receipt(page), "db":settlement.snapshot(server.path), "at_us":server.clock()})
        finally:
            page.close()
    if not valid_evidence(key,steps,corrected):
        raise NotReproducible("未取得并发重叠、连续读数或投递记录，无法确认本次路径")
    return {"key":key, "title":SCHEDULES[key][0], "steps":steps}


def explore():
    with probe.chromium() as browser:
        return [drive(browser,key) for key in SCHEDULES]
