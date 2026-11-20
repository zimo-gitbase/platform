#!/usr/bin/env python3
"""平台自身压测脚本（纯标准库：urllib / threading / statistics）。

用法：
    python tools/loadtest.py --base-url http://127.0.0.1:8000 \
        --paths /api/health/,/api/projects/ --concurrency 10 --duration 10

输出：JSON（每路径 count/avg_ms/p50/p95/p99/rps/errors）+ 结束时终端汇总。

说明：这是“平台自身质量”的轻量压测，不做真实大仓库/多项目并发建模，
      也不替代 k6 的全量场景压测（见 docs/platform-performance.md）。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_PATHS = "/api/health/,/api/projects/"
DEFAULT_CONCURRENCY = 10
DEFAULT_DURATION = 10


def percentile(sorted_values, pct: float) -> float:
    """最近秩法（nearest-rank）百分位，不需要 numpy。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(float(sorted_values[0]), 2)
    rank = int(round((pct / 100.0) * (len(sorted_values) - 1)))
    rank = max(0, min(rank, len(sorted_values) - 1))
    return round(float(sorted_values[rank]), 2)


def url_for(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + (path if path.startswith("/") else "/" + path)


def one_request(url: str, timeout: float = 10.0) -> tuple[float, int | None, str]:
    """发一次 GET，返回 (耗时毫秒, HTTP 状态码, 错误信息)。"""
    started = time.perf_counter()
    status = None
    error = ""
    try:
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": "platform-loadtest/1.0",
                                              "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            resp.read(64)  # 读一点确保连接完成，但不把大响应读进内存
    except urllib.error.HTTPError as exc:  # 4xx/5xx 也算错误
        status = exc.code
        error = f"HTTP {exc.code}"
    except Exception as exc:  # 连接失败/超时/协议错误
        error = f"{type(exc).__name__}: {exc}"
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if error == "" and status is not None and status >= 400:
        error = f"HTTP {status}"
    return elapsed_ms, status, error


class PathStat:
    def __init__(self, path: str):
        self.path = path
        self.latencies: list[float] = []
        self.errors = 0
        self.status_counts: dict[str, int] = {}

    def add(self, elapsed_ms: float, status, error: str):
        self.latencies.append(elapsed_ms)
        key = "ERR" if status is None else str(status)
        self.status_counts[key] = self.status_counts.get(key, 0) + 1
        if error:
            self.errors += 1

    def merge(self, other: "PathStat"):
        self.latencies.extend(other.latencies)
        self.errors += other.errors
        for key, count in other.status_counts.items():
            self.status_counts[key] = self.status_counts.get(key, 0) + count

    def to_dict(self, window_seconds: float) -> dict:
        ordered = sorted(self.latencies)
        count = len(ordered)
        window = window_seconds if window_seconds > 0 else 1e-9
        return {
            "count": count,
            "avg_ms": round(sum(ordered) / count, 2) if count else 0.0,
            "p50": percentile(ordered, 50),
            "p95": percentile(ordered, 95),
            "p99": percentile(ordered, 99),
            "rps": round(count / window, 2),
            "errors": self.errors,
            "status_counts": dict(sorted(self.status_counts.items())),
        }


def worker(paths, base_url, deadline, results: list, lock, index: int):
    """一个并发连接：轮流打各路径，直到 deadline。结果写进 results[index-1]。"""
    local = {p: PathStat(p) for p in paths}
    i = index
    while time.perf_counter() < deadline:
        path = paths[i % len(paths)]
        i += 1
        elapsed_ms, status, error = one_request(url_for(base_url, path))
        local[path].add(elapsed_ms, status, error)
    with lock:
        results.append(local)


def run(base_url: str, paths: list[str], concurrency: int, duration: float) -> dict:
    started = time.perf_counter()
    deadline = started + duration
    results: list[dict] = []
    lock = threading.Lock()
    threads = [threading.Thread(target=worker,
                                args=(paths, base_url, deadline, results, lock, idx + 1),
                                daemon=True)
               for idx in range(concurrency)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    window = time.perf_counter() - started

    merged = {p: PathStat(p) for p in paths}
    for local in results:
        for path, stat in local.items():
            merged[path].merge(stat)

    per_path = {p: merged[p].to_dict(window) for p in paths}
    total_count = sum(v["count"] for v in per_path.values())
    total_errors = sum(v["errors"] for v in per_path.values())
    all_latencies = sorted(lat for stat in merged.values() for lat in stat.latencies)
    summary = {
        "requests": total_count,
        "errors": total_errors,
        "error_rate": round(total_errors / total_count, 4) if total_count else 0.0,
        "rps": round(total_count / window, 2) if window > 0 else 0.0,
        "avg_ms": round(sum(all_latencies) / len(all_latencies), 2) if all_latencies else 0.0,
        "p95": percentile(all_latencies, 95),
        "p99": percentile(all_latencies, 99),
        "wall_seconds": round(window, 2),
    }
    return {"base_url": base_url, "concurrency": concurrency,
            "duration_s": duration, "paths": per_path, "summary": summary}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="平台自身轻量压测（纯标准库）：按路径统计延迟分位与 RPS")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                        help=f"目标地址，默认 {DEFAULT_BASE_URL}")
    parser.add_argument("--paths", default=DEFAULT_PATHS,
                        help=f"逗号分隔的路径列表，默认 {DEFAULT_PATHS}")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY,
                        help=f"并发连接数，默认 {DEFAULT_CONCURRENCY}")
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION,
                        help=f"压测时长（秒），默认 {DEFAULT_DURATION}")
    args = parser.parse_args(argv)

    paths = [p.strip() for p in str(args.paths).split(",") if p.strip()]
    if not paths:
        parser.error("--paths 不能为空")
    concurrency = max(1, int(args.concurrency))
    duration = max(0.5, float(args.duration))

    result = run(args.base_url, paths, concurrency, duration)
    print(json.dumps(result, ensure_ascii=False, indent=2))

    summary = result["summary"]
    print("\n=== 压测汇总 ===", file=sys.stderr)
    print(f"目标: {result['base_url']}  并发: {concurrency}  时长: {duration}s", file=sys.stderr)
    for path, stat in result["paths"].items():
        print(f"{path:<28} count={stat['count']:<6} avg={stat['avg_ms']:>8.2f}ms "
              f"p50={stat['p50']:>8.2f} p95={stat['p95']:>8.2f} p99={stat['p99']:>8.2f} "
              f"rps={stat['rps']:>7.2f} errors={stat['errors']}", file=sys.stderr)
    print(f"总计: {summary['requests']} 请求 / {summary['wall_seconds']}s, "
          f"rps={summary['rps']}, 错误率={summary['error_rate']:.2%}, "
          f"p95={summary['p95']}ms p99={summary['p99']}ms", file=sys.stderr)
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
