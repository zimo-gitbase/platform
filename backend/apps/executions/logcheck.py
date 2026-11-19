"""日志断言：在被测服务日志里找证据（错误、异常、关键字），只读尾部。"""
from __future__ import annotations

import os
import re


def check_log(path: str, patterns: list[str], *, tail_bytes: int = 2 * 1024 * 1024,
              max_hits: int = 200) -> dict:
    path = (path or "").strip()
    if not path or not os.path.isfile(path):
        raise ValueError(f"日志文件不存在：{path}")
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > tail_bytes:
            fh.seek(size - tail_bytes)
        text = fh.read().decode("utf-8", errors="replace")
    results = []
    for pat in patterns or []:
        try:
            regex = re.compile(str(pat))
        except re.error as exc:
            results.append({"pattern": pat, "error": f"正则非法：{exc}", "hits": []})
            continue
        hits = []
        for i, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                hits.append({"line": i, "text": line.strip()[:300]})
                if len(hits) >= max_hits:
                    break
        results.append({"pattern": pat, "count": len(hits), "hits": hits[:20]})
    return {"path": path, "size": size, "tail_bytes": min(size, tail_bytes), "results": results}
