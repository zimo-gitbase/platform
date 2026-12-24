"""自动爬取执行体（独立进程运行）：Playwright 打开被测系统，自动登录后做
**点击驱动探索**——像真人一样逐个点击菜单、页签、按钮切换视图，每到达一个
新视图就把该视图的元素单独抓成一页（视图 = 网址 + 点击路径 + 内容签名）。

配置来自 argv[1] 的 JSON 文件：
{start_url, max_pages, max_depth(点击层数), extract_js, clickables_js, username, password}
安全边界：只在同源内活动；危险动作（删除/退出/保存/提交/支付/确认等）与表单内
按钮一律不点；原生弹窗自动取消；新开的标签页随手关闭。
进度通过 stdout 的 JSONL 输出：__visiting__/__stage__/__summary__ 与逐视图 payload。
"""
from __future__ import annotations
import hashlib, json, re, sys
from urllib.parse import urljoin, urlparse, urldefrag

SKIP_PATH = re.compile(r"(logout|signout|sign-out|log-out|delete|remove|destroy|exit)", re.I)
SKIP_EXT = (".pdf", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
            ".css", ".js", ".mp4", ".xlsx", ".docx", ".pptx")
LOGIN_TEXT = re.compile(r"(登录|登陆|log\s*in|sign\s*in)", re.I)
# 危险/无意义点击：精确匹配直接拦；短文本含这些词也拦（长菜单名如「订单管理」不受影响）
DANGER_EXACT = {"删除", "删", "退出", "退出登录", "登出", "注销", "保存", "提交",
                "支付", "付款", "下单", "发布", "发送", "清空", "重置", "确认",
                "确定", "确认删除", "确定删除", "关闭", "取消", "返回",
                "delete", "remove", "logout", "log out", "sign out", "submit",
                "save", "pay", "publish", "send", "reset", "clear", "confirm",
                "ok", "close", "cancel", "back"}
DANGER_SUBSTR = ("删除", "退出", "注销", "登出", "支付", "清空")

def is_danger(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if t in DANGER_EXACT:
        return True
    if len(t) <= 6 and any(s in t for s in DANGER_SUBSTR):
        return True
    return False

def origin_of(url: str) -> tuple:
    p = urlparse(url)
    return (p.scheme, p.hostname, p.port)

def norm(url: str) -> str:
    return urldefrag(url)[0].rstrip("/") or urldefrag(url)[0]

def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)

def try_login(page, username: str, password: str) -> bool:
    """在当前页（或点开登录入口后）自动填表登录。成功返回 True。"""
    pwd = page.locator('input[type="password"]')
    try:
        if pwd.count() == 0 or not pwd.first.is_visible():
            entry = page.locator('a, button').filter(has_text=LOGIN_TEXT).first
            if entry.count() == 0:
                return False
            entry.click(timeout=3000)
            page.wait_for_load_state("domcontentloaded", timeout=8000)
            pwd = page.locator('input[type="password"]')
        if pwd.count() == 0:
            return False
        user = page.locator(
            'input[type="text"], input[type="email"], input[type="tel"], '
            'input[name*="user" i], input[name*="account" i], input[name*="phone" i]').first
        if user.count():
            user.fill(username, timeout=3000)
        pwd.first.fill(password, timeout=3000)
        submit = page.locator('button[type="submit"], input[type="submit"]').first
        if submit.count() == 0:
            submit = page.locator('button, [role="button"]').filter(has_text=LOGIN_TEXT).first
        if submit.count() == 0:
            return False
        submit.click(timeout=3000)
        page.wait_for_load_state("domcontentloaded", timeout=8000)
        page.wait_for_timeout(600)
        left = page.locator('input[type="password"]')
        return left.count() == 0 or not left.first.is_visible()
    except Exception:
        return False

def settle(page) -> None:
    # 先等主文档就绪（点击可能触发了慢导航，不能只等 networkidle 短超时就走）
    try:
        page.wait_for_load_state("domcontentloaded", timeout=10000)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=2000)
    except Exception:
        pass
    page.wait_for_timeout(450)

