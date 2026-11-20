"""本地化检查：对比项目 locale JSON 的键集合与空翻译，属测试类型“本地化”。

支持目录下成对文件：<lang>.json（如 zh.json/en.json），可嵌套；只做可确定的事实：
missing = 目标语言缺键，untranslated = 目标值与源值完全相同（占位符/数字除外）。
"""
from __future__ import annotations

import json
from pathlib import Path


def _flatten(obj, prefix="") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            out.update(_flatten(v, key))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = "" if obj is None else str(obj)
    return out


def _load(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"读取 {path.name} 失败：{exc}") from exc
    return _flatten(data)


def check_locales(directory: str, source: str = "zh", target: str = "en") -> dict:
    root = Path(directory or "")
    if not root.is_dir():
        raise ValueError(f"locale 目录不存在：{directory}")
    src_path = root / f"{source}.json"
    tgt_path = root / f"{target}.json"
    if not src_path.is_file() or not tgt_path.is_file():
        raise ValueError(f"缺少 {source}.json 或 {target}.json（目录 {root}）")
    src, tgt = _load(src_path), _load(tgt_path)
    missing = sorted(set(src) - set(tgt))
    extra = sorted(set(tgt) - set(src))
    untranslated = sorted(k for k in set(src) & set(tgt)
                          if src[k].strip() and src[k].strip() == tgt[k].strip()
                          and not src[k].strip().isdigit()
                          and "{" not in src[k])
    detail = {"source": source, "target": target, "keys": len(src),
              "missing": missing[:20], "extra": extra[:20],
              "untranslated": untranslated[:20],
              "missing_count": len(missing), "extra_count": len(extra),
              "untranslated_count": len(untranslated)}
    passed = not missing and not extra
    return {"passed": passed, "detail": detail,
            "message": "" if passed else f"缺 {len(missing)} 键、多 {len(extra)} 键"}
