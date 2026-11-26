import logging
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass
class SteadyStateHypothesis:
    """混沌工程稳态假设阈值定义。"""
    max_error_rate: float = 0.01  # 默认错误率 < 1%
    max_p99_ms: float = 500.0     # 默认 P99 < 500ms

    def evaluate(self, samples: list[dict[str, Any]]) -> dict[str, Any]:
        if not samples:
            return {"passed": False, "error_rate": 1.0, "p99_ms": 0.0, "violations": ["无有效探测样本"]}

        total = len(samples)
        errors = sum(1 for s in samples if not s.get("ok"))
        error_rate = round(errors / total, 4)

        latencies = sorted(float(s.get("latency_ms", 0.0)) for s in samples)
        idx = max(0, min(total - 1, math.ceil(0.99 * total) - 1))
        p99_ms = round(latencies[idx], 1)

        violations: list[str] = []
        if error_rate > self.max_error_rate:
            violations.append(f"错误率 {error_rate:.2%} 超过阈值 {self.max_error_rate:.2%}")
        if p99_ms > self.max_p99_ms:
            violations.append(f"P99 延迟 {p99_ms}ms 超过阈值 {self.max_p99_ms}ms")

        return {
            "passed": len(violations) == 0,
            "total": total,
            "error_rate": error_rate,
            "p99_ms": p99_ms,
            "violations": violations,
        }


def probe_endpoint(url: str, count: int = 10, timeout: float = 5.0) -> list[dict[str, Any]]:
    """对目标接口执行轻量探测，采集延迟与成功/失败样本。"""
    samples: list[dict[str, Any]] = []
    for _ in range(max(1, count)):
        t0 = time.monotonic()
        ok = False
        status = 0
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                status = resp.status
                ok = 200 <= status < 500
        except urllib.error.HTTPError as exc:
            status = exc.code
            ok = exc.code < 500
        except Exception:
            ok = False
        latency_ms = round((time.monotonic() - t0) * 1000, 1)
        samples.append({"ok": ok, "status": status, "latency_ms": latency_ms})
    return samples


def run_steady_state_experiment(
    probe_url: str,
    inject_fn: Callable[[], Any],
    cleanup_fn: Callable[[], Any],
    hypothesis: SteadyStateHypothesis | None = None,
    probe_count: int = 10,
) -> dict[str, Any]:
    """
    标准三段式稳态假设混沌实验：
    1) 注入前校验基线稳态；
    2) 故障注入期间采集指标；
    3) 清理故障后校验稳态是否回归（未回归则判定实验不通过）。
    """
    hyp = hypothesis or SteadyStateHypothesis()
    before = hyp.evaluate(probe_endpoint(probe_url, count=probe_count))
    if not before["passed"]:
        return {
            "passed": False,
            "reason": "注入前基线稳态已不满足，中止实验",
            "before": before,
            "during": None,
            "after": None,
        }

    during = None
    try:
        inject_fn()
        during = hyp.evaluate(probe_endpoint(probe_url, count=probe_count))
    finally:
        try:
            cleanup_fn()
        except Exception as exc:
            logger.warning("清理故障注入代理失败: %s", exc)

    after = hyp.evaluate(probe_endpoint(probe_url, count=probe_count))
    return {
        "passed": after["passed"],
        "reason": "恢复后稳态已回归" if after["passed"] else f"恢复后稳态未回归: {'; '.join(after['violations'])}",
        "before": before,
        "during": during,
        "after": after,
    }
