import logging
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_SHARED_PREFIXES = (
    "backend/apps/core/",
    "backend/config/",
    "requirements",
    "package.json",
    "docker-compose.yml",
    "src/common/",
    "src/utils/",
)


def _is_shared_change(changed_files: list[str], shared_prefixes: tuple[str, ...]) -> bool:
    for f in changed_files:
        norm = f.replace("\\", "/").lstrip("./")
        if any(norm.startswith(p) or p in norm for p in shared_prefixes):
            return True
    return False


def _is_p0_smoke(tc: dict[str, Any]) -> bool:
    tags = [str(t).lower() for t in (tc.get("tags") or [])]
    priority = str(tc.get("priority") or "").upper()
    return priority == "P0" or "p0" in tags or "smoke" in tags


def select_impacted_testcases(
    changed_files: list[str],
    all_testcases: list[dict[str, Any]],
    file_to_keywords: dict[str, list[str]] | None = None,
    shared_prefixes: tuple[str, ...] = DEFAULT_SHARED_PREFIXES,
) -> dict[str, Any]:
    """
    PR 级精准回归（TIA）组合拳：
    1) 公共模块/配置变更 -> 自动扩圈为全量回归；
    2) 业务模块变更 -> 精准命中受影响用例 + 强制并入 P0/smoke 核心冒烟用例兜底。
    """
    if not changed_files or _is_shared_change(changed_files, shared_prefixes):
        return {
            "strategy": "full_fallback",
            "reason": "命中公共基础模块或无变更文件清单，自动扩圈为全量回归",
            "selected_ids": [tc["id"] for tc in all_testcases],
            "count": len(all_testcases),
            "total": len(all_testcases),
        }

    keywords: set[str] = set()
    mapping = file_to_keywords or {}
    for f in changed_files:
        if f in mapping:
            keywords.update(k.lower() for k in mapping[f])
        # 自动提取文件名/目录名作为弱匹配关键词
        parts = [p.lower() for p in f.replace("\\", "/").split("/") if p and not p.endswith(".py") and not p.endswith(".ts")]
        keywords.update(parts)

    selected: list[dict[str, Any]] = []
    seen_ids: set[Any] = set()
    for tc in all_testcases:
        tc_id = tc.get("id")
        if tc_id in seen_ids:
            continue
        is_p0 = _is_p0_smoke(tc)
        haystack = " ".join([
            str(tc.get("title") or ""),
            str(tc.get("url") or ""),
            " ".join(str(t) for t in (tc.get("tags") or [])),
        ]).lower()
        is_impacted = any(kw in haystack for kw in keywords if len(kw) >= 3)
        if is_p0 or is_impacted:
            seen_ids.add(tc_id)
            selected.append(tc)

    return {
        "strategy": "tia_plus_p0",
        "reason": "精准命中受影响用例 + P0 核心冒烟兜底",
        "selected_ids": [tc["id"] for tc in selected],
        "count": len(selected),
        "total": len(all_testcases),
    }


def build_nightly_full_plan(all_testcases: list[dict[str, Any]]) -> dict[str, Any]:
    """夜间全量回归计划（错峰执行 100% 用例）。"""
    return {
        "strategy": "nightly_full",
        "selected_ids": [tc["id"] for tc in all_testcases],
        "count": len(all_testcases),
    }
