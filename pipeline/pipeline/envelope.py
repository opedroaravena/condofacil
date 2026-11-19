"""Envelope CloudEvents 1.0 (modo estruturado, JSON) — docs/contratos.md e docs/eventos.md."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")
SPECVERSION = "1.0"
CONTENT_TYPE = "application/json"


def formatar_time(dt: datetime) -> str:
    """ISO-8601 com offset no fuso de São Paulo, ex.: 2026-11-19T14:32:05.120574-03:00.

    Mantém microssegundos: `time` vira `ocorrido_em` no analítico e decide a ordem dos
    upserts; truncar em milissegundos criaria empates artificiais.
    """
    if dt.tzinfo is None:
        raise ValueError("ocorrido_em sem fuso")
    return dt.astimezone(TZ).isoformat()


def montar(*, event_id: str, source: str, event_type: str, aggregate_id: str,
           ocorrido_em: datetime, payload_json: str, traceparent: str | None) -> bytes:
    """Monta o valor da mensagem. `payload_json` é o jsonb da outbox já em texto
    (payload::text): é embutido sem decodificar/recodificar, o que poupa CPU no backfill
    e preserva os números exatamente como o Postgres os gerou."""
    cab: dict[str, Any] = {
        "specversion": SPECVERSION,
        "id": str(event_id),
        "source": source,
        "type": event_type,
        "subject": str(aggregate_id),
        "time": formatar_time(ocorrido_em),
        "datacontenttype": CONTENT_TYPE,
        "dataschema": f"condofacil/{event_type}/v1",
    }
    if traceparent:
        cab["traceparent"] = traceparent
    cabecalho = json.dumps(cab, ensure_ascii=False, separators=(",", ":"))
    return (cabecalho[:-1] + ',"data":' + payload_json + "}").encode("utf-8")


def headers(*, event_id: str, event_type: str, source: str, traceparent: str | None) -> list[tuple[str, bytes]]:
    h = [("ce_type", event_type.encode()), ("ce_id", str(event_id).encode()), ("ce_source", source.encode())]
    if traceparent:
        h.append(("traceparent", traceparent.encode()))
    return h


class EnvelopeInvalido(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Evento:
    id: str
    source: str
    type: str
    subject: str | None
    time: datetime
    data: dict[str, Any]
    traceparent: str | None


def parse(valor: bytes | None) -> Evento:
    """Valida e decodifica. Números decimais viram Decimal (valores monetários)."""
    if not valor:
        raise EnvelopeInvalido("mensagem vazia")
    try:
        doc = json.loads(valor, parse_float=Decimal)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise EnvelopeInvalido(f"JSON inválido: {e}") from e
    if not isinstance(doc, dict):
        raise EnvelopeInvalido("envelope não é um objeto JSON")
    if doc.get("specversion") != SPECVERSION:
        raise EnvelopeInvalido(f"specversion inesperado: {doc.get('specversion')!r}")
    for campo in ("id", "source", "type", "time"):
        if not isinstance(doc.get(campo), str) or not doc[campo]:
            raise EnvelopeInvalido(f"campo obrigatório ausente: {campo}")
    try:
        event_id = str(uuid.UUID(doc["id"]))
    except ValueError as e:
        raise EnvelopeInvalido(f"id não é UUID: {doc['id']!r}") from e
    try:
        time = datetime.fromisoformat(doc["time"])
    except ValueError as e:
        raise EnvelopeInvalido(f"time inválido: {doc['time']!r}") from e
    if time.tzinfo is None:
        raise EnvelopeInvalido("time sem offset")
    data = doc.get("data")
    if not isinstance(data, dict):
        raise EnvelopeInvalido("data ausente ou não é objeto")
    return Evento(id=event_id, source=doc["source"], type=doc["type"], subject=doc.get("subject"),
                  time=time, data=data, traceparent=doc.get("traceparent"))
