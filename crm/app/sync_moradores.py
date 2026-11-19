"""Sync de moradores: consome `condoadmin.moradores` (morador.atualizado) e atualiza o CRM.

- Upsert idempotente por ref_condoadmin (o evento é um snapshot completo).
- canais_contato com origem='condoadmin' passam a refletir exatamente o snapshot;
  canais com origem='atendimento' NUNCA são apagados nem alterados.
- Commit do offset só depois do COMMIT no Postgres (at-least-once; o upsert é idempotente).
- Mensagem inválida é logada e pulada (offset avança), sem travar a partição.
- Roda numa thread de background iniciada pelo lifespan do FastAPI.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind
from psycopg.types.json import Jsonb

from . import db, telefone

log = logging.getLogger(__name__)
tracer = trace.get_tracer("condofacil.crm.sync")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CPF = re.compile(r"^[0-9]{11}$")


class MensagemInvalida(ValueError):
    pass


# --------------------------------------------------------------------------- parsing
def extrair_snapshot(valor: bytes | str | None) -> dict[str, Any]:
    """Aceita o envelope CloudEvents do relay (data = payload) ou o payload puro."""
    if valor is None:
        raise MensagemInvalida("mensagem sem valor (tombstone)")
    try:
        doc = json.loads(valor)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise MensagemInvalida(f"JSON inválido: {e}") from None
    if not isinstance(doc, dict):
        raise MensagemInvalida("valor não é um objeto JSON")
    if "specversion" in doc:
        tipo = doc.get("type")
        if tipo != "morador.atualizado":
            raise MensagemInvalida(f"tipo de evento inesperado: {tipo!r}")
        doc = doc.get("data")
        if not isinstance(doc, dict):
            raise MensagemInvalida("envelope sem 'data'")
    ref = doc.get("morador_id")
    if isinstance(ref, bool) or not isinstance(ref, int) or ref <= 0:
        raise MensagemInvalida(f"morador_id inválido: {ref!r}")
    nome = doc.get("nome")
    if not isinstance(nome, str) or not nome.strip():
        raise MensagemInvalida("nome ausente")
    if not isinstance(doc.get("telefones", []), list) or not isinstance(doc.get("unidades", []), list):
        raise MensagemInvalida("telefones/unidades devem ser listas")
    return doc


def _canais_do_snapshot(snap: dict) -> list[tuple[str, str, bool]]:
    """[(tipo, valor, principal)] derivados do snapshot."""
    canais: dict[tuple[str, str], bool] = {}
    for t in snap.get("telefones") or []:
        if not isinstance(t, dict):
            continue
        num = telefone.normalizar(str(t.get("numero") or ""))
        if num is None:
            log.warning("telefone inválido ignorado ref=%s", snap["morador_id"])
            continue
        principal = bool(t.get("principal"))
        canais[("telefone", num)] = canais.get(("telefone", num), False) or principal
        if t.get("whatsapp") is True:
            canais[("whatsapp", num)] = canais.get(("whatsapp", num), False) or principal
    email = snap.get("email")
    if isinstance(email, str) and _EMAIL.match(email.strip()):
        canais[("email", email.strip().lower())] = True
    return [(tipo, valor, p) for (tipo, valor), p in canais.items()]


def _unidades(snap: dict) -> list[dict]:
    us = [
        {"unidade_id": u.get("unidade_id"), "condominio_codigo": u.get("condominio_codigo"),
         "descricao": u.get("descricao"), "vinculo": u.get("vinculo")}
        for u in snap.get("unidades") or [] if isinstance(u, dict)
    ]
    return sorted(us, key=lambda u: (str(u["condominio_codigo"] or ""), str(u["descricao"] or "")))


# --------------------------------------------------------------------------- aplicação no banco
def aplicar(conn, snap: dict) -> str:
    """Upsert do morador e sincronização de canais. Roda na transação do chamador."""
    ref = snap["morador_id"]
    cpf = snap.get("cpf")
    cpf = cpf.strip() if isinstance(cpf, str) and _CPF.match(cpf.strip()) else None
    email = snap.get("email")
    email = email.strip().lower() if isinstance(email, str) and _EMAIL.match(email.strip()) else None
    nome = snap["nome"].strip()[:120]

    # O CPF é UNIQUE no CRM: se outro registro (ex.: ref antiga) já tem o CPF, não sobrescreve
    if cpf:
        dono = conn.execute("SELECT ref_condoadmin FROM moradores WHERE cpf = %s", (cpf,)).fetchone()
        if dono and dono["ref_condoadmin"] != ref:
            log.warning("CPF já pertence a outro morador do CRM; mantendo cpf NULL ref=%s", ref)
            cpf = None

    row = conn.execute(
        """INSERT INTO moradores (ref_condoadmin, nome, cpf, email, unidades_resumo, sincronizado_em)
           VALUES (%s, %s, %s, %s, %s, now())
           ON CONFLICT (ref_condoadmin) DO UPDATE SET
               nome = EXCLUDED.nome, cpf = EXCLUDED.cpf, email = EXCLUDED.email,
               unidades_resumo = EXCLUDED.unidades_resumo, sincronizado_em = now(),
               atualizado_em = CASE WHEN (moradores.nome, moradores.cpf, moradores.email, moradores.unidades_resumo)
                                         IS DISTINCT FROM (EXCLUDED.nome, EXCLUDED.cpf, EXCLUDED.email,
                                                           EXCLUDED.unidades_resumo)
                                    THEN now() ELSE moradores.atualizado_em END
           RETURNING id, (xmax = 0) AS inserido""",
        (ref, nome, cpf, email, Jsonb(_unidades(snap))),
    ).fetchone()
    mid = row["id"]

    canais = _canais_do_snapshot(snap)
    # Remove só canais de origem condoadmin que saíram do snapshot
    conn.execute(
        """DELETE FROM canais_contato c
            WHERE c.morador_id = %s AND c.origem = 'condoadmin'
              AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[], %s::text[]) AS n(tipo, valor)
                               WHERE n.tipo = c.tipo AND n.valor = c.valor)""",
        (mid, [c[0] for c in canais], [c[1] for c in canais]),
    )
    for tipo, valor, principal in canais:
        # Se já existe como 'atendimento', mantém a origem e só atualiza 'principal'
        conn.execute(
            """INSERT INTO canais_contato (morador_id, tipo, valor, principal, origem)
               VALUES (%s, %s, %s, %s, 'condoadmin')
               ON CONFLICT (tipo, valor, morador_id) DO UPDATE SET principal = EXCLUDED.principal""",
            (mid, tipo, valor, principal),
        )
    return "inserido" if row["inserido"] else "atualizado"


# --------------------------------------------------------------------------- consumer
class _HeadersGetter:
    def get(self, carrier, key):
        v = carrier.get(key)
        return [v] if v is not None else None

    def keys(self, carrier):
        return list(carrier.keys())


def _headers(msg) -> dict[str, str]:
    out = {}
    for k, v in msg.headers() or []:
        if v is not None:
            try:
                out[k.lower()] = v.decode() if isinstance(v, bytes) else str(v)
            except UnicodeDecodeError:
                continue
    return out


def processar_mensagem(msg) -> str:
    """Processa uma mensagem Kafka; devolve 'inserido', 'atualizado' ou 'invalida'.
    Exceções de banco sobem (o chamador não commita o offset e tenta de novo)."""
    hdrs = _headers(msg)
    ctx = propagate.extract(hdrs, getter=_HeadersGetter())
    with tracer.start_as_current_span(
        f"{msg.topic()} process", context=ctx, kind=SpanKind.CONSUMER,
        attributes={"messaging.system": "kafka", "messaging.operation.type": "process",
                    "messaging.destination.name": msg.topic(),
                    "messaging.kafka.destination.partition": msg.partition(),
                    "messaging.kafka.offset": msg.offset(),
                    "messaging.message.id": hdrs.get("ce_id", "")},
    ) as span:
        try:
            snap = extrair_snapshot(msg.value())
        except MensagemInvalida as e:
            log.error("mensagem inválida ignorada topic=%s partition=%s offset=%s: %s",
                      msg.topic(), msg.partition(), msg.offset(), e)
            span.set_attribute("crm.sync.resultado", "invalida")
            return "invalida"
        with db.transacao() as conn:
            r = aplicar(conn, snap)
        span.set_attribute("crm.sync.resultado", r)
        log.info("morador sincronizado ref=%s %s", snap["morador_id"], r)
        return r


class SyncMoradores:
    def __init__(self, bootstrap: str, topico: str, grupo: str) -> None:
        self.bootstrap, self.topico, self.grupo = bootstrap, topico, grupo
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self.processadas = 0
        self.invalidas = 0
        self.ativo = False

    def iniciar(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="sync-moradores", daemon=True)
        self._thread.start()

    def parar(self, timeout: float = 10.0) -> None:
        self._parar.set()
        if self._thread:
            self._thread.join(timeout)

    def _loop(self) -> None:
        from confluent_kafka import Consumer, KafkaError, KafkaException

        # Sem contexto herdado do lifespan
        otel_context.attach(otel_context.Context())
        consumer = Consumer({
            "bootstrap.servers": self.bootstrap,
            "group.id": self.grupo,
            "client.id": "crm-sync-moradores",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": 30000,
            "max.poll.interval.ms": 300000,
            # memória: buffers pequenos (container de 128 MB)
            "queued.max.messages.kbytes": 4096,
            "fetch.max.bytes": 2 * 1024 * 1024,
            "max.partition.fetch.bytes": 1024 * 1024,
            "statistics.interval.ms": 0,
            "logger": logging.getLogger("app.sync_moradores.rdkafka"),  # logs do librdkafka via logging
        })
        consumer.subscribe([self.topico])
        self.ativo = True
        log.info("sync de moradores iniciado topic=%s group=%s", self.topico, self.grupo)
        try:
            while not self._parar.is_set():
                msg = consumer.poll(1.0)
                if msg is None:
                    continue
                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    log.error("erro do Kafka: %s", msg.error())
                    continue
                try:
                    r = processar_mensagem(msg)
                except Exception:
                    # Falha de banco/transiente: não commita; volta a ler do último offset commitado
                    log.exception("falha ao processar offset=%s; tentando novamente", msg.offset())
                    self._rebobinar(consumer, msg)
                    self._parar.wait(2.0)
                    continue
                if r == "invalida":
                    self.invalidas += 1
                else:
                    self.processadas += 1
                try:
                    consumer.commit(message=msg, asynchronous=False)
                except KafkaException as e:
                    log.warning("commit de offset falhou (será reprocessado): %s", e)
        finally:
            self.ativo = False
            consumer.close()
            log.info("sync de moradores encerrado")

    @staticmethod
    def _rebobinar(consumer, msg) -> None:
        from confluent_kafka import TopicPartition

        try:
            consumer.seek(TopicPartition(msg.topic(), msg.partition(), msg.offset()))
        except Exception:
            log.exception("seek falhou")