def view_signature(page, payload: dict) -> str:
    """视图签名：规范化网址 + 正文摘要 + 元素名集合，区分同址不同状态（页签切换）。"""
    try:
        text = page.evaluate(
            "() => (document.body ? document.body.innerText : '')"
            ".replace(/\\s+/g, ' ').slice(0, 4000)")
    except Exception:
        text = ""
    names = "|".join(sorted(e.get("name", "") for e in payload.get("elements", [])))
    digest = hashlib.sha256((text + "||" + names).encode("utf-8")).hexdigest()[:16]
    return f"{norm(page.url)}#{digest}"

def goto_resilient(page, url: str) -> None:
    """导航；若被上一个点击未完成的导航打断，等它落地后重试一次。"""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
    except Exception as exc:
        if "interrupted by another navigation" not in str(exc):
            raise
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        page.goto(url, wait_until="domcontentloaded", timeout=20000)

def click_candidate(page, cand: dict) -> bool:
    """先按选择器点，失败再按 DOM 路径点。
    注意：点中慢链接时 Playwright 的 click 会因导航未完成而报超时，但点击其实已生效，
    这种情况下若网址已变化也算成功，不能误判为回放失败。"""
    before = page.url
    sel = cand.get("selector") or ""
    if sel:
        try:
            page.locator(sel).first.click(timeout=2500)
            return True
        except Exception:
            pass
    path = cand.get("path") or []
    if path:
        try:
            clicked = bool(page.evaluate(
                """(path) => {
                  let node = document.body;
                  for (const idx of path) {
                    if (!node || !node.children[idx]) return false;
                    node = node.children[idx];
                  }
                  if (!node) return false;
                  node.click();
                  return true;
                }""", path))
            if clicked:
                return True
        except Exception:
            pass
    page.wait_for_timeout(300)
    return page.url != before

