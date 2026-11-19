"""OpenTelemetry configurado no código (docs/contratos.md).

TracerProvider, MeterProvider e LoggerProvider com exportadores OTLP gRPC para
OTEL_EXPORTER_OTLP_ENDPOINT; service.name de OTEL_SERVICE_NAME. Instrumenta
django, psycopg e logging. Com OTEL_SDK_DISABLED=true nada é importado nem
exportado (economiza ~25 MB por worker em teste/dev).

Chamado no wsgi.py, que o gunicorn importa em cada worker depois do fork (sem
--preload), então as threads de exportação nascem no processo certo.
"""

import logging
import os

_configurado = False


def configurar_telemetria():
    global _configurado
    if _configurado or os.environ.get("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return
    _configurado = True

    from opentelemetry import _logs, metrics, trace
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.instrumentation.logging import LoggingInstrumentor
    from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Resource.create lê OTEL_SERVICE_NAME e OTEL_RESOURCE_ATTRIBUTES.
    recurso = Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "condoadmin")})

    tracer_provider = TracerProvider(resource=recurso)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)

    leitor = PeriodicExportingMetricReader(OTLPMetricExporter())  # OTEL_METRIC_EXPORT_INTERVAL
    metrics.set_meter_provider(MeterProvider(resource=recurso, metric_readers=[leitor]))

    logger_provider = LoggerProvider(resource=recurso)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    _logs.set_logger_provider(logger_provider)
    handler = LoggingHandler(level=logging.INFO, logger_provider=logger_provider)
    from condoadmin.logs import ContextoFilter, SanearAtributosFilter

    handler.addFilter(ContextoFilter())
    handler.addFilter(SanearAtributosFilter())
    logging.getLogger().addHandler(handler)

    # Injeta otelTraceID/otelSpanID nos registros (correlação Loki ↔ Tempo).
    LoggingInstrumentor().instrument(set_logging_format=False)
    # Com OTEL_SEMCONV_STABILITY_OPT_IN=http, gera http.server.request.duration (s).
    DjangoInstrumentor().instrument(excluded_urls="healthz,static")
    PsycopgInstrumentor().instrument(enable_commenter=False, skip_dep_check=True)
