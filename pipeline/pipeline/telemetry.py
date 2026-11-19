"""OpenTelemetry configurado no código (sem opentelemetry-instrument), igual aos demais
serviços: TracerProvider, MeterProvider e LoggerProvider com OTLP gRPC para
OTEL_EXPORTER_OTLP_ENDPOINT. Com OTEL_SDK_DISABLED=true nada é exportado: a API do
OTel devolve instrumentos no-op e o código segue igual.
"""
from __future__ import annotations

import logging
import os

from opentelemetry import metrics, trace

log = logging.getLogger(__name__)
_providers: list = []


def _sdk_desligado() -> bool:
    return os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true"


def setup(servico_padrao: str) -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # librdkafka e o exportador gRPC são verbosos em INFO
    logging.getLogger("opentelemetry").setLevel(logging.WARNING)
    if _sdk_desligado():
        log.info("OTEL_SDK_DISABLED=true: telemetria desligada")
        return

    # Imports tardios: com o SDK desligado não carregamos gRPC/protobuf (memória).
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    attrs = {} if os.getenv("OTEL_SERVICE_NAME") else {"service.name": servico_padrao}
    resource = Resource.create(attrs)  # lê OTEL_SERVICE_NAME e OTEL_RESOURCE_ATTRIBUTES

    tp = TracerProvider(resource=resource)
    # Fila menor que o padrão (2048): no backfill o consumer gera ~3 mil spans/s e a
    # fila cheia custava ~15 MB de RSS. Excedente é descartado (contado pelo SDK).
    tp.add_span_processor(BatchSpanProcessor(
        OTLPSpanExporter(),
        max_queue_size=int(os.getenv("OTEL_BSP_MAX_QUEUE_SIZE") or 512),
        max_export_batch_size=int(os.getenv("OTEL_BSP_MAX_EXPORT_BATCH_SIZE") or 256),
    ))
    trace.set_tracer_provider(tp)

    # Intervalo vem de OTEL_METRIC_EXPORT_INTERVAL (15 s no compose)
    mp = MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
    metrics.set_meter_provider(mp)

    lp = LoggerProvider(resource=resource)
    lp.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(lp)
    # O handler do OTel anexa trace_id/span_id do contexto atual a cada registro.
    logging.getLogger().addHandler(LoggingHandler(level=logging.INFO, logger_provider=lp))

    _providers.extend([tp, mp, lp])


def shutdown() -> None:
    for p in _providers:
        try:
            p.shutdown()
        except Exception:  # noqa: BLE001 - shutdown nunca deve impedir a saída
            log.warning("falha ao encerrar provider %s", type(p).__name__, exc_info=True)
    _providers.clear()
