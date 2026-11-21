"""OpenTelemetry tracing 初始化与降级单元测试。"""
from __future__ import annotations

import os
import sys
from types import ModuleType
from unittest import mock

from django.test import SimpleTestCase

from apps.core.tracing import get_tracer, setup_tracing, trace_span


class TracingTest(SimpleTestCase):
    def test_setup_tracing_no_endpoint(self):
        with mock.patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": ""}, clear=False):
            self.assertFalse(setup_tracing())

    def test_setup_tracing_with_mocked_otel(self):
        fake_trace = ModuleType("opentelemetry.trace")
        fake_trace.set_tracer_provider = mock.MagicMock()
        fake_trace.get_tracer = mock.MagicMock(return_value=mock.MagicMock())

        fake_otel = ModuleType("opentelemetry")
        fake_otel.trace = fake_trace

        fake_sdk_trace = ModuleType("opentelemetry.sdk.trace")
        fake_provider = mock.MagicMock()
        fake_sdk_trace.TracerProvider = mock.MagicMock(return_value=fake_provider)

        fake_sdk_export = ModuleType("opentelemetry.sdk.trace.export")
        fake_sdk_export.BatchSpanProcessor = mock.MagicMock()

        fake_otlp_exporter = ModuleType("opentelemetry.exporter.otlp.proto.http.trace_exporter")
        fake_otlp_exporter.OTLPSpanExporter = mock.MagicMock()

        modules = {
            "opentelemetry": fake_otel,
            "opentelemetry.trace": fake_trace,
            "opentelemetry.sdk": ModuleType("opentelemetry.sdk"),
            "opentelemetry.sdk.trace": fake_sdk_trace,
            "opentelemetry.sdk.trace.export": fake_sdk_export,
            "opentelemetry.exporter": ModuleType("opentelemetry.exporter"),
            "opentelemetry.exporter.otlp": ModuleType("opentelemetry.exporter.otlp"),
            "opentelemetry.exporter.otlp.proto": ModuleType("opentelemetry.exporter.otlp.proto"),
            "opentelemetry.exporter.otlp.proto.http": ModuleType("opentelemetry.exporter.otlp.proto.http"),
            "opentelemetry.exporter.otlp.proto.http.trace_exporter": fake_otlp_exporter,
        }
        with mock.patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318/v1/traces"}):
            with mock.patch.dict(sys.modules, modules):
                self.assertTrue(setup_tracing())
                fake_otlp_exporter.OTLPSpanExporter.assert_called_once_with(
                    endpoint="http://localhost:4318/v1/traces"
                )
                fake_trace.set_tracer_provider.assert_called_once_with(fake_provider)

    def test_get_tracer_and_span_fallback_without_otel(self):
        with mock.patch.dict(sys.modules, {"opentelemetry": None}):
            self.assertIsNone(get_tracer("test"))
            with trace_span("test.op", {"k": "v"}) as span:
                self.assertIsNone(span)
