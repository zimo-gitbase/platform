"""Discover visible controls without knowing business verbs, oracles or a navigation sequence."""
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import order_fixture, probe
from . import library


@dataclass
class Session:
    port: int
    snapshot: object
    audit: object = None
    status: str = "output"
    translate: object = str


@contextmanager
def equipment(role, corrected):
    with library.library(role, corrected) as app:
        yield Session(app.server_port, lambda: library.snapshot(app.path), lambda: library.audit(app.path))


@contextmanager
def shop(role, corrected):
    with order_fixture.shop("reference" if corrected else "double") as app:
        app.role = role
        yield Session(app.server_port, lambda: order_fixture.snapshot(app.path),
                      status="#state", translate=lambda text: probe.STATES.get(text, text))


# Only trusted, resettable in-process applications are registered. This is not a URL entry point.
ADAPTERS = {
    "walk-library": ("器材借用", ("会员", "访客"), equipment),
    "walk-orders": ("订单", ("buyer", "guest"), shop),
}


class NotReproducible(Exception):
    pass


class BrowserPath:
    def __init__(self, page, session, role):
        self.page, self.session, self.role = page, session, role
        self.origin = f"http://127.0.0.1:{session.port}"
        page.set_default_timeout(6500)
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.origin + "/") else r.abort())
        page.goto(self.origin + "/")
        page.locator(session.status + '[data-seq="1"]').wait_for()

    def observe(self):
        data = self.page.evaluate("""selector => {
          const controls = [], disabled = []
          for (const b of document.querySelectorAll('button')) {
            if (!b.getClientRects().length || getComputedStyle(b).visibility !== 'visible') continue
            const name = (b.getAttribute('aria-label') || b.innerText).trim()
            if (!name) continue
            ;(b.matches(':disabled,[aria-disabled=true]') ? disabled : controls).push(name)
          }
          return {view: document.querySelector('h1')?.innerText || document.title,
                  text: document.querySelector(selector).innerText, controls, disabled}
        }""", self.session.status)
        return {"ui": {"view": data["view"], "text": data["text"],
                       "state": self.session.translate(data["text"])},
                "controls": data["controls"], "disabled": data["disabled"],
                "db": self.session.snapshot()}

    def click(self, name, reload=False):
        before = self.observe()
        locator = self.page.get_by_role("button", name=name, exact=True)
        if before["controls"].count(name) != 1 or locator.count() != 1 or not locator.is_enabled():
            raise NotReproducible("控件缺失、禁用或同名，未执行该操作")
        seq = int(self.page.locator(self.session.status).get_attribute("data-seq"))
        with self.page.expect_response(lambda r: r.request.method == "POST" and
                                       r.url.startswith(self.origin + "/")) as got:
            locator.click()
        self.page.locator(self.session.status + f'[data-seq="{seq + 1}"]').wait_for()
        result = got.value
        body = result.json()
        api = {"http": result.status, **{k: body[k] for k in ("state", "message") if k in body}}
        after = self.observe()
        step = {"action": name, "role": self.role, "before": before["db"], "before_ui": before["ui"],
                "controls": before["controls"], "disabled": before["disabled"],
                "api": api, "requests": [{"path": urlsplit(result.url).path, **api}],
                "ui": after["ui"], "db": after["db"], "next_controls": after["controls"],
                "next_disabled": after["disabled"]}
        if self.session.audit:
            step["log"] = self.session.audit()
        if reload:
            self.page.reload()
            self.page.locator(self.session.status + '[data-seq="1"]').wait_for()
            step["reload"] = self.observe()["ui"]
        return step


@contextmanager
def branch(browser, factory, role, corrected=False):
    with factory(role, corrected) as session:
        page = browser.new_page(locale="zh-CN", service_workers="block")
        try:
            yield BrowserPath(page, session, role)
        finally:
            page.close()


def replay(browser, adapter, role, actions, corrected=False):
    _, roles, factory = ADAPTERS[adapter]
    if role not in roles or not 1 <= len(actions) <= 6:
        raise NotReproducible("路径角色或操作数量无效")
    with branch(browser, factory, role, corrected) as path:
        return [path.click(name, reload=i == len(actions)) for i, name in enumerate(actions, 1)]
