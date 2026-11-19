import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from pipeline import envelope
from pipeline.config import parse_sources, parse_topics


def test_parse_sources_tolera_espacos_e_quebras():
    raw = (" condoadmin=postgresql://u:p@h:5432/condoadmin,\n   crm=postgresql://u:p@h/crm?sslmode=disable , ")
    assert parse_sources(raw) == [("condoadmin", "postgresql://u:p@h:5432/condoadmin"),
                                  ("crm", "postgresql://u:p@h/crm?sslmode=disable")]


@pytest.mark.parametrize("raw", ["", "semigual", "=dsn", "a=x,a=y"])
def test_parse_sources_invalido(raw):
    with pytest.raises(ValueError):
        parse_sources(raw)


def test_parse_topics_com_prefixo():
    assert parse_topics("a.b, c.d,", "t1.") == ["t1.a.b", "t1.c.d"]


def test_envelope_cloudevents_exato():
    eid = str(uuid.uuid4())
    quando = datetime(2026, 11, 19, 17, 32, 5, 120000, tzinfo=timezone.utc)
    bruto = envelope.montar(event_id=eid, source="condoadmin", event_type="chamado.status_alterado",
                            aggregate_id="48213", ocorrido_em=quando, payload_json='{"valor": 10.50, "a": 1}',
                            traceparent="00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")
    doc = json.loads(bruto)
    assert list(doc) == ["specversion", "id", "source", "type", "subject", "time", "datacontenttype",
                         "dataschema", "traceparent", "data"]
    assert doc["specversion"] == "1.0" and doc["id"] == eid and doc["subject"] == "48213"
    assert doc["time"] == "2026-11-19T14:32:05.120000-03:00"
    assert doc["datacontenttype"] == "application/json"
    assert doc["dataschema"] == "condofacil/chamado.status_alterado/v1"
    assert b'"valor": 10.50' in bruto  # payload embutido sem recodificar
    ev = envelope.parse(bruto)
    assert ev.data["valor"] == Decimal("10.50") and ev.time == quando


def test_envelope_sem_traceparent_omite_campo_e_header():
    bruto = envelope.montar(event_id=str(uuid.uuid4()), source="crm", event_type="interacao.registrada",
                            aggregate_id="x", ocorrido_em=datetime.now(timezone.utc), payload_json="{}",
                            traceparent=None)
    assert "traceparent" not in json.loads(bruto)
    hs = envelope.headers(event_id="1", event_type="t", source="crm", traceparent=None)
    assert [k for k, _ in hs] == ["ce_type", "ce_id", "ce_source"]


@pytest.mark.parametrize("valor", [
    None, b"", b"nao-json", b"[]", b'{"specversion":"0.3"}',
    b'{"specversion":"1.0","id":"nao-uuid","source":"s","type":"t","time":"2026-01-01T00:00:00Z","data":{}}',
    b'{"specversion":"1.0","id":"8d0c5b8e-6f1e-4d7a-9a51-2f0f6c1b9e10","source":"s","type":"t","time":"2026-01-01T00:00:00","data":{}}',
    b'{"specversion":"1.0","id":"8d0c5b8e-6f1e-4d7a-9a51-2f0f6c1b9e10","source":"s","type":"t","time":"2026-01-01T00:00:00Z","data":[]}',
    b"\xff\xfe",
])
def test_envelope_invalido(valor):
    with pytest.raises(envelope.EnvelopeInvalido):
        envelope.parse(valor)
