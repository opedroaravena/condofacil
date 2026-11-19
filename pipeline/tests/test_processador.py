"""Processador do consumer com mensagens falsas (sem Kafka) e banco de teste real."""
import json
import os
import uuid

import pytest

from pipeline import consumer, envelope

from .conftest import T0, evento, snapshot_chamado, transicao


class Msg:
    def __init__(self, valor, offset, topic="t.condoadmin.chamados", partition=0, headers=None):
        self._v, self._o, self._t, self._p, self._h = valor, offset, topic, partition, headers or []

    def value(self): return self._v
    def key(self): return b"101"
    def offset(self): return self._o
    def topic(self): return self._t
    def partition(self): return self._p
    def headers(self): return self._h
    def error(self): return None


class FakeDLQ:
    def __init__(self): self.enviadas = []
    def produce(self, topic, key, value, headers): self.enviadas.append((topic, value, dict(headers)))
    def flush(self, _t): return 0


def bruto(tipo, data, quando=T0, eid=None):
    return envelope.montar(event_id=eid or str(uuid.uuid4()), source="condoadmin", event_type=tipo,
                           aggregate_id="101", ocorrido_em=quando, payload_json=json.dumps(data), traceparent=None)


@pytest.fixture
def proc(db):
    dsn = os.getenv("PIPELINE_TEST_ANALYTICS_DSN", "postgresql://analytics_writer:dev@localhost:54329/pipe_analytics")
    p = consumer.Processador(dsn, FakeDLQ(), "t.dlq.analytics", espera_tentativa=0)
    yield p
    p.fechar()


def test_lote_ok_duplicata_e_tipo_desconhecido(proc, db):
    eid = str(uuid.uuid4())
    m1 = Msg(bruto("chamado.criado", snapshot_chamado(), eid=eid), 0)
    m2 = Msg(bruto("chamado.criado", snapshot_chamado(), eid=eid), 1)       # mesma id = duplicata
    m3 = Msg(bruto("morador.atualizado", {"morador_id": 1}), 2)
    assert proc.processar_lote([m1, m2, m3]) == {"processado": 1, "duplicado": 1, "ignorado": 1, "rejeitado": 0}
    # reprocessar o mesmo offset (ex.: crash entre COMMIT e commit do offset)
    assert proc.processar_lote([m1])["duplicado"] == 1
    assert db.execute("SELECT count(*) FROM eventos_recebidos").fetchone()[0] == 2
    assert db.execute("SELECT count(*) FROM fato_chamados").fetchone()[0] == 1


def test_mensagem_invalida_vai_para_dlq_e_o_resto_do_lote_segue(proc, db):
    boas = [Msg(bruto("chamado.criado", snapshot_chamado()), 10),
            Msg(bruto("chamado.status_alterado", dict(snapshot_chamado(status="em_triagem"),
                status_anterior="aberto", status_novo="em_triagem"), T0.replace(hour=10)), 12)]
    ruim = Msg(b'{"isto": "nao e cloudevent"}', 11)
    sem_campo = Msg(bruto("chamado.criado", snapshot_chamado(categoria=None)), 13)
    c = proc.processar_lote([boas[0], ruim, boas[1], sem_campo])
    assert c == {"processado": 2, "duplicado": 0, "ignorado": 0, "rejeitado": 2}
    rej = db.execute('SELECT "offset", erro FROM eventos_rejeitados ORDER BY "offset"').fetchall()
    assert [r[0] for r in rej] == [11, 13] and "EnvelopeInvalido" in rej[0][1] and "categoria" in rej[1][1]
    assert [e[2]["dlq_offset"] for e in proc.dlq.enviadas] == [b"11", b"13"]
    assert proc.dlq.enviadas[0][1] == b'{"isto": "nao e cloudevent"}'   # mensagem original
    assert db.execute("SELECT status_atual FROM fato_chamados").fetchone()[0] == "em_triagem"


def test_offsets_para_commit_e_seek():
    msgs = [Msg(b"", 5, partition=0), Msg(b"", 7, partition=0), Msg(b"", 3, partition=2)]
    tps = {(tp.partition, tp.offset) for tp in consumer._offsets_para_commit(msgs)}
    assert tps == {(0, 8), (2, 4)}


def test_rejeicao_e_idempotente_por_posicao(proc, db):
    ruim = Msg(b"lixo", 42)
    assert proc.processar_lote([ruim])["rejeitado"] == 1
    assert proc.processar_lote([ruim])["rejeitado"] == 1          # releitura após reset de offset
    assert len(proc.dlq.enviadas) == 1
    assert db.execute("SELECT count(*) FROM eventos_rejeitados").fetchone()[0] == 1
