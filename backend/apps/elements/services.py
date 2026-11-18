"""元素库 -> UI 用例：把元素库里的定位转成 PO 代码并生成用例（插件闭环）。"""
from __future__ import annotations
import re

def _safe_name(name: str, idx: int) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_]", "_", name or "")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"el_{idx}_{cleaned}"
    return cleaned[:60]

def _locator_of(el) -> str:
    locators = el.locators or []
    if not locators:
        return ""
    best = max(locators, key=lambda x: x.get("score", 0))
    strategy, value = best.get("strategy", "css"), best.get("value", "")
    if strategy == "xpath":
        return f"xpath={value}"
    if strategy == "text":
        return f"text={value}"
    if strategy == "testid":
        return f'[data-testid="{value}"]'
    if strategy == "id":
        return value if value.startswith("#") else f"#{value}"
    return value

def elements_for_code(elements) -> list[dict]:
    rows = []
    for i, el in enumerate(elements):
        locator = _locator_of(el)
        if locator:
            rows.append({"name": _safe_name(el.name, i), "locator": locator,
                         "semantic": el.semantic or "", "locators": el.locators or []})
    return rows
def upsert_page_elements(project, url: str, title: str, elements: list[dict],
                         name: str = "", page_key: str = "", click_path=None,
                         source: str = "extension") -> int:
    """把一个页面/视图的元素幂等写入元素库（插件同步与自动爬取共用）。
    page_key 是视图的唯一键：普通页面用网址，SPA 视图用「网址#内容签名」，
    保证不同视图各成一页、互不混杂。"""
    import hashlib
    from .models import PageObject, UiElement

    def _fp(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]

    page, created = PageObject.objects.get_or_create(
        project=project, page_fingerprint=_fp(page_key or url),
        defaults={"url_template": url, "title": title or "", "name": name or "",
                  "click_path": click_path or []})
    if not created:
        changed = []
        if url and page.url_template != url:
            page.url_template = url
            changed.append("url_template")
        if title and page.title != title:
            page.title = title
            changed.append("title")
        if name and page.name != name:
            page.name = name
            changed.append("name")
        if click_path is not None and page.click_path != click_path:
            page.click_path = click_path
            changed.append("click_path")
        if changed:
            page.save(update_fields=changed)
    count = 0
    for el in elements or []:
        locators = el.get("locators", [])
        fp = _fp((el.get("name", "") or "") + "|" + (locators[0]["value"] if locators else ""))
        UiElement.objects.update_or_create(
            page_object=page, fingerprint=fp,
            defaults={"name": (el.get("name", "") or "")[:200],
                      "semantic": (el.get("semantic", "") or "")[:300],
                      "locators": locators, "source": source, "status": "valid",
                      "region": (el.get("region", "") or "")[:20],
                      "covered": bool(el.get("covered")),
                      "box": el.get("box") or {}})
        count += 1
    return count


def set_page_shot(project, page_key: str, image_b64: str, vp) -> None:
    """把抓取时的视图截图挂到对应 PageObject 上（按结构身份查页）。"""
    if not image_b64:
        return
    import hashlib
    from .models import PageObject
    fingerprint = hashlib.sha256(page_key.encode("utf-8")).hexdigest()[:32]
    PageObject.objects.filter(project=project, page_fingerprint=fingerprint).update(
        shot_data=image_b64, shot_vp=vp or [])
