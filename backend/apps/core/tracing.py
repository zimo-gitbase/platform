"""OpenTelemetry 分布式追踪集成。

当环境变量 OTEL_EXPORTER_OTLP_ENDPOINT 配置时自动启用 OTLP 导出；
未配置或未安装 opentelemetry 包时优雅降级为 no-op，绝不阻断业务请求。
"""
from __future__ import annotations

from contextlib import contextmanager
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


def setup_tracing() -> bool:
    """初始化 OpenTelemetry TracerProvider。返回是否成功启用。"""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        logger.debug("OTEL_EXPORTER_OTLP_ENDPOINT not set, tracing disabled")
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider()
        exporter = OTLPSpanExporter(endpoint=endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        logger.info("OpenTelemetry tracing enabled -> %s", endpoint)
        return True
    except ImportError:
        logger.warning("opentelemetry packages not installed, tracing disabled")
        return False
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to initialize OpenTelemetry tracing: %s", exc)
        return False


def get_tracer(name: str = "platform"):
    """获取 OpenTelemetry Tracer；若未安装则返回 None。"""
    try:
        from opentelemetry import trace

        return trace.get_tracer(name)
    except ImportError:
        return None


@contextmanager
def trace_span(span_name: str, attributes: dict[str, Any] | None = None):
    """安全创建 trace span 的上下文管理器；无 tracer 时为 no-op。"""
    tracer = get_tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(span_name) as span:
        if attributes and span is not None:
            for k, v in attributes.items():
                try:
                    span.set_attribute(k, v)
                except Exception:  # noqa: BLE001
                    pass
        yield span
