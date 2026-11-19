"""OpenTelemetry configurado no código (docs/contratos.md).

TracerProvider, MeterProvider e LoggerProvider exportando via OTLP gRPC para
OTEL_EXPORTER_OTLP_ENDPOINT. Com OTEL_SDK_DISABLED=true nada é exportado: os
exportadores nem são importados (economiza memória em testes/dev) e a API do
OTel segue funcionando com os provedores no-op.
"""

from __future__ import annotations

import logging
import os

from opentelemetry import trace

_configurado = False
_provedores: list = []


def _formato_log() -> str:
    return (
        "%(asctime)s %(levelname)s [%(name)s] "
        "[trace_id=%(otelTraceID)s span_id=%(otelSpanID)s] %(message)s"
    )


def configurar(desabilitado: bool) -> None:
    """Idempotente: pode ser chamado mais de uma vez (testes recriam a app)."""
    global _configurado
    if _configurado:
        return
    _configurado = True

    raiz = logging.getLogger()
    raiz.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    if not any(type(h) is logging.StreamHandler for h in raiz.handlers):
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter(_formato_log()))
        raiz.addHandler(h)

    from opentelemetry.instrumentation.logging import LoggingInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

    if desabilitado:
        # Só injeta trace_id/span_id nos registros; nada é exportado
        LoggingInstrumentor().instrument(set_logging_format=False, inject_trace_context=True,
                                         enable_log_auto_instrumentation=False)
        PsycopgInstrumentor().instrument(enable_commenter=False)
        return

    from opentelemetry import metrics
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Resource.create lê OTEL_SERVICE_NAME e OTEL_RESOURCE_ATTRIBUTES
    recurso = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "crm")})

    tp = TracerProvider(resource=recurso)
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tp)

    intervalo = int(os.environ.get("OTEL_METRIC_EXPORT_INTERVAL", "15000"))
    mp = MeterProvider(
        resource=recurso,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=intervalo)],
    )
    metrics.set_meter_provider(mp)

    lp = LoggerProvider(resource=recurso)
    lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(lp)
    _provedores.extend([tp, mp, lp])

    # Instrumentações depois dos provedores globais: elas capturam o provedor ao instrumentar.
    # O handler OTLP de logs é instalado aqui (e não pela instrumentação) para não duplicar
    # quando OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true (valor do compose).
    LoggingInstrumentor().instrument(set_logging_format=False, inject_trace_context=True,
                                     enable_log_auto_instrumentation=False, tracer_provider=tp)
    raiz.addHandler(LoggingHandler(level=logging.INFO, logger_provider=lp))
    PsycopgInstrumentor().instrument(enable_commenter=False, tracer_provider=tp)


def instrumentar_app(app) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    # healthz e estáticos não viram span/métrica (ruído)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,static/.*", exclude_spans=["receive", "send"])


def desligar() -> None:
    for p in _provedores:
        try:
            p.shutdown()
        except Exception:  # pragma: no cover - shutdown em melhor esforço
            logging.getLogger(__name__).exception("falha ao desligar provedor OTel")
    _provedores.clear()


tracer = trace.get_tracer("condofacil.crm")
