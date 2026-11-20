"""移动端元素库：把 Appium 执行后的 page_source（Android UiAutomator / iOS XCUITest XML）
解析成页面 + 元素 + 稳定 selector 候选，落进 PageObject/UiElement。

设计边界：
- 只解析 XML 文本，不连设备；解析失败抛 MobileSourceError（端点映射 400）。
- selector 候选按平台优先级生成，结构与浏览器侧的 locators 一致：
  [{strategy, value, score}]，最高分排第一，落库指纹按「最高分 selector」去重。
- 复用元素库既有模型：PageObject 用 platform 字段区分移动端页面，UiElement.source 记采集来源。
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

ANDROID_ALIASES = {"android", "uiautomator", "uiautomator2"}
IOS_ALIASES = {"ios", "xcuitest"}

_BOUNDS_RE = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")


class MobileSourceError(ValueError):
    """page_source 无法解析 / 与平台不匹配（端点按 400 返回）。"""


def normalize_platform(platform: str | None) -> str:
    """平台名归一：只认 android / ios，其他（windows/macos 等）不支持元素采集。"""
    value = str(platform or "").strip().lower()
    if value in ANDROID_ALIASES:
        return "android"
    if value in IOS_ALIASES:
        return "ios"
    raise MobileSourceError(f"不支持的移动平台：{platform or '(空)'}（仅 android / ios）")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _bool(value, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() not in ("false", "0", "no")


def _parse_bounds(raw: str) -> dict:
    """Android bounds="[x1,y1][x2,y2]" -> {x, y, w, h}；解析不了给全 0。"""
    m = _BOUNDS_RE.match((raw or "").strip())
    if not m:
        return {"x": 0, "y": 0, "w": 0, "h": 0}
    x1, y1, x2, y2 = (int(v) for v in m.groups())
    return {"x": x1, "y": y1, "w": max(0, x2 - x1), "h": max(0, y2 - y1)}


def _xpath_literal(value: str) -> str:
    """把文本拼进 XPath 谓词：含双引号用单引号，含两者则用 concat。"""
    value = value or ""
    if '"' not in value:
        return f'"{value}"'
    if "'" not in value:
        return f"'{value}'"
    parts = value.split('"')
    inner = ", '\"', ".join(f'"{p}"' for p in parts)
    return f"concat({inner})"


def _system_node(platform: str, attrs: dict, node_type: str) -> bool:
    """系统状态栏/导航栏：不属于被测 App，采集时整棵子树跳过。"""
    if platform == "android":
        package = (attrs.get("package") or "").lower()
        rid = (attrs.get("resource-id") or "").lower()
        return (package == "com.android.systemui"
                or rid.startswith("com.android.systemui")
                or attrs.get("content-desc") == "Notification shade.")
    # iOS：状态栏是独立节点，系统弹窗的 name 也常带 StatusBar
    return (node_type == "XCUIElementTypeStatusBar"
            or (attrs.get("name") or "") == "StatusBar")


def _android_element(attrs: dict, box: dict) -> dict:
    """Android 节点 -> 元素字典；无任何可定位文本/标识时返回空字典（过滤空元素）。"""
    rid = (attrs.get("resource-id") or "").strip()
    text = (attrs.get("text") or "").strip()
    desc = (attrs.get("content-desc") or "").strip()
    cls = (attrs.get("class") or "").strip()
    clickable = _bool(attrs.get("clickable"), default=False)
    if not any((rid, text, desc)) and not clickable:
        return {}
    name = text or desc or rid or cls
    return {"name": name, "type": cls or "android.view.View",
            "text": text, "label": "", "value": (attrs.get("value") or ""),
            "resource_id": rid, "accessibility_id": desc,
            "box": box, "bounds": attrs.get("bounds") or "",
            "enabled": _bool(attrs.get("enabled")), "visible": box["w"] > 0 and box["h"] > 0,
            "clickable": clickable, "platform": "android"}


def _ios_element(attrs: dict, box: dict, node_type: str) -> dict:
    rid = (attrs.get("name") or "").strip()  # XCUITest 的 name 即 accessibility id
    label = (attrs.get("label") or "").strip()
    value = (attrs.get("value") or "").strip()
    node_type = node_type or (attrs.get("type") or "").strip()
    clickable = node_type.endswith("Button") or node_type.endswith("Cell")
    if not any((rid, label, value)) and not clickable:
        return {}
    visible = _bool(attrs.get("visible"), default=True) and box["w"] > 0 and box["h"] > 0
    return {"name": label or rid, "type": node_type or "XCUIElementTypeOther",
            "text": label or value, "label": label, "value": value,
            "resource_id": "", "accessibility_id": rid,
            "box": box, "bounds": "",
            "enabled": _bool(attrs.get("enabled")), "visible": visible,
            "clickable": clickable, "platform": "ios"}


def _android_locators(el: dict, xpath: str) -> list[dict]:
    """Android 优先级：resource-id -> text -> content-desc -> class -> 结构 xpath。"""
    out = []
    if el["resource_id"]:
        out.append({"strategy": "id", "value": el["resource_id"], "score": 95})
    if el["text"]:
        out.append({"strategy": "text", "value": el["text"], "score": 85})
    if el["accessibility_id"]:
        out.append({"strategy": "accessibility id", "value": el["accessibility_id"], "score": 80})
    if el["type"]:
        out.append({"strategy": "class name", "value": el["type"], "score": 60})
    if xpath:
        out.append({"strategy": "xpath", "value": xpath, "score": 40})
    return out


def _ios_locators(el: dict, xpath: str) -> list[dict]:
    """iOS 优先级：accessibility id(name) -> label -> type -> 结构 xpath。"""
    out = []
    if el["accessibility_id"]:
        out.append({"strategy": "accessibility id", "value": el["accessibility_id"], "score": 95})
    if el["label"]:
        out.append({"strategy": "xpath",
                    "value": f"//{el['type']}[@label={_xpath_literal(el['label'])}]", "score": 85})
    if el["type"]:
        out.append({"strategy": "class name", "value": el["type"], "score": 60})
    if xpath:
        out.append({"strategy": "xpath", "value": xpath, "score": 40})
    # 同一 value 只留最高分的一条
    seen, uniq = set(), []
    for cand in out:
        if cand["value"] in seen:
            continue
        seen.add(cand["value"])
        uniq.append(cand)
    return uniq


def _merge_locators(cands: list[dict]) -> list[dict]:
    seen, out = set(), []
    for cand in sorted(cands, key=lambda c: -c.get("score", 0)):
        if not cand.get("value") or cand["value"] in seen:
            continue
        seen.add(cand["value"])
        out.append(cand)
    return out


def parse_mobile_source(xml: str, platform: str, skip_system_ui: bool = True,
                        include_empty: bool = False) -> dict:
    """解析 page_source。

    返回 {platform, root, elements:[{name,type,text,label,value,resource_id,
    accessibility_id,box,bounds,enabled,visible,clickable,locators}],
    count, skipped:{empty,system}}；解析失败或平台不匹配抛 MobileSourceError。
    """
    kind = normalize_platform(platform)
    raw = (xml or "").strip()
    if not raw:
        raise MobileSourceError("xml 为空")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise MobileSourceError(f"XML 解析失败：{exc}") from exc

    root_tag = _local(root.tag)
    looks_ios = root_tag.startswith("XCUIElementType") or root_tag == "AppiumAUT" \
        or any(_local(n.tag).startswith("XCUIElementType") for n in root.iter())
    if kind == "android":
        if root_tag != "hierarchy":
            if looks_ios:
                raise MobileSourceError("XML 与 platform 不匹配：这是 iOS XCUITest 源码，platform 应为 ios")
            raise MobileSourceError(
                f"不是 Android UiAutomator 源码（根节点应为 hierarchy，实际 {root_tag}）")
    elif not looks_ios:
        raise MobileSourceError(f"不是 iOS XCUITest 源码（根节点 {root_tag} 不含 XCUIElementType）")

    elements: list[dict] = []
    skipped = {"empty": 0, "system": 0}

    def walk(node, path: list[str], idx: int | None = None, is_root: bool = False):
        tag = _local(node.tag)
        attrs = dict(node.attrib)
        if kind == "ios":
            node_type = (attrs.get("type") or tag).strip() or tag
        else:
            node_type = (attrs.get("class") or tag).strip() or tag
        if skip_system_ui and _system_node(kind, attrs, node_type):
            skipped["system"] += 1
            return
        my_path = path + [f"{node_type}[{idx}]"] if idx else path + [node_type]
        if kind == "android":
            box = _parse_bounds(attrs.get("bounds") or "")
            el = _android_element(attrs, box)
        else:
            box = {"x": _int(attrs.get("x")), "y": _int(attrs.get("y")),
                   "w": _int(attrs.get("width")), "h": _int(attrs.get("height"))}
            el = _ios_element(attrs, box, node_type)
        if el:
            xpath = "//" + "/".join(my_path)
            el["locators"] = _merge_locators(
                _android_locators(el, xpath) if kind == "android" else _ios_locators(el, xpath))
            elements.append(el)
        elif not include_empty and not is_root:  # 根节点不是元素，不计入空元素
            skipped["empty"] += 1
        counter: dict[str, int] = {}
        for child in list(node):
            ctag = _local(child.tag)
            cattrs = dict(child.attrib)
            ctype = ((cattrs.get("type") or ctag) if kind == "ios" else (cattrs.get("class") or ctag)) \
                .strip() or ctag
            counter[ctype] = counter.get(ctype, 0) + 1
            walk(child, my_path, counter[ctype])

    walk(root, [], is_root=True)
    return {"platform": kind, "root": root_tag, "elements": elements,
            "count": len(elements), "skipped": skipped}


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def capture_mobile_source(project, xml: str, platform: str, page_name: str = "",
                          source: str = "appium", skip_system_ui: bool = True) -> dict:
    """解析并落库：按 (platform, page_name) 建/更新 PageObject，元素按 selector 去重更新。

    返回 {platform, page_id, page_name, created, elements, skipped}。
    """
    from .models import PageObject, UiElement

    parsed = parse_mobile_source(xml, platform, skip_system_ui=skip_system_ui)
    kind = parsed["platform"]
    name = (page_name or "").strip() or kind
    url = f"mobile://{kind}/{quote(name, safe='')}"
    page_key = f"mobile:{kind}:{name}"
    fingerprint = _fingerprint(page_key)
    page, created = PageObject.objects.get_or_create(
        project=project, page_fingerprint=fingerprint,
        defaults={"url_template": url, "title": name, "name": name,
                  "platform": kind, "source": source})
    changed = []
    for field, value in (("url_template", url), ("title", name), ("name", name),
                         ("platform", kind), ("source", source)):
        if getattr(page, field) != value:
            setattr(page, field, value)
            changed.append(field)
    if changed:
        page.save(update_fields=changed)

    count = 0
    for el in parsed["elements"]:
        locators = el.get("locators") or []
        if not locators:
            continue
        best = locators[0]
        fp = _fingerprint(f"{best['strategy']}:{best['value']}")
        UiElement.objects.update_or_create(
            page_object=page, fingerprint=fp,
            defaults={"name": (el.get("name") or best["value"])[:200],
                      "semantic": (el.get("text") or el.get("label") or "")[:300],
                      "locators": locators, "source": source, "status": "valid",
                      "box": el.get("box") or {}, "region": "", "covered": False})
        count += 1
    return {"platform": kind, "page_id": page.id, "page_name": name,
            "created": created, "elements": count, "skipped": parsed["skipped"]}
