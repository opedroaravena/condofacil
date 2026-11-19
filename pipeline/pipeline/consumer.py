"""analytics-consumer: Kafka -> banco analytics (idempotente, at-least-once).

    python -m pipeline.consumer

Micro-batch: `consume()` traz até BATCH_SIZE mensagens (padrão 500) e o lote inteiro
é aplicado numa única transação do Postgres. Depois do COMMIT, os offsets
(último+1 por partição) são commitados de forma síncrona no Kafka. Se o processo
morrer entre os dois commits, o lote é relido e eventos_recebidos descarta as
duplicatas.

Por que micro-batch e não uma transação por mensagem: no backfill (~60 mil eventos)
o custo dominante é o COMMIT (fsync do WAL) e o commit de offset no broker; um
por lote em vez de um por mensagem reduz isso ~500×. Não usamos SAVEPOINT por
mensagem (subtransações demais por transação degradam snapshots no Postgres).
Em vez disso: se QUALQUER mensagem do lote falhar, o lote sofre ROLLBACK e é
reprocessado mensagem a mensagem, cada uma em sua transação, com até
MAX_TENTATIVAS (3). Na 3ª falha a mensagem vai para eventos_rejeitados e para o
tópico dlq.analytics, e o consumo segue.

Falha de conexão com o Postgres não conta como falha da mensagem: o consumer
reconecta, volta (seek) ao início do lote e tenta de novo.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import time
from dataclasses import dataclass
from decimal import Decimal

import psycopg
from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer, TopicPartition
from opentelemetry import metrics, propagate, trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.trace import SpanKind, Status, StatusCode

from . import envelope, telemetry
from .config import env, env_float, env_int, parse_topics
from .handlers import handler_para

log = logging.getLogger("pipeline.consumer")

INSERT_RECEBIDO = """
INSERT INTO eventos_recebidos (event_id, topic, particao, "offset", event_type, source, ocorrido_em, payload)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (event_id) DO NOTHING
RETURNING 1
"""
# Idempotente por posição: reler o tópico (reset de offset) não duplica a rejeição nem a DLQ
INSERT_REJEITADO = """
INSERT INTO eventos_rejeitados (topic, particao, "offset", erro, mensagem)
SELECT %(topic)s::text, %(particao)s::int, %(offset)s::bigint, %(erro)s::text, %(mensagem)s::text
 WHERE NOT EXISTS (SELECT 1 FROM eventos_rejeitados
                    WHERE topic = %(topic)s::text AND particao = %(particao)s::int AND "offset" = %(offset)s::bigint)
