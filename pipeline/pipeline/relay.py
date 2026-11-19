"""outbox-relay: lê a outbox de cada origem e publica no Kafka (at-least-once).

    python -m pipeline.relay

Por origem (SOURCES=nome=dsn,...) roda uma thread com UMA conexão (o papel
outbox_relay tem CONNECTION LIMIT 4): LISTEN outbox + poll de segurança a cada
POLL_INTERVAL s. Cada ciclo drena lotes de BATCH_SIZE linhas com
SELECT ... FOR UPDATE SKIP LOCKED, publica, ESPERA os delivery reports e só então
marca publicado_em, tudo na mesma transação (as linhas ficam travadas enquanto o
Kafka confirma, então duas réplicas do relay nunca publicam a mesma linha ao mesmo tempo).

Falha de entrega: tentativas += 1 e ultimo_erro, e a linha fica de fora por um
backoff exponencial em memória (2^tentativas s, máx. BACKOFF_MAX). Não há limite
de tentativas: uma linha "envenenada" fica pendente e dispara o alerta de outbox.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from datetime import datetime, timezone

import psycopg
from confluent_kafka import KafkaError, KafkaException, Producer
from opentelemetry import metrics, propagate, trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.trace import SpanKind, Status, StatusCode

from . import envelope, telemetry
from .config import env, env_float, env_int, parse_sources

log = logging.getLogger("pipeline.relay")

SELECT_LOTE = """
SELECT id, event_id::text, topic, aggregate_id, event_type, payload::text, ocorrido_em,
       tentativas
  FROM outbox
 WHERE publicado_em IS NULL AND NOT (id = ANY(%(adiados)s))
 ORDER BY id
 LIMIT %(limite)s
   FOR UPDATE SKIP LOCKED
"""
MARCAR_PUBLICADOS = "UPDATE outbox SET publicado_em = now() WHERE id = ANY(%s)"
MARCAR_FALHA = """
UPDATE outbox o SET tentativas = least(o.tentativas + 1, 32767), ultimo_erro = left(f.erro, 2000)
  FROM unnest(%s::bigint[], %s::text[]) AS f(id, erro)
 WHERE o.id = f.id
"""
EXISTE_PENDENTE = """
SELECT 1 FROM outbox WHERE publicado_em IS NULL AND NOT (id = ANY(%(adiados)s))
 LIMIT 1 FOR UPDATE SKIP LOCKED
