"""Read a form from the DOM. Only the registered disposable application can run."""
from contextlib import contextmanager
from itertools import product
import time

from . import museum
from .. import probe
from ..exploration.browser import NotReproducible

ADAPTER = "walk-museum"
ROLE = "团体领队"
TITLE = "科技馆团体预约"


@contextmanager
def session(browser, corrected=False):
    with museum.museum(corrected) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        page = browser.new_page(locale="zh-CN", service_workers="block")
        try:
            page.set_default_timeout(6000)
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(origin + "/") else route.abort())
            page.goto(origin + "/")
            yield page, server, origin
        finally:
            page.close()


def fields(page):
    rows = page.locator("form select:visible:enabled,form input:visible:enabled").evaluate_all("""els=>
      els.map(e=>({name:e.name,kind:e.type,required:e.required,min:e.min,max:e.max,step:e.step,
        choices:e.options?[...e.options].filter(o=>!o.disabled).map(o=>o.value):[]}))""")
    names = [r["name"] for r in rows]
    if not rows or not all(names) or len(set(names)) != len(names) or len(rows)>6:
        raise NotReproducible("无法唯一识别表单字段")
    if any(r["kind"] not in ("number","select-one") for r in rows):
        raise NotReproducible("表单出现暂不支持的字段类型")
    return rows


def inventory(page):
    variants = []
    def visit(selected):
        rows = fields(page)
        select = next((r for r in rows if r["kind"]=="select-one" and r["name"] not in selected), None)
        if select:
            if not 1 <= len(select["choices"]) <= 8 or len(selected) >= 4:
                raise NotReproducible("可选项过多或表单联动超出探索范围")
            for value in select["choices"]:
                page.locator('form select[name="'+select["name"]+'"]').select_option(value)
                visit({**selected, select["name"]:value})
            return
        numbers = [r for r in rows if r["kind"]=="number"]
        if len(numbers)!=1 or len(variants)>=12:
            raise NotReproducible("需要一个有限整数输入和至多 12 组选择条件")
        variants.append({"when":selected, "number":numbers[0]})
    visit({})
    return variants


def probes(variants):
    lanes, invalid = [], []
    for i, variant in enumerate(variants):
        spec, when = variant["number"], variant["when"]
        lo, hi, step = int(spec["min"]), int(spec["max"]), int(spec["step"] or 1)
        if not 0 < step <= hi-lo <= 10000:
            raise NotReproducible("数值边界或步长不可用")
        values = list(range(lo, hi+1, step))
        ordered = list(dict.fromkeys([values[0], values[-1], values[1], values[-2], *values]))
        lanes.append([{**when,spec["name"]:value} for value in ordered])
        if i==0:
            invalid = [{**when, spec["name"]:value} for value in
                       ([""] if spec["required"] else []) + [lo-step, hi+step]]
    # Try extremes for all visible contexts before the interior.
    rows = [lane[i] for i in range(max(map(len,lanes))) for lane in lanes if i<len(lane)]
    return rows, invalid, [lane[0] for lane in lanes]


def fill(page, values):
    pending = dict(values)
    while pending:
        active = fields(page)
        field = next((f for f in active if f["name"] in pending), None)
        if field is None:
            raise NotReproducible("控件已隐藏，无法复现该组输入")
        name = field["name"]
        value = pending.pop(name)
        if field["kind"]=="select-one" and value in field["choices"]:
            page.locator('form select[name="'+name+'"]').select_option(value)
        elif field["kind"]=="number" and (type(value) is int or value==""):
            page.locator('form input[name="'+name+'"]').fill(str(value))
        else:
            raise NotReproducible("输入值与控件类型不符")
    actual = page.locator("form").evaluate("f=>Object.fromEntries(new FormData(f))")
    if actual != {k:str(v) for k,v in values.items()}:
        raise NotReproducible("浏览器表单与记录的输入不同")


