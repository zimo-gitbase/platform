"""桌面元素库采集与跨平台 Page Object 代码导出。

支持：
1. 桌面控件树（macOS AXRole/AXTitle/AXIdentifier 或 Windows AutomationId/Name/ControlType）
   入库为 PageObject(platform="macos"|"windows"|"desktop") 与 UiElement；
2. 将任意 PageObject（Web / 移动端 / 桌面端）导出为免手写选择器的 Python / TypeScript
   Page Object 类代码。
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import quote

DESKTOP_PLATFORMS = {"macos", "windows", "desktop"}


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _safe_ident(name: str, index: int) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_]", "_", (name or "").strip()).strip("_").lower()
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"el_{cleaned}" if cleaned else f"element_{index}"
    return cleaned[:48]


def _build_desktop_locators(ctrl: dict, platform: str) -> list[dict]:
    ident = str(ctrl.get("identifier") or ctrl.get("automation_id") or "").strip()
    title = str(ctrl.get("title") or ctrl.get("name") or "").strip()
    role = str(ctrl.get("role") or ctrl.get("control_type") or "Control").strip()
    xpath = str(ctrl.get("xpath") or "").strip()
    locators: list[dict] = []
    if ident:
        locators.append({"strategy": "accessibility id", "value": ident, "score": 95})
    if title:
        locators.append({"strategy": "name", "value": title, "score": 85})
        locators.append({"strategy": "role", "value": f"{role}:{title}", "score": 80})
    if xpath:
        locators.append({"strategy": "xpath", "value": xpath, "score": 60})
    elif role and (ident or title):
        attr = f'@identifier="{ident}"' if ident else f'@title="{title}"'
        locators.append({"strategy": "xpath", "value": f"//{role}[{attr}]", "score": 55})
    return locators


def capture_desktop_elements(
    project,
    controls: list[dict],
    *,
    platform: str = "macos",
    app_name: str = "DesktopApp",
    page_name: str = "",
    source: str = "desktop",
) -> dict:
    """将桌面窗口控件列表采集入库为 PageObject 与 UiElement。"""
    from .models import PageObject, UiElement

    kind = (platform or "macos").strip().lower()
    if kind not in DESKTOP_PLATFORMS:
        raise ValueError(f"不支持的桌面平台：{platform!r}（仅 macos / windows / desktop）")
    if not isinstance(controls, list) or not controls:
        raise ValueError("controls 必须是非空控件数组")

    title = (page_name or app_name or kind).strip()
    url = f"desktop://{kind}/{quote(app_name, safe='')}/{quote(title, safe='')}"
    fp = _fingerprint(f"desktop:{kind}:{app_name}:{title}")
    page, created = PageObject.objects.update_or_create(
        project=project,
        page_fingerprint=fp,
        defaults={
            "url_template": url,
            "title": title,
            "name": title,
            "platform": kind,
            "source": source,
        },
    )

    saved = 0
    for ctrl in controls:
        if not isinstance(ctrl, dict):
            continue
        locators = _build_desktop_locators(ctrl, kind)
        if not locators:
            continue
        best = locators[0]
        el_fp = _fingerprint(f"{best['strategy']}:{best['value']}")
        el_name = str(ctrl.get("name") or ctrl.get("title") or best["value"])[:200]
        semantic = str(ctrl.get("role") or ctrl.get("control_type") or "")[:300]
        UiElement.objects.update_or_create(
            page_object=page,
            fingerprint=el_fp,
            defaults={
                "name": el_name,
                "semantic": semantic,
                "locators": locators,
                "box": ctrl.get("box") or {},
                "source": source,
                "status": "valid",
                "region": str(ctrl.get("region") or ""),
                "covered": False,
            },
        )
        saved += 1

    return {
        "platform": kind,
        "page_id": page.id,
        "page_name": title,
        "created": created,
        "elements": saved,
    }


def export_page_object_code(page, language: str = "python") -> dict:
    """将 PageObject 及其元素导出为免手写选择器的 Page Object 类代码（Python / TypeScript）。"""
    lang = (language or "python").strip().lower()
    raw_cls = re.sub(r"[^0-9A-Za-z]", " ", page.name or page.title or "App").title().replace(" ", "")
    class_name = f"{raw_cls or 'App'}Page"
    elements = list(page.elements.all().order_by("id"))

    entries = []
    used_names: set[str] = set()
    for idx, el in enumerate(elements, 1):
        locs = sorted(el.locators or [], key=lambda x: -x.get("score", 0))
        best = locs[0] if locs else {"strategy": "xpath", "value": "//*"}
        ident = _safe_ident(el.name or best.get("value", ""), idx)
        while ident in used_names:
            ident = f"{ident}_{idx}"
        used_names.add(ident)
        entries.append({
            "ident": ident,
            "name": el.name,
            "strategy": best.get("strategy", "xpath"),
            "value": best.get("value", ""),
        })

    if lang in ("ts", "typescript"):
        lines = [
            f"// Auto-generated Page Object for {page.name or page.title} (platform: {page.platform or 'web'})",
            f"export class {class_name} {{",
            "  constructor(private readonly driver: any) {}",
            "",
        ]
        for item in entries:
            lines.append(
                f"  readonly {item['ident']} = {{ strategy: {item['strategy']!r}, value: {item['value']!r} }};"
            )
        lines.append("}")
        code = "\n".join(lines)
        ext = "ts"
    else:
        lines = [
            f'"""Auto-generated Page Object for {page.name or page.title} (platform: {page.platform or "web"})."""',
            f"class {class_name}:",
            "    def __init__(self, driver):",
            "        self.driver = driver",
            "",
        ]
        for item in entries:
            lines.append(f"    {item['ident'].upper()} = ({item['strategy']!r}, {item['value']!r})")
        if not entries:
            lines.append("    pass")
        code = "\n".join(lines)
        ext = "py"

    return {
        "page_id": page.id,
        "page_name": page.name or page.title,
        "platform": page.platform or "web",
        "class_name": class_name,
        "language": ext,
        "element_count": len(entries),
        "code": code,
    }