RETURNING 1
"""

_meter = metrics.get_meter("pipeline.consumer")
_tracer = trace.get_tracer("pipeline.consumer")
M_PROCESSADOS = _meter.create_counter(
    "consumer_eventos_processados", description="Eventos aplicados ao analítico (handler executado)")
M_IGNORADOS = _meter.create_counter(
    "consumer_eventos_ignorados", description="Eventos de tipo sem handler (só registrados)")
M_DUPLICADOS = _meter.create_counter(
    "consumer_eventos_duplicados", description="Eventos já presentes em eventos_recebidos (pulados)")
M_REJEITADOS = _meter.create_counter(
    "consumer_eventos_rejeitados", description="Mensagens enviadas à DLQ após 3 falhas")
M_LOTE = _meter.create_histogram(
    "consumer_lote_duracao", unit="s", description="Duração do processamento de um lote (banco + commit)",
    explicit_bucket_boundaries_advisory=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30])


class ErroDeConexao(Exception):
    """Banco indisponível: não é culpa da mensagem."""


def _conexao_quebrada(conn: psycopg.Connection, _e: BaseException) -> bool:
    # Erros de SQL deixam a conexão utilizável; queda de rede/servidor a deixa broken/closed.
    return bool(conn.closed or conn.broken)


@dataclass(slots=True)
class Resultado:
    status: str            # processado | ignorado | duplicado
    tipo: str


def _contexto(msg: Message, ev: envelope.Evento | None):
    carrier = {}
    for k, v in msg.headers() or []:
        if k == "traceparent" and v:
            carrier["traceparent"] = v.decode("ascii", "replace")
        elif k == "tracestate" and v:
            carrier["tracestate"] = v.decode("ascii", "replace")
    if "traceparent" not in carrier and ev is not None and ev.traceparent:
        carrier["traceparent"] = ev.traceparent
    return propagate.extract(carrier) if carrier else None


def aplicar_mensagem(cur, msg: Message) -> Resultado:
    """Aplica UMA mensagem dentro da transação corrente. Levanta exceção em qualquer falha."""
    ev = envelope.parse(msg.value())
    ctx = _contexto(msg, ev)
    with _tracer.start_as_current_span(f"{msg.topic()} process", context=ctx, kind=SpanKind.CONSUMER, attributes={
            "messaging.system": "kafka", "messaging.operation.type": "process",
            "messaging.destination.name": msg.topic(), "messaging.destination.partition.id": str(msg.partition()),
            "messaging.kafka.offset": msg.offset(), "messaging.message.id": ev.id,
            "cloudevents.event_type": ev.type, "cloudevents.event_source": ev.source}) as span:
        cur.execute(INSERT_RECEBIDO, (ev.id, msg.topic(), msg.partition(), msg.offset(), ev.type, ev.source,
                                      ev.time, psycopg.types.json.Jsonb(ev.data, dumps=_dumps)))
        if cur.fetchone() is None:
            span.set_attribute("analytics.resultado", "duplicado")
            return Resultado("duplicado", ev.type)
        handler = handler_para(ev.type)
        if handler is None:
            span.set_attribute("analytics.resultado", "ignorado")
            return Resultado("ignorado", ev.type)
        handler(cur, ev)
        span.set_attribute("analytics.resultado", "processado")
        return Resultado("processado", ev.type)


def _json_default(o):
    if isinstance(o, Decimal):
        # repr de float é o literal mais curto que faz round-trip: 123.45 continua 123.45
        return int(o) if o == o.to_integral_value() and "." not in str(o) else float(o)
    raise TypeError(f"não serializável em JSON: {type(o).__name__}")


def _dumps(obj) -> str:
    return json.dumps(obj, default=_json_default, ensure_ascii=False, separators=(",", ":"))


class Processador:
    def __init__(self, dsn: str, dlq: Producer, dlq_topic: str, max_tentativas: int = 3,
                 espera_tentativa: float = 0.2):
        self.dsn, self.dlq, self.dlq_topic = dsn, dlq, dlq_topic
        self.max_tentativas, self.espera_tentativa = max_tentativas, espera_tentativa
        self.conn: psycopg.Connection | None = None

    def conectar(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed or self.conn.broken:
            if self.conn is not None:
                try:
                    self.conn.close()
                except Exception:  # noqa: BLE001
                    pass
            self.conn = None
            try:
                conn = psycopg.connect(self.dsn, application_name="analytics-consumer", connect_timeout=10)
                conn.execute("SET TIME ZONE 'America/Sao_Paulo'")
                conn.commit()
            except psycopg.OperationalError as e:
                raise ErroDeConexao(str(e)) from e
            self.conn = conn
        return self.conn

    def fechar(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass
            self.conn = None

    # --------------------------------------------------------------- lote
    def processar_lote(self, msgs: list[Message]) -> dict[str, int]:
        """Aplica o lote e faz COMMIT. Devolve contagem por status. Levanta ErroDeConexao."""
        conn = self.conectar()
        try:
            with conn.transaction(), conn.cursor() as cur:
                resultados = [aplicar_mensagem(cur, m) for m in msgs]
            return self._contar(resultados)
        except Exception as e:  # noqa: BLE001
            if _conexao_quebrada(conn, e):
                raise ErroDeConexao(str(e)) from e
            log.warning("lote de %d falhou (%s: %s); reprocessando mensagem a mensagem",
                        len(msgs), type(e).__name__, e)
        contagem = {"processado": 0, "ignorado": 0, "duplicado": 0, "rejeitado": 0}
        for m in msgs:
            status = self._processar_individual(m)
            contagem[status] += 1
        return contagem

    def _contar(self, resultados: list[Resultado]) -> dict[str, int]:
        contagem = {"processado": 0, "ignorado": 0, "duplicado": 0, "rejeitado": 0}
        for r in resultados:
            contagem[r.status] += 1
            attrs = {"event_type": r.tipo}
            {"processado": M_PROCESSADOS, "ignorado": M_IGNORADOS, "duplicado": M_DUPLICADOS}[r.status].add(1, attrs)
        return contagem

    def _processar_individual(self, m: Message) -> str:
        ultimo_erro: Exception | None = None
        for tentativa in range(1, self.max_tentativas + 1):
            conn = self.conectar()
            try:
                with conn.transaction(), conn.cursor() as cur:
                    r = aplicar_mensagem(cur, m)
                self._contar([r])
                return r.status
            except Exception as e:  # noqa: BLE001
                if _conexao_quebrada(conn, e):
                    raise ErroDeConexao(str(e)) from e
                ultimo_erro = e
                log.warning("mensagem %s[%d]@%d falhou (tentativa %d/%d): %s: %s", m.topic(), m.partition(),
                            m.offset(), tentativa, self.max_tentativas, type(e).__name__, e)
                if tentativa < self.max_tentativas:
                    time.sleep(self.espera_tentativa * tentativa)
        self._rejeitar(m, ultimo_erro)
        return "rejeitado"

    def _rejeitar(self, m: Message, erro: Exception | None) -> None:
        texto_erro = f"{type(erro).__name__}: {erro}" if erro else "erro desconhecido"
        bruto = (m.value() or b"").decode("utf-8", "replace").replace("\x00", "�")
        conn = self.conectar()
        try:
            with conn.transaction():
                nova = conn.execute(INSERT_REJEITADO, {"topic": m.topic(), "particao": m.partition(),
                                                       "offset": m.offset(), "erro": texto_erro,
                                                       "mensagem": bruto}).fetchone() is not None
        except Exception as e:  # noqa: BLE001
            if _conexao_quebrada(conn, e):
                raise ErroDeConexao(str(e)) from e
            raise
        if not nova:
            log.info("mensagem %s[%d]@%d já estava rejeitada; ignorada", m.topic(), m.partition(), m.offset())
            return
        hdrs = list(m.headers() or []) + [
            ("dlq_erro", texto_erro[:1000].encode()), ("dlq_topic_origem", m.topic().encode()),
            ("dlq_particao", str(m.partition()).encode()), ("dlq_offset", str(m.offset()).encode())]
        self.dlq.produce(self.dlq_topic, key=m.key(), value=m.value(), headers=hdrs)
        # A DLQ precisa estar confirmada antes do commit do offset (senão a mensagem some)
        if self.dlq.flush(30) > 0:
            raise RuntimeError("DLQ não confirmou a entrega em 30 s")
        M_REJEITADOS.add(1, {"topic": m.topic()})
        log.error("mensagem %s[%d]@%d rejeitada para %s: %s", m.topic(), m.partition(), m.offset(),
                  self.dlq_topic, texto_erro)


class Lag:
    """Lag por partição a partir das estatísticas do librdkafka (stats_cb, a cada
    LAG_INTERVAL s). `consumer_lag` = high watermark (ou LSO) − offset COMMITADO, que
    aqui só avança depois do COMMIT no Postgres. Nada de RPC síncrona no laço principal:
    medido, consultar watermarks/committed de 15 partições travava o consumo por 6–7 s."""

    def __init__(self):
        self.valores: dict[tuple[str, int], int] = {}

    def on_stats(self, bruto: str) -> None:
        try:
            doc = json.loads(bruto)
        except ValueError:
            return
        novos: dict[tuple[str, int], int] = {}
        for topico, t in (doc.get("topics") or {}).items():
            for pid, p in (t.get("partitions") or {}).items():
                if pid == "-1" or not p.get("desired"):   # -1 = partição interna "UA"
                    continue
                lag = p.get("consumer_lag", -1)
                if lag < 0:  # ainda sem offset commitado: tudo entre lo e hi está por ler
                    hi, lo = p.get("hi_offset", -1), p.get("lo_offset", -1)
                    lag = hi - lo if hi >= 0 and lo >= 0 else 0
                novos[(topico, int(pid))] = max(int(lag), 0)
        self.valores = novos

    def observar(self, _opts: CallbackOptions):
        return [Observation(v, {"topic": t, "partition": str(p)}) for (t, p), v in self.valores.items()]


def _offsets_para_commit(msgs: list[Message]) -> list[TopicPartition]:
    ultimos: dict[tuple[str, int], int] = {}
    for m in msgs:
        chave = (m.topic(), m.partition())
        ultimos[chave] = max(ultimos.get(chave, -1), m.offset())
    return [TopicPartition(t, p, o + 1) for (t, p), o in ultimos.items()]


def _voltar_ao_inicio(consumer: Consumer, msgs: list[Message]) -> None:
    primeiros: dict[tuple[str, int], int] = {}
    for m in msgs:
        chave = (m.topic(), m.partition())
        primeiros[chave] = min(primeiros.get(chave, m.offset()), m.offset())
    for (t, p), o in primeiros.items():
        consumer.seek(TopicPartition(t, p, o))


def main() -> None:
    telemetry.setup("analytics-consumer")
    prefixo = os.getenv("TOPIC_PREFIX", "")  # só para testes
    bootstrap = env("KAFKA_BOOTSTRAP")
    topicos = parse_topics(env("TOPICS"), prefixo)
    grupo = env("KAFKA_GROUP_ID", "analytics-consumer")
    lote = env_int("BATCH_SIZE", 500)
    dlq_topic = prefixo + os.getenv("DLQ_TOPIC", "dlq.analytics")

    lag = Lag()
    consumer = Consumer({
        "bootstrap.servers": bootstrap,
        "group.id": grupo,
        "client.id": "analytics-consumer",
        "logger": logging.getLogger("librdkafka"),
        "enable.auto.commit": False,
        "enable.auto.offset.store": False,
        "auto.offset.reset": "earliest",
        "isolation.level": "read_committed",
        "partition.assignment.strategy": "cooperative-sticky",
        "session.timeout.ms": 45000,
        "max.poll.interval.ms": 300000,
        # memória: limita a fila de prefetch (o padrão permite 64 MB)
        "queued.min.messages": env_int("KAFKA_QUEUED_MIN_MESSAGES", 1000),
        "queued.max.messages.kbytes": env_int("KAFKA_QUEUED_MAX_KB", 1024),
        "fetch.max.bytes": env_int("KAFKA_FETCH_MAX_BYTES", 1024 * 1024),
        "max.partition.fetch.bytes": env_int("KAFKA_PARTITION_FETCH_MAX_BYTES", 256 * 1024),
        "statistics.interval.ms": int(env_float("LAG_INTERVAL", 15.0) * 1000),
        "stats_cb": lag.on_stats,
    })
    dlq = Producer({"bootstrap.servers": bootstrap, "client.id": "analytics-consumer-dlq",
                    "logger": logging.getLogger("librdkafka"),
                    "enable.idempotence": True, "acks": "all", "queue.buffering.max.kbytes": 2048})
    proc = Processador(env("DATABASE_URL"), dlq, dlq_topic,
                       max_tentativas=env_int("MAX_TENTATIVAS", 3),
                       espera_tentativa=env_float("ESPERA_TENTATIVA", 0.2))
    _meter.create_observable_gauge("kafka_consumer_lag", callbacks=[lag.observar],
                                   description="Mensagens não consumidas por partição (high watermark − posição)")

    parar = False

    def sinal(signum, _frame):
        nonlocal parar
        log.info("sinal %s recebido: encerrando após o lote atual", signal.Signals(signum).name)
        parar = True
    signal.signal(signal.SIGTERM, sinal)
    signal.signal(signal.SIGINT, sinal)

    def ao_revogar(_c, parts):
        for tp in parts:
            lag.valores.pop((tp.topic, tp.partition), None)
        log.info("partições revogadas: %s", [(tp.topic, tp.partition) for tp in parts])

    def ao_atribuir(_c, parts):
        log.info("partições atribuídas: %s", [(tp.topic, tp.partition) for tp in parts])

    consumer.subscribe(topicos, on_assign=ao_atribuir, on_revoke=ao_revogar)
    log.info("consumer iniciado: grupo=%s tópicos=%s dlq=%s lote=%d", grupo, topicos, dlq_topic, lote)

    totais = {"processado": 0, "ignorado": 0, "duplicado": 0, "rejeitado": 0}
    ultimo_resumo = time.monotonic()
    espera_db = 1.0
    try:
        while not parar:
            # consume(n, t) bloqueia até ter n mensagens OU t s: com t=1 cada evento
            # avulso esperaria ~1 s. Espera a 1ª e leva o que já está na fila local
            # (no backfill a fila está cheia e o lote enche).
            msgs = consumer.consume(num_messages=1, timeout=1.0)
            if msgs:
                msgs += consumer.consume(num_messages=lote - 1, timeout=0)
            validas = []
            for m in msgs:
                err = m.error()
                if err is None:
                    validas.append(m)
                elif err.code() == KafkaError._PARTITION_EOF:
                    continue
                elif err.fatal():
                    raise KafkaException(err)
                else:
                    log.warning("erro do consumer: %s", err)
            if validas:
                inicio = time.monotonic()
                try:
                    contagem = proc.processar_lote(validas)
                except ErroDeConexao as e:
                    log.error("Postgres indisponível (%s); repetindo o lote em %.0fs", e, espera_db)
                    _voltar_ao_inicio(consumer, validas)
                    proc.fechar()
                    time.sleep(espera_db)
                    espera_db = min(espera_db * 2, 60)
                    continue
                espera_db = 1.0
                # COMMIT do Postgres feito: agora sim o offset
                t_banco = time.monotonic() - inicio
                consumer.commit(offsets=_offsets_para_commit(validas), asynchronous=False)
                M_LOTE.record(time.monotonic() - inicio)
                if log.isEnabledFor(logging.DEBUG):
                    log.debug("lote de %d: banco %.3fs, commit kafka %.3fs, atraso da 1a msg %.0f ms",
                              len(validas), t_banco, time.monotonic() - inicio - t_banco,
                              time.time() * 1000 - validas[0].timestamp()[1])
                for k, v in contagem.items():
                    totais[k] += v
            if time.monotonic() - ultimo_resumo >= 30:
                if any(totais.values()):
                    log.info("últimos 30s: %s", totais)
                totais = dict.fromkeys(totais, 0)
                ultimo_resumo = time.monotonic()
    finally:
        log.info("encerrando: %s", totais)
        try:
            consumer.close()
        finally:
            dlq.flush(10)
            proc.fechar()
            telemetry.shutdown()
            log.info("consumer encerrado")


if __name__ == "__main__":
    main()
