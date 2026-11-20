"""进程内 HTTP 指标（零依赖）：请求计数 + 耗时直方图，输出 Prometheus 文本格式。

对应概念图纸 §2.4 / 生产化缺口「部署与可观测性」：不引入 prometheus_client 等依赖，
只用标准库 ``threading.Lock`` 保护写入，读时复制快照，保证多线程（Django 默认线程
化 dev server、gunicorn 线程 worker、后台任务线程）下计数不丢。

设计约束：

- **标签只有 method / status**：不记录原始路径。否则 ``/api/projects/12`` 这类带 ID
  的路径会变成高基数标签把 Prometheus 打爆，也会把 URL 里的参数（项目 ID、查询串）
  暴露给监控系统。
- **进程级内存计数**：多进程部署时各实例各自计数，由 Prometheus 侧按实例聚合成
  ``sum``；进程重启归零，这是 counter 的正常语义（Prometheus 用 ``rate()`` 处理）。
- ``render_prometheus()`` 输出严格遵循 text exposition format 0.0.4：``# HELP`` /
  ``# TYPE`` + 样本，空注册表输出空字符串（只有注释不算样本）。
"""
from __future__ import annotations

import threading
from typing import Dict, List, Tuple

__all__ = [
    "DEFAULT_BUCKETS",
    "MetricsRegistry",
    "get_registry",
    "record_http_request",
    "inc_http_request",
    "observe_http_duration",
    "render_prometheus",
    "snapshot",
    "reset",
]

# 请求耗时直方图桶（秒）。覆盖本地 SQLite 快路径（几 ms）到慢查询/外部调用（10s+）。
DEFAULT_BUCKETS: Tuple[float, ...] = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0,
)

_Labels = Tuple[str, str]  # (method, status)


def _escape_label(value: str) -> str:
    """Prometheus 标签值转义：反斜杠、双引号、换行。"""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt(value: float) -> str:
    """数字格式化：整数不带小数点，浮点去掉多余尾零。"""
    if value == int(value):
        return str(int(value))
    return repr(round(float(value), 9))


class MetricsRegistry:
    """线程安全的内存指标注册表。只记两类指标：HTTP 计数与耗时直方图。"""

    def __init__(self, buckets: Tuple[float, ...] = DEFAULT_BUCKETS) -> None:
        self.buckets = tuple(sorted({float(b) for b in buckets if float(b) > 0}))
        self._lock = threading.Lock()
        self._requests: Dict[_Labels, int] = {}
        # 值：[耗时总和, 观测次数, 每个桶的累计计数]
        self._duration: Dict[_Labels, List[object]] = {}

    # ---- 写入 -------------------------------------------------------------

    def inc_http_request(self, method: str, status: int | str) -> None:
        """``http_requests_total{method,status}`` 加一。"""
        key = (str(method).upper(), str(status))
        with self._lock:
            self._requests[key] = self._requests.get(key, 0) + 1

    def observe_http_duration(self, method: str, status: int | str, seconds: float) -> None:
        """记录一次请求耗时：累加 sum/count 并落到直方图桶。"""
        key = (str(method).upper(), str(status))
        seconds = max(0.0, float(seconds))
        with self._lock:
            entry = self._duration.get(key)
            if entry is None:
                entry = [0.0, 0, [0] * len(self.buckets)]
                self._duration[key] = entry
            entry[0] = float(entry[0]) + seconds  # type: ignore[operator]
            entry[1] = int(entry[1]) + 1  # type: ignore[call-overload]
            counts = entry[2]  # type: ignore[assignment]
            for idx, upper in enumerate(self.buckets):
                if seconds <= upper:
                    counts[idx] += 1  # type: ignore[index]

    def record_http_request(self, method: str, status: int | str, seconds: float) -> None:
        """一次加锁同时更新计数与耗时，避免两次取锁之间被读到不一致。"""
        key = (str(method).upper(), str(status))
        seconds = max(0.0, float(seconds))
        with self._lock:
            self._requests[key] = self._requests.get(key, 0) + 1
            entry = self._duration.get(key)
            if entry is None:
                entry = [0.0, 0, [0] * len(self.buckets)]
                self._duration[key] = entry
            entry[0] = float(entry[0]) + seconds  # type: ignore[operator]
            entry[1] = int(entry[1]) + 1  # type: ignore[call-overload]
            counts = entry[2]  # type: ignore[assignment]
            for idx, upper in enumerate(self.buckets):
                if seconds <= upper:
                    counts[idx] += 1  # type: ignore[index]

    def reset(self) -> None:
        """清空所有计数（测试与运维排障用；生产正常路径不调用）。"""
        with self._lock:
            self._requests.clear()
            self._duration.clear()

    # ---- 读取 -------------------------------------------------------------

    def snapshot(self) -> dict:
        """返回纯 Python 快照：``{"requests": {("GET","200"): 2}, "duration": {...}}``。"""
        with self._lock:
            requests = dict(self._requests)
            duration = {
                key: (float(entry[0]), int(entry[1]), list(entry[2]))  # type: ignore[arg-type]
                for key, entry in self._duration.items()
            }
        return {"requests": requests, "duration": duration}

    def render_prometheus(self) -> str:
        """渲染为 Prometheus text exposition format（0.0.4）。"""
        with self._lock:
            requests = dict(self._requests)
            duration = {
                key: (float(entry[0]), int(entry[1]), list(entry[2]))  # type: ignore[arg-type]
                for key, entry in self._duration.items()
            }
            buckets = self.buckets

        lines: List[str] = []
        lines.append("# HELP http_requests_total 平台 API 请求总数（按方法与状态码）")
        lines.append("# TYPE http_requests_total counter")
        for (method, status), count in sorted(requests.items()):
            lines.append(
                'http_requests_total{method="%s",status="%s"} %d'
                % (_escape_label(method), _escape_label(status), count)
            )

        lines.append("# HELP http_request_duration_seconds 平台 API 请求耗时（秒）")
        lines.append("# TYPE http_request_duration_seconds histogram")
        for (method, status), (total, count, counts) in sorted(duration.items()):
            method_l, status_l = _escape_label(method), _escape_label(status)
            for idx, upper in enumerate(buckets):
                lines.append(
                    'http_request_duration_seconds_bucket{method="%s",status="%s",le="%s"} %d'
                    % (method_l, status_l, _fmt(upper), counts[idx])
                )
            lines.append(
                'http_request_duration_seconds_bucket{method="%s",status="%s",le="+Inf"} %d'
                % (method_l, status_l, count)
            )
            lines.append(
                'http_request_duration_seconds_sum{method="%s",status="%s"} %s'
                % (method_l, status_l, _fmt(total))
            )
            lines.append(
                'http_request_duration_seconds_count{method="%s",status="%s"} %d'
                % (method_l, status_l, count)
            )
        return "\n".join(lines) + ("\n" if lines else "")


_DEFAULT = MetricsRegistry()


def get_registry() -> MetricsRegistry:
    """全局默认注册表（中间件写入、``/api/metrics`` 读取都用它）。"""
    return _DEFAULT


def record_http_request(method: str, status: int | str, seconds: float) -> None:
    _DEFAULT.record_http_request(method, status, seconds)


def inc_http_request(method: str, status: int | str) -> None:
    _DEFAULT.inc_http_request(method, status)


def observe_http_duration(method: str, status: int | str, seconds: float) -> None:
    _DEFAULT.observe_http_duration(method, status, seconds)


def snapshot() -> dict:
    return _DEFAULT.snapshot()


def render_prometheus() -> str:
    return _DEFAULT.render_prometheus()


def reset() -> None:
    _DEFAULT.reset()