def click(page, origin, button):
    # Preserve the actual body before Chromium discards it on cross-document navigation.
    captured = []
    def record(route):
        if route.request.method != "POST":
            return route.fallback()
        response = route.fetch(max_redirects=0, timeout=6000)
        captured.append((response.status, response.url, response.body()))
        route.fulfill(response=response)
    pattern = origin + "/**"
    page.route(pattern, record)
    try:
        with page.expect_response(lambda r: r.request.method=="POST" and r.url.startswith(origin + "/")):
            button.click()
    finally:
        page.unroute(pattern, record)
    import json
    (status,url,raw), = captured
    payload = json.loads(raw)
    if not 200 <= status < 300 or "state" not in payload:
        raise NotReproducible("预览或确认未完成，无法取得对应结果")
    api = {"http":status, **payload}
    return api, [{"path":url[len(origin):], **api}]


def receipt(page):
    return {"view":page.locator("h1").inner_text(), "state":page.locator("output").inner_text(),
            "人数":int(page.locator("[data-count]").inner_text()), "余位":int(page.locator("[data-free]").inner_text())}


def drive(browser, values, choice, corrected=False, expected=None):
    with session(browser,corrected) as (page,server,origin):
        before = museum.snapshot(server.path)
        fill(page,values)
        start = {"view":page.locator("h1").inner_text()}
        button = page.locator("form button")
        first = button.inner_text()
        invalid = page.locator("form :invalid").evaluate_all("""els=>els.map(e=>({field:e.name,
           reason:['valueMissing','rangeUnderflow','rangeOverflow','stepMismatch','badInput'].find(k=>e.validity[k])}))""")
        if invalid:
            if expected:
                raise NotReproducible("输入被当前浏览器拦截")
            posted = []
            page.on("request", lambda r: posted.append(r.method) if r.method=="POST" else None)
            button.click()
            if posted or not page.locator("form :invalid").count() or before != museum.snapshot(server.path):
                raise NotReproducible("校验期间仍发生提交或数据变化")
            return {"inputs":values,"invalid":invalid,"posts":len(posted),"before":before,
                    "after":museum.snapshot(server.path)}
        api, requests = click(page,origin,button)
        modal = page.locator("dialog[open]")
        modal.wait_for()
        options = modal.locator("button:enabled:visible").all_inner_texts()
        if len(options)!=len(set(options)) or choice>=len(options) or len(options)>4:
            raise NotReproducible("确认框分支无法唯一定位")
        action = options[choice]
        if expected and expected != [first,action]:
            raise NotReproducible("确认按钮或顺序已变化")
        preview = {"view":modal.locator("h2").inner_text(),
                   "人数":int(modal.locator("[data-count]").inner_text())}
        middle = museum.snapshot(server.path)
        step1 = {"role":ROLE,"action":first,"before":before,"before_ui":start,"inputs":values,
                 "controls":[first],"api":api,"requests":requests,"ui":preview,"db":middle,"next_controls":options}
        final_api, final_requests = click(page,origin,modal.get_by_role("button",name=action,exact=True))
        page.wait_for_url(origin + "/receipt")
        done = receipt(page)
        db = museum.snapshot(server.path)
        page.reload()
        step2 = {"role":ROLE,"action":action,"before":middle,"before_ui":preview,"controls":options,
                 "api":final_api,"requests":final_requests,"db":db,"ui":done,"reload":receipt(page)}
        return {"title":" · ".join(map(str,values.values()))+" · "+action,
                "choice":choice, "steps":[step1, step2]}


def explore(limit):
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("表单路径上限为 1 到 32")
    started = time.monotonic()
    with probe.chromium() as browser:
        with session(browser) as (page,_,_):
            variants = inventory(page)
        valid, invalid, base = probes(variants)
        blocked = [drive(browser,v,0) for v in invalid]
        if any("invalid" not in b for b in blocked):
            raise NotReproducible("原生校验结果不一致，请重新核对约束")
        first = drive(browser,valid[0],0)
        if "steps" not in first:
            raise NotReproducible("最小有效输入被拦截")
        traces = [dict(first,key="form-1")]
        choices = first["steps"][0]["next_controls"]
        queue = [(v, i) for i,v in product(range(1,len(choices)),base)] + [(v,0) for v in valid[1:]]
        for values, choice in queue:
            if len(traces)>=limit or time.monotonic()-started>=150:
                break
            trace = drive(browser,values,choice,expected=[first["steps"][0]["action"], choices[choice]])
            traces.append(dict(trace,key=f"form-{len(traces)+1}"))
    return traces, {"variants":variants,"blocked":blocked,"limit":limit,"scheduled":1+len(queue),
                    "remaining":1+len(queue)-len(traces),"choices":choices}
