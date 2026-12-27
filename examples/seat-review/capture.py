"""Capture observations from the local fixture in Chromium. The output contains no test oracle."""
import argparse
import inspect
import json
import os
import shutil
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

from playwright.sync_api import sync_playwright

from fixture import availability, fixture


def collect_reservations(server, records):
    def read_state():
        with sqlite3.connect(server.store) as db:
            left, = db.execute("SELECT remaining FROM slots WHERE slot='race'").fetchone()
            count, = db.execute("SELECT COUNT(*) FROM bookings WHERE slot='race'").fetchone()
        return {"remaining": left, "bookings": count}

    def claim(role, barrier=None):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.connect()
            if barrier:
                barrier.wait(timeout=5)
            conn.request("POST", "/reserve/" + role)
            response = conn.getresponse()
            return {"status": response.status, "body": json.loads(response.read())}
        finally:
            conn.close()

    before = read_state()
    guest = claim("guest")
    after_guest = read_state()
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(claim, "member", barrier) for _ in range(2)]
        replies = [job.result() for job in jobs]
    after = read_state()
    records.update(before=before, guest=guest, after_guest=after_guest, concurrent=replies, after=after)
    booked = sum(r["body"]["code"] == "booked" for r in replies)
    statuses = sorted(r["status"] for r in replies)
    return [
        {"key":"seat-guest-r1", "title":"访客申请预订", "context":"隔离样例的只读访客申请独立场次，余位为 1。",
         "observations":[
             {"kind":"api", "facet":"permission", "ref":"trace.json#guest",
              "note":f"访客请求返回 HTTP {guest['status']}，{guest['body']['code']}。",
              "signal":"http_status", "value":guest["status"]},
             {"kind":"data", "facet":"data", "ref":"trace.json#after_guest",
              "note":f"余位从 {before['remaining']} 变为 {after_guest['remaining']}。",
              "signal":"bookings", "value":after_guest["bookings"]}]},
        {"key":"seat-concurrent-r1", "title":"最后一个余位的并发预订",
         "context":"单独场次余位 1，两个会员请求同步发出，两个响应都返回后读库。",
         "observations":[
             {"kind":"api", "facet":"concurrency", "ref":"trace.json#concurrent",
              "note":f"两个请求的 HTTP 状态为 {statuses}，其中 {booked} 个返回 booked。",
              "signal":"bookings_added", "value":booked},
             {"kind":"data", "facet":"dependency", "ref":"trace.json#after",
              "note":f"核对预订表增量和场次表余位，剩余 {after['remaining']} 位。",
              "signal":"bookings_added", "value":after["bookings"] - after_guest["bookings"]}]},
    ]


def capture(output):
    output.mkdir(parents=True, exist_ok=True)
    scenarios, records = [], {}
    with fixture() as server, sync_playwright() as pw:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or shutil.which("chromium"))
        try:
            page = browser.new_page(viewport={"width": 900, "height": 500})
            base = f"http://127.0.0.1:{server.server_port}"
            page.goto(base)
            for slot, name in (("full", "上午场"), ("available", "下午场")):
                path = f"/api/sessions/{slot}"
                with page.expect_response(base + path) as got:
                    page.get_by_role("button", name=name).click()
                page.wait_for_selector(f'#state[data-slot="{slot}"]')
                state = "full" if page.locator("#book").is_disabled() else "open"
                text = page.locator("#state").inner_text()
                response = got.value
                payload = response.json()
                records[slot] = {"path":path, "status":response.status, "body":payload}
                image = f"sut-{slot}.png"
                page.screenshot(path=output / image)
                with sqlite3.connect(server.store) as db:
                    remaining, = db.execute("SELECT remaining FROM slots WHERE slot = ?", (slot,)).fetchone()
                records[slot].update(remaining=remaining, visible_text=text, button_disabled=state == "full")
                source, first = inspect.getsourcelines(availability)
                line = first + next(i for i, s in enumerate(source) if "remaining >=" in s)
                scenarios.append({
                    "key": f"seat-{slot}-r1", "title": f"{name} · 余位 {remaining} 时的预订状态",
                    "context": f"合成场次 r1，访客选择{name}，固定余位 {remaining}，无并行写入。",
                    "observations": [
                        {"kind": "ui", "facet": "flow", "ref": image, "note": f"点选{name}后显示「{text}」，预订按钮"
                         + ("停用。" if state == "full" else "可用。"), "signal": "availability", "value": state},
                        {"kind": "api", "facet": "boundary", "ref": f"trace.json#{slot}",
                         "note": f"GET {path} → HTTP {response.status}，availability 字段来自实际响应。",
                         "signal": "availability", "value": payload["availability"]},
                        {"kind": "data", "facet": "data", "ref": f"sqlite:slots/{slot}",
                         "note": "直接读取本次样例数据库的 remaining 列。", "signal": "remaining", "value": remaining},
                        {"kind": "code", "facet": "dependency", "ref": f"fixture.py:{line}",
                         "note": "场次列表接口从余位计算预订状态。" + source[line-first].strip()},
                    ],
                })
            missing = page.request.get(base + "/api/sessions/missing")
            records["missing"] = {"status":missing.status, "body":missing.json()}
            scenarios.append({"key": "seat-missing-r1", "title": "场次不存在时的响应", "context": "合成场次 r1，读取不存在的场次。",
                              "observations": [{"kind":"api","facet":"error","ref":"trace.json#missing",
                                                "note":"GET /api/sessions/missing 返回 " + str(missing.status),
                                                "signal":"error_code","value":missing.json()["code"]}]})
            scenarios.extend(collect_reservations(server, records))
            scenarios.append({"key":"seat-cancel-r1","title":"取消后余位何时重新开放",
                              "context":"会员已成功预订并请求取消，尚无取消接口或业务决定。","observations":[]})
        finally:
            browser.close()
            server.shutdown()
            thread.join()
    (output / "trace.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    bundle = output / "observations.json"
    bundle.write_text(json.dumps({"scenarios": scenarios}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(capture(parser.parse_args().directory))
