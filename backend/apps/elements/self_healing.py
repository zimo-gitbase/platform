import json
import logging
import os
import re
import urllib.request
from typing import Any, Callable

logger = logging.getLogger(__name__)


def _call_magpie_llm(prompt: str) -> str:
    base = (os.environ.get("MAGPIE_API_BASE") or "http://127.0.0.1:3425/v1").rstrip("/")
    key = os.environ.get("MAGPIE_API_KEY") or ""
    model = os.environ.get("MAGPIE_MODEL") or "gpt-4o-mini"
    if not key:
        raise RuntimeError("未配置 MAGPIE_API_KEY")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是 UI 自动化自愈专家。只输出一个最稳健的 Playwright CSS/文本选择器，不要多余解释。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip().strip("`")


def _heuristic_match(element_semantics: dict[str, Any], dom_snapshot: str) -> str | None:
    """当大模型不可用时，基于历史元素语义在 DOM 快照中做启发式匹配。"""
    text = (element_semantics.get("text") or element_semantics.get("name") or "").strip()
    test_id = (element_semantics.get("data_testid") or "").strip()
    aria_label = (element_semantics.get("aria_label") or "").strip()

    if test_id and test_id in dom_snapshot:
        return f'[data-testid="{test_id}"]'
    if aria_label and aria_label in dom_snapshot:
        return f'[aria-label="{aria_label}"]'
    if text:
        escaped = re.escape(text)
        if re.search(rf">\s*{escaped}\s*<", dom_snapshot):
            return f'text="{text}"'
    return None


def heal_selector(
    failed_selector: str,
    element_semantics: dict[str, Any],
    dom_snapshot: str,
    llm_fn: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """
    AI Self-Healing：当 Playwright 选择器失效时，结合当前 DOM 快照与历史元素语义定位新选择器。
    优先使用大模型，不可用时自动降级为启发式匹配。
    """
    snippet = (dom_snapshot or "")[:6000]
    prompt = (
        f"原选择器已失效：{failed_selector}\n"
        f"历史元素语义：{json.dumps(element_semantics, ensure_ascii=False)}\n"
        f"当前页面 DOM 快照片段：\n{snippet}\n\n"
        "请给出一个最可能匹配该元素的新 Playwright 选择器："
    )
    try:
        fn = llm_fn or _call_magpie_llm
        candidate = fn(prompt)
        if candidate and candidate != failed_selector:
            return {
                "healed": True,
                "old_selector": failed_selector,
                "new_selector": candidate,
                "strategy": "llm",
                "confidence": 0.85,
            }
    except Exception as exc:
        logger.info("LLM 自愈不可用，降级启发式匹配: %s", exc)

    fallback = _heuristic_match(element_semantics, snippet)
    if fallback and fallback != failed_selector:
        return {
            "healed": True,
            "old_selector": failed_selector,
            "new_selector": fallback,
            "strategy": "heuristic",
            "confidence": 0.65,
        }
    return {
        "healed": False,
        "old_selector": failed_selector,
        "new_selector": None,
        "strategy": "none",
        "confidence": 0.0,
    }


def heal_and_update_element(element_id: int, dom_snapshot: str) -> dict[str, Any]:
    """定位新选择器并自动写回元素库。"""
    from apps.elements.models import UIElement  # 延迟导入

    elem = UIElement.objects.filter(id=element_id).first()
    if not elem:
        return {"healed": False, "error": f"元素 {element_id} 不存在"}

    semantics = {
        "name": getattr(elem, "name", ""),
        "text": getattr(elem, "text", ""),
        "tag": getattr(elem, "tag", ""),
    }
    res = heal_selector(elem.selector, semantics, dom_snapshot)
    if res.get("healed") and res.get("new_selector"):
        elem.selector = res["new_selector"]
        elem.save(update_fields=["selector"])
    return res