"""  # autocommit: a trava some no fim do comando; SKIP LOCKED evita laço ocupado com 2 réplicas
CONTAR_PENDENTES = "SELECT count(*) FROM outbox WHERE publicado_em IS NULL"

_meter = metrics.get_meter("pipeline.relay")
_tracer = trace.get_tracer("pipeline.relay")
M_PUBLICADOS = _meter.create_counter(
    "outbox_publicados", description="Eventos da outbox publicados no Kafka (delivery report OK)")
M_ERROS = _meter.create_counter(
    "outbox_erros", description="Falhas do relay: tipo=entrega (por mensagem) ou tipo=banco/lote")
M_ATRASO = _meter.create_histogram(
    "outbox_atraso_publicacao", unit="s",
    description="Atraso entre ocorrido_em e a confirmação de publicação",
    explicit_bucket_boundaries_advisory=[0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 900, 3600, 86400],
)


class Origem:
    """Uma origem (banco) da outbox, processada por uma thread própria."""

    def __init__(self, nome: str, dsn: str, producer: Producer, *, prefixo: str, lote: int,
                 poll: float, backoff_max: float, parar: threading.Event):
        self.nome, self.dsn, self.producer = nome, dsn, producer
        self.prefixo, self.lote, self.poll, self.backoff_max = prefixo, lote, poll, backoff_max
        self.parar = parar
        self.pendentes: int | None = None
        self._adiados: dict[int, float] = {}   # outbox.id -> monotonic até quando adiar
        self._conn: psycopg.Connection | None = None
        self._ultimo_contador = 0.0
        self._parada_em = 0.0
        self.thread = threading.Thread(target=self._rodar, name=f"relay-{nome}", daemon=True)

    # ------------------------------------------------------------------ conexão
    def _conectar(self) -> psycopg.Connection:
        conn = psycopg.connect(self.dsn, autocommit=True, application_name="outbox-relay",
                               connect_timeout=10)
        conn.execute("SET TIME ZONE 'America/Sao_Paulo'")
        log.info("origem %s conectada", self.nome)
        return conn

    def _fechar(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None

    # ------------------------------------------------------------------ laço
    def _rodar(self) -> None:
        espera_erro = 1.0
        while not self.parar.is_set():
            try:
                if self._conn is None:
                    self._conn = self._conectar()
                conn = self._conn
                self._drenar(conn)
                self._atualizar_pendentes(conn, forcar=True)
                espera_erro = 1.0
                # LISTEN só enquanto ocioso. Drenando, ficamos em UNLISTEN: um backfill de
                # 60 mil linhas gera 60 mil NOTIFY, que o psycopg guardaria em memória
                # (~20 MB medidos). A checagem depois do LISTEN fecha a janela entre o
                # último SELECT vazio e o LISTEN.
                conn.execute("LISTEN outbox")
                try:
                    if not self._ha_pendentes(conn):
                        self._esperar(conn)
                finally:
                    conn.execute("UNLISTEN outbox")
                    self._descartar_notificacoes(conn)
            except LoteFalhou as e:
                M_ERROS.add(1, {"source": self.nome, "tipo": "lote"})
                log.warning("origem %s: %s; nova tentativa em %.0fs", self.nome, e, espera_erro)
                self.parar.wait(espera_erro)
                espera_erro = min(espera_erro * 2, self.backoff_max)
            except psycopg.Error as e:
                M_ERROS.add(1, {"source": self.nome, "tipo": "banco"})
                log.error("origem %s: erro de banco: %s; reconectando em %.0fs", self.nome, e, espera_erro)
                self._fechar()
                self.parar.wait(espera_erro)
                espera_erro = min(espera_erro * 2, self.backoff_max)
            except Exception:  # noqa: BLE001 - a thread não pode morrer calada
                M_ERROS.add(1, {"source": self.nome, "tipo": "interno"})
                log.exception("origem %s: erro inesperado", self.nome)
                self._fechar()
                self.parar.wait(espera_erro)
                espera_erro = min(espera_erro * 2, self.backoff_max)
        self._fechar()
        log.info("origem %s encerrada", self.nome)

    def _esperar(self, conn: psycopg.Connection) -> None:
        """Até POLL_INTERVAL s ou até chegar um NOTIFY. Acorda a cada 1 s para ver o SIGTERM."""
        limite = time.monotonic() + self.poll
        while not self.parar.is_set():
            falta = limite - time.monotonic()
            if falta <= 0:
                return
            for _ in conn.notifies(timeout=min(1.0, falta), stop_after=1):
                return

    @staticmethod
    def _descartar_notificacoes(conn: psycopg.Connection) -> None:
        """Esvazia o que chegou entre o último NOTIFY e o UNLISTEN (as linhas são lidas pelo SELECT)."""
        for _ in conn.notifies(timeout=0, stop_after=1):
            pass

    def _drenar(self, conn: psycopg.Connection) -> None:
        while not self.parar.is_set():
            n = self._publicar_lote(conn)
            self._atualizar_pendentes(conn)
            if n < self.lote:
                return

    def _ha_pendentes(self, conn: psycopg.Connection) -> bool:
        return conn.execute(EXISTE_PENDENTE, {"adiados": self._ativos_adiados()}).fetchone() is not None

    def _ativos_adiados(self) -> list[int]:
        agora = time.monotonic()
        self._adiados = {i: t for i, t in self._adiados.items() if t > agora}
        return list(self._adiados)

    def _atualizar_pendentes(self, conn: psycopg.Connection, forcar: bool = False) -> None:
        agora = time.monotonic()
        if forcar or agora - self._ultimo_contador >= self.poll:
            self.pendentes = conn.execute(CONTAR_PENDENTES).fetchone()[0]
            self._ultimo_contador = agora

    # ------------------------------------------------------------------ um lote
    def _publicar_lote(self, conn: psycopg.Connection) -> int:
        with conn.transaction():
            linhas = conn.execute(SELECT_LOTE, {"adiados": self._ativos_adiados(), "limite": self.lote}).fetchall()
            if not linhas:
                return 0
            resultados: dict[int, str | None] = {}
            # Um span PRODUCER por lote (o traceparent dele vai em todas as mensagens). Span
            # por mensagem só quando a aplicação gravou um traceparent no payload: no
            # backfill seriam 60 mil spans (memória do relay e volume no Tempo).
            with _tracer.start_as_current_span("outbox publish", kind=SpanKind.PRODUCER, attributes={
                    "messaging.system": "kafka", "messaging.operation.type": "publish",
                    "messaging.batch.message_count": len(linhas), "cloudevents.event_source": self.nome}) as lote:
                carrier: dict[str, str] = {}
                propagate.inject(carrier)
                tp_lote = carrier.get("traceparent")
                for linha in linhas:
                    self._produzir(linha, resultados, tp_lote)
                self._aguardar_entregas(resultados, len(linhas))
                n_falhas = sum(1 for lin in linhas if resultados.get(lin[0], "x") is not None)
                if n_falhas:
                    lote.set_status(Status(StatusCode.ERROR, f"{n_falhas} mensagens sem confirmação"))

            ok = [lid for lid, erro in resultados.items() if erro is None]
            falhas = {lin[0]: resultados.get(lin[0], "sem delivery report (timeout)") for lin in linhas
                      if resultados.get(lin[0], "x") is not None}
            if ok:
                conn.execute(MARCAR_PUBLICADOS, (ok,))
            if falhas:
                conn.execute(MARCAR_FALHA, (list(falhas), list(falhas.values())))
        # COMMIT feito: só agora conta como publicado
        agora_utc = datetime.now(timezone.utc)
        por_topico: dict[str, int] = {}
        tentativas = {lin[0]: lin[7] for lin in linhas}
        for lin in linhas:
            if lin[0] in falhas:
                self._adiados[lin[0]] = time.monotonic() + min(2 ** (tentativas[lin[0]] + 1), self.backoff_max)
                continue
            por_topico[lin[2]] = por_topico.get(lin[2], 0) + 1
            M_ATRASO.record(max((agora_utc - lin[6]).total_seconds(), 0.0), {"source": self.nome})
        for topico, n in por_topico.items():
            M_PUBLICADOS.add(n, {"source": self.nome, "topic": topico})
        if falhas:
            M_ERROS.add(len(falhas), {"source": self.nome, "tipo": "entrega"})
            amostra = next(iter(falhas.values()))
            if not ok:
                raise LoteFalhou(f"{len(falhas)} mensagens sem confirmação (ex.: {amostra})")
            log.warning("origem %s: %d de %d mensagens falharam (ex.: %s)", self.nome, len(falhas), len(linhas), amostra)
        log.debug("origem %s: lote de %d publicado", self.nome, len(ok))
        return len(linhas)

    def _produzir(self, linha: tuple, resultados: dict[int, str | None], tp_lote: str | None) -> None:
        lid, event_id, topico, agg_id, tipo, payload_json, ocorrido_em, _ = linha
        topico_kafka = self.prefixo + topico
        tp_app = _traceparent_do_payload(payload_json)
        span = None
        traceparent = tp_lote
        if tp_app:
            # Continua o trace da tela (POST -> INSERT -> publish -> consumer)
            span = _tracer.start_span(f"{topico_kafka} publish", kind=SpanKind.PRODUCER,
                                      context=propagate.extract({"traceparent": tp_app}), attributes={
                "messaging.system": "kafka", "messaging.operation.type": "publish",
                "messaging.destination.name": topico_kafka, "messaging.message.id": event_id,
                "messaging.kafka.message.key": agg_id, "cloudevents.event_type": tipo,
                "cloudevents.event_source": self.nome})
            carrier: dict[str, str] = {}
            propagate.inject(carrier, context=trace.set_span_in_context(span))
            traceparent = carrier.get("traceparent") or tp_app
        valor = envelope.montar(event_id=event_id, source=self.nome, event_type=tipo, aggregate_id=agg_id,
                                ocorrido_em=ocorrido_em, payload_json=payload_json, traceparent=traceparent)
        hdrs = envelope.headers(event_id=event_id, event_type=tipo, source=self.nome, traceparent=traceparent)

        def entregue(err: KafkaError | None, _msg, lid=lid, span=span) -> None:
            if err is None:
                resultados[lid] = None
            else:
                resultados[lid] = f"{err.name()}: {err.str()}"
                if span is not None:
                    span.set_status(Status(StatusCode.ERROR, err.str()))
            if span is not None:
                span.end()

        while True:
            try:
                self.producer.produce(topico_kafka, key=agg_id.encode(), value=valor, headers=hdrs,
                                      on_delivery=entregue)
                return
            except BufferError:  # fila local cheia: deixa o librdkafka escoar
                self.producer.poll(0.1)
            except KafkaException as e:  # ex.: mensagem grande demais (erro imediato)
                entregue(e.args[0], None)
                return

    def _aguardar_entregas(self, resultados: dict, total: int) -> None:
        """Espera os delivery reports. Com SIGTERM, no máximo mais 5 s (o docker stop dá 10 s):
        o que não confirmar conta como falha e volta na próxima execução (at-least-once)."""
        limite = time.monotonic() + ENTREGA_TIMEOUT_S + 5
        while len(resultados) < total and time.monotonic() < limite:
            self.producer.poll(0.05)
            if self.parar.is_set():
                self._parada_em = self._parada_em or time.monotonic()
                limite = min(limite, self._parada_em + 5)


class LoteFalhou(Exception):
    pass


def _traceparent_do_payload(payload_json: str) -> str | None:
    """Se a aplicação gravou `traceparent` no payload (ex.: CRM), usa como pai.
    Busca barata por substring antes de decodificar (o backfill tem ~60 mil linhas)."""
    if '"traceparent"' not in payload_json:
        return None
    try:
        tp = json.loads(payload_json).get("traceparent")
    except ValueError:
        return None
    return tp if isinstance(tp, str) else None


ENTREGA_TIMEOUT_S = 30


def criar_producer(bootstrap: str) -> Producer:
    return Producer({
        "bootstrap.servers": bootstrap,
        "client.id": "outbox-relay",
        "logger": logging.getLogger("librdkafka"),
        "enable.idempotence": True,      # implica acks=all, retries e ordem por partição
        "acks": "all",
        "max.in.flight.requests.per.connection": 5,
        "linger.ms": 10,
        "compression.type": "lz4",
        "message.timeout.ms": ENTREGA_TIMEOUT_S * 1000,
        # memória: o padrão do librdkafka permite até 1 GB em fila local
        "queue.buffering.max.kbytes": env_int("KAFKA_QUEUE_MAX_KB", 2048),  # lote = 200 msgs
        "queue.buffering.max.messages": 20000,
        "socket.keepalive.enable": True,
    })


def main() -> None:
    telemetry.setup("outbox-relay")
    fontes = parse_sources(env("SOURCES"))
    prefixo = os.getenv("TOPIC_PREFIX", "")  # só para testes
    producer = criar_producer(env("KAFKA_BOOTSTRAP"))
    parar = threading.Event()

    def sinal(signum, _frame):
        log.info("sinal %s recebido: encerrando", signal.Signals(signum).name)
        parar.set()
    signal.signal(signal.SIGTERM, sinal)
    signal.signal(signal.SIGINT, sinal)

    origens = [Origem(nome, dsn, producer, prefixo=prefixo, lote=env_int("BATCH_SIZE", 200),
                      poll=env_float("POLL_INTERVAL", 5.0), backoff_max=env_float("BACKOFF_MAX", 300.0),
                      parar=parar) for nome, dsn in fontes]

    def observar_pendentes(_opts: CallbackOptions):
        return [Observation(o.pendentes, {"source": o.nome}) for o in origens if o.pendentes is not None]
    _meter.create_observable_gauge("outbox_pendentes", callbacks=[observar_pendentes],
                                   description="Linhas da outbox com publicado_em IS NULL")

    log.info("relay iniciado: origens=%s prefixo=%r", [o.nome for o in origens], prefixo)
    for o in origens:
        o.thread.start()
    while not parar.is_set():
        producer.poll(0.5)  # serve callbacks/erros globais do producer
    for o in origens:
        o.thread.join(timeout=ENTREGA_TIMEOUT_S + 10)
    restantes = producer.flush(2)  # o que faltar já foi marcado como falha na outbox
    if restantes:
        log.warning("%d mensagens sem confirmação no shutdown (serão republicadas)", restantes)
    telemetry.shutdown()
    log.info("relay encerrado")


if __name__ == "__main__":
    main()
