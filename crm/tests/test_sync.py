import json
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from app import sync_moradores as sm

KAFKA = "127.0.0.1:19092"
KAFKA_BIN = Path("/opt/homebrew/opt/kafka/bin")


def snapshot(ref=501, telefones=None, email="joao@example.com", unidades=None, nome="João da Silva"):
    return {
        "morador_id": ref, "nome": nome, "cpf": "52998224725", "email": email,
        "telefones": telefones if telefones is not None else [
            {"numero": "5511987654321", "tipo": "celular", "whatsapp": True, "principal": True},
            {"numero": "551134567890", "tipo": "fixo", "whatsapp": False, "principal": False},
        ],
        "unidades": unidades if unidades is not None else [
            {"unidade_id": 10, "condominio_codigo": "CF012", "descricao": "B 304", "vinculo": "proprietario"}],
    }


def envelope(snap, tipo="morador.atualizado"):
    return json.dumps({
        "specversion": "1.0", "id": str(uuid.uuid4()), "source": "condoadmin", "type": tipo,
        "subject": str(snap["morador_id"]), "time": "2026-11-19T14:32:05.120-03:00",
        "datacontenttype": "application/json", "dataschema": f"condofacil/{tipo}/v1", "data": snap,
    }).encode()


class Msg:
    """Dublê mínimo de confluent_kafka.Message."""

    def __init__(self, valor, headers=None, offset=0):
        self._v, self._h, self._o = valor, headers or [], offset

    def value(self): return self._v
    def headers(self): return self._h
    def topic(self): return "test.topic"
    def partition(self): return 0
    def offset(self): return self._o
    def error(self): return None


def canais(sql, ref):
    return sql.execute(
        """SELECT c.tipo, c.valor, c.origem, c.principal FROM canais_contato c JOIN moradores m ON m.id = c.morador_id
            WHERE m.ref_condoadmin = %s ORDER BY c.tipo, c.valor""", (ref,)).fetchall()


# --------------------------------------------------------------------------- unidade (banco real, sem Kafka)
def test_upsert_idempotente(client, sql):
    assert sm.processar_mensagem(Msg(envelope(snapshot()))) == "inserido"
    assert sm.processar_mensagem(Msg(envelope(snapshot()))) == "atualizado"
    ms = sql.execute("SELECT * FROM moradores").fetchall()
    assert len(ms) == 1
    m = ms[0]
    assert (m["ref_condoadmin"], m["nome"], m["cpf"], m["email"]) == (501, "João da Silva", "52998224725",
                                                                      "joao@example.com")
    assert m["unidades_resumo"][0]["condominio_codigo"] == "CF012" and m["sincronizado_em"] is not None
    assert [(c["tipo"], c["valor"]) for c in canais(sql, 501)] == [
        ("email", "joao@example.com"), ("telefone", "551134567890"), ("telefone", "5511987654321"),
        ("whatsapp", "5511987654321")]


def test_atualiza_dados_e_remove_canais_condoadmin_que_sairam(client, sql):
    sm.processar_mensagem(Msg(envelope(snapshot())))
    novo = snapshot(nome="João da Silva Jr", email=None, unidades=[], telefones=[
        {"numero": "5521998887777", "tipo": "celular", "whatsapp": False, "principal": True}])
    sm.processar_mensagem(Msg(envelope(novo)))
    m = sql.execute("SELECT nome, email, unidades_resumo FROM moradores").fetchone()
    assert m == {"nome": "João da Silva Jr", "email": None, "unidades_resumo": []}
    assert [(c["tipo"], c["valor"]) for c in canais(sql, 501)] == [("telefone", "5521998887777")]


def test_nunca_apaga_canais_de_atendimento(client, sql):
    sm.processar_mensagem(Msg(envelope(snapshot())))
    mid = sql.execute("SELECT id FROM moradores").fetchone()["id"]
    sql.execute("""INSERT INTO canais_contato (morador_id, tipo, valor, origem) VALUES
                   (%s, 'whatsapp', '5511912345678', 'atendimento'),
                   (%s, 'telefone', '5511987654321', 'atendimento')
                   ON CONFLICT (tipo, valor, morador_id) DO UPDATE SET origem = 'atendimento'""", (mid, mid))
    # snapshot sem nenhum telefone: canais condoadmin somem, os de atendimento ficam
    sm.processar_mensagem(Msg(envelope(snapshot(telefones=[], email=None))))
    assert [(c["tipo"], c["valor"], c["origem"]) for c in canais(sql, 501)] == [
        ("telefone", "5511987654321", "atendimento"), ("whatsapp", "5511912345678", "atendimento")]
    # e um canal de atendimento que reaparece no CondoAdmin mantém a origem
    sm.processar_mensagem(Msg(envelope(snapshot())))
    origens = {(c["tipo"], c["valor"]): c["origem"] for c in canais(sql, 501)}
    assert origens[("telefone", "5511987654321")] == "atendimento"
    assert origens[("telefone", "551134567890")] == "condoadmin"


@pytest.mark.parametrize("valor", [
    None, b"nao-e-json", b"[1,2]", b'{"specversion":"1.0","type":"chamado.criado","data":{}}',
    json.dumps({"nome": "sem id"}).encode(), json.dumps({"morador_id": "abc", "nome": "x"}).encode(),
    json.dumps({"morador_id": 5, "nome": "x", "telefones": "nao-lista"}).encode(), b"\xff\xfe",
])
def test_mensagem_invalida_e_pulada(client, sql, valor):
    assert sm.processar_mensagem(Msg(valor)) == "invalida"
    assert sql.execute("SELECT count(*) n FROM moradores").fetchone()["n"] == 0