def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as fh:
        cfg = json.load(fh)
    from playwright.sync_api import sync_playwright
    start_url = cfg["start_url"]
    base_origin = origin_of(start_url)
    max_pages = int(cfg.get("max_pages", 30))
    max_depth = int(cfg.get("max_depth", 3))
    with open(cfg["extract_js"], encoding="utf-8") as fh:
        extract_js = fh.read()
    with open(cfg["clickables_js"], encoding="utf-8") as fh:
        clickables_js = fh.read()
    login_done = False
    errors: list[str] = []
    visited_views: set[str] = set()
    tried_clicks: set[str] = set()
    queued_keys: set[str] = set()
    emitted = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        page.on("dialog", lambda d: d.dismiss())
        api_calls: list[str] = []

        def record_api(request) -> None:
            if request.resource_type in ("xhr", "fetch") and origin_of(request.url) == base_origin:
                call = f"{request.method} {urlparse(request.url).path}"
                if call not in api_calls:
                    api_calls.append(call)

        page.on("request", record_api)
        try:
            page.goto(start_url, wait_until="domcontentloaded", timeout=12000)
        except Exception as exc:  # 落地页超时不终止整次抓取，后面还会正式访问
            errors.append(f"{start_url}: {str(exc)[:120]}")
        if cfg.get("username"):
            emit({"__stage__": "正在尝试自动登录…"})
            login_done = try_login(page, cfg["username"], cfg.get("password", ""))
            emit({"__stage__": "自动登录成功，开始逐页抓取" if login_done
                  else "未检测到登录页或登录未成功，继续按未登录状态抓取"})
        landing_url = page.url or start_url
        if landing_url == "about:blank" or origin_of(landing_url) != base_origin:
            landing_url = start_url  # 导航未真正落地（如超时）时回到起始地址正式访问
        try:
            landing_name = (page.title() or "").strip()
        except Exception:
            landing_name = ""
        if not landing_name or landing_name.startswith("Loading "):
            landing_name = urlparse(landing_url).path.rstrip("/").rsplit("/", 1)[-1] or "首页"
        # 队列项：{url: 回放起点网址, path: 点击路径, name: 视图面包屑名}
        queue: list[dict] = [{"url": landing_url, "path": [], "name": landing_name}]
        queued_keys.add(landing_url + "|[]")
        steps = 0
        max_steps = max_pages * 8
        while queue and emitted < max_pages and steps < max_steps:
            item = queue.pop(0)
            steps += 1
            # 先报正在访问哪个视图（长加载时用户也能立刻看到目标），再真正导航
            emit({"__visiting__": item["url"], "__view__": item["name"]})
            api_calls.clear()
            try:
                goto_resilient(page, item["url"])
                settle(page)
                replay_ok = True
                for cand in item["path"]:
                    href = cand.get("href") or ""
                    navigated = False
                    if cand.get("tag") == "a" and href and not href.startswith(("#", "javascript:")):
                        target = urljoin(page.url, href)
                        if origin_of(target) == base_origin:
                            goto_resilient(page, target)  # 真链接直接导航，比模拟点击稳
                            navigated = True
                    if not navigated and not click_candidate(page, cand):
                        replay_ok = False
                        break
                    settle(page)
                if not replay_ok:
                    continue
            except Exception as exc:
                errors.append(f"{item['url']}: {str(exc)[:120]}")
                continue
            if origin_of(page.url) != base_origin:
                continue  # 点出站外了，丢弃该视图
            for other in list(context.pages):  # 关掉点击新开的标签页
                if other is not page:
                    try:
                        other.close()
                    except Exception:
                        pass
            try:
                payload = page.evaluate(extract_js)
            except Exception as exc:
                errors.append(f"{page.url}: 提取失败 {str(exc)[:120]}")
                continue
            signature = view_signature(page, payload)
            if signature in visited_views:
                if api_calls and item["path"]:  # 视图没变但点击触发了接口，同样要留痕
                    emit({"__action__": item["name"], "api_calls": api_calls[:50]})
                continue
            visited_views.add(signature)
            # 先发一张视图截图（带视口尺寸），编排层会把它挂到随后入库的这个视图上，
            # 平台里就能在截图上按编号标记元素、点标记定位元素。
            try:
                import base64 as _b64
                shot = page.screenshot(type="jpeg", quality=62)
                emit({"__shot__": True, "vp": [1280, 800],
                      "image": _b64.b64encode(shot).decode()})
            except Exception:
                pass
            payload["url"] = page.url
            payload["view_name"] = item["name"]
            payload["signature"] = signature
            payload["click_path"] = item["path"]
            payload["api_calls"] = api_calls[:50]
            emit(payload)
            emitted += 1
            if len(item["path"]) >= max_depth:
                continue
            try:
                candidates = page.evaluate(clickables_js)
            except Exception:
                candidates = []
            for cand in candidates[:25]:
                text = (cand.get("text") or "").strip()
                href = cand.get("href") or ""
                if is_danger(text):
                    continue
                if href:
                    if SKIP_PATH.search(urlparse(href).path):
                        continue
                    if urlparse(href).path.lower().endswith(SKIP_EXT):
                        continue
                    abs_href = href if href.startswith("http") else page.url
                    if href.startswith("http") and origin_of(href) != base_origin:
                        continue
                    _ = abs_href
                click_key = signature + "|" + (cand.get("selector") or "") + "|" + text
                if click_key in tried_clicks:
                    continue
                tried_clicks.add(click_key)
                label = text or (urlparse(href).path.rsplit("/", 1)[-1] if href else cand.get("tag", "元素"))
                child = {"url": item["url"], "path": item["path"] + [cand],
                         "name": f"{item['name']} › {label}"[:200]}
                qkey = child["url"] + "|" + json.dumps(child["path"], ensure_ascii=False)
                if qkey in queued_keys:
                    continue
                queued_keys.add(qkey)
                queue.append(child)
        browser.close()
    emit({"__summary__": {"pages": emitted, "login_performed": login_done,
                          "errors": errors[:8]}})

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # 输出一行可读错误给编排层展示，不甩整段堆栈
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(json.dumps({"error": first_line[:300]}, ensure_ascii=False))