def test_payload_sem_envelope_tambem_aceito(client, sql):
    assert sm.processar_mensagem(Msg(json.dumps(snapshot(ref=9)).encode())) == "inserido"


def test_telefone_invalido_no_snapshot_e_ignorado(client, sql):
    sm.processar_mensagem(Msg(envelope(snapshot(telefones=[
        {"numero": "123", "tipo": "celular", "whatsapp": True, "principal": True}]))))
    assert [(c["tipo"]) for c in canais(sql, 501)] == ["email"]


def test_traceparent_do_header_vira_pai_do_span(client, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)  # senão o SDK devolve tracer no-op
    exp = InMemorySpanExporter()
    tp = TracerProvider()
    tp.add_span_processor(SimpleSpanProcessor(exp))
    monkeypatch.setattr(sm, "tracer", tp.get_tracer("teste"))
    tp_header = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    sm.processar_mensagem(Msg(envelope(snapshot()), headers=[("traceparent", tp_header.encode()),
                                                              ("ce_type", b"morador.atualizado")]))
    spans = [s for s in exp.get_finished_spans() if s.name.endswith(" process")]
    assert spans
    s = spans[0]
    assert format(s.context.trace_id, "032x") == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert format(s.parent.span_id, "016x") == "00f067aa0ba902b7"
    assert s.attributes["crm.sync.resultado"] == "inserido"


# --------------------------------------------------------------------------- ponta a ponta com Kafka
def _kafka_disponivel() -> bool:
    try:
        from confluent_kafka.admin import AdminClient

        AdminClient({"bootstrap.servers": KAFKA}).list_topics(timeout=3)
        return True
    except Exception:
        return False


@pytest.fixture
def topico_teste():
    if not _kafka_disponivel():
        pytest.skip("Kafka local indisponível")
    from confluent_kafka.admin import AdminClient, NewTopic

    nome = f"test.crm.moradores.{uuid.uuid4().hex[:12]}"
    adm = AdminClient({"bootstrap.servers": KAFKA})
    for f in adm.create_topics([NewTopic(nome, num_partitions=1, replication_factor=1)]).values():
        f.result(10)
    yield nome
    for f in adm.delete_topics([nome]).values():
        f.result(10)


def _esperar(cond, timeout=20.0):
    fim = time.time() + timeout
    while time.time() < fim:
        v = cond()
        if v:
            return v
        time.sleep(0.2)
    raise AssertionError("condição não satisfeita a tempo")


def test_consumer_kafka_ponta_a_ponta(cfg, sql, topico_teste, monkeypatch):
    """Thread de background no lifespan: consome, pula inválida, commita offset só após o banco."""
    import dataclasses

    from confluent_kafka import Consumer, Producer, TopicPartition
    from fastapi.testclient import TestClient

    from app.main import criar_app

    grupo = f"test-crm-sync-{uuid.uuid4().hex[:8]}"
    cfg2 = dataclasses.replace(cfg, sync_enabled=True, sync_topic=topico_teste, sync_group=grupo,
                               kafka_bootstrap=KAFKA)
    app = criar_app(cfg2)
    p = Producer({"bootstrap.servers": KAFKA})
    p.produce(topico_teste, key=b"777", value=b"{lixo")  # inválida: logada e pulada
    p.produce(topico_teste, key=b"777", value=envelope(snapshot(ref=777)),
              headers=[("traceparent", b"00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")])
    p.flush(10)
    with TestClient(app, base_url="https://testserver") as c:
        assert app.state.sync is not None
        _esperar(lambda: sql.execute("SELECT 1 FROM moradores WHERE ref_condoadmin = 777").fetchone())
        # muda o telefone no "CondoAdmin" e o CRM acompanha
        p.produce(topico_teste, key=b"777", value=envelope(snapshot(ref=777, telefones=[
            {"numero": "5531988887777", "tipo": "celular", "whatsapp": False, "principal": True}])))
        p.flush(10)
        _esperar(lambda: [x["valor"] for x in canais(sql, 777) if x["tipo"] == "telefone"] == ["5531988887777"])
        _esperar(lambda: app.state.sync.processadas == 2 and app.state.sync.invalidas == 1)
        assert c.get("/healthz").status_code == 200
    # offsets commitados: 3 mensagens lidas => próximo offset = 3
    chk = Consumer({"bootstrap.servers": KAFKA, "group.id": grupo})
    off = chk.committed([TopicPartition(topico_teste, 0)], timeout=10)[0].offset
    chk.close()
    assert off == 3
    _apagar_grupo(grupo)


def _apagar_grupo(grupo):
    """Limpeza em melhor esforço do consumer group de teste."""
    from confluent_kafka.admin import AdminClient

    adm = AdminClient({"bootstrap.servers": KAFKA})
    for _ in range(10):
        try:
            for f in adm.delete_consumer_groups([grupo], request_timeout=5).values():
                f.result(10)
            return
        except Exception as e:  # grupo ainda não vazio logo após o close
            ultimo = e
            time.sleep(1)
    print(f"aviso: não consegui apagar o grupo {grupo}: {ultimo}")
