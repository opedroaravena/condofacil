# Pipeline de dados

Montado pela área de operações depois dos dois sistemas.

```
condoadmin.outbox ┐                  ┌─► condoadmin.* ─┐
                  ├─► outbox-relay ──┤                 ├─► analytics-consumer ─► banco analytics ─► Grafana
crm.outbox ───────┘                  └─► crm.*  ───────┘          │
                                                                   └─► dlq.analytics (após 3 falhas)
```

Uma imagem (`Dockerfile`, python:3.12-slim-bookworm, usuário não-root) e dois processos:

```bash
python -m pipeline.relay      # outbox-relay
python -m pipeline.consumer   # analytics-consumer
```

```
pipeline/
├── Dockerfile · pyproject.toml          (versões exatas)
├── pipeline/
│   ├── relay.py                          outbox → Kafka
│   ├── consumer.py                       Kafka → analytics (micro-batch, DLQ, lag)
│   ├── envelope.py                       CloudEvents 1.0 (montagem e validação)
│   ├── handlers/                         um módulo por domínio (chamados, boletos, reservas, interações)
│   ├── telemetry.py · config.py
├── sql/                                  001_analytics (destino) · 002_ops_backups
└── tests/                                pytest + tests/integration (bancos/tópicos isolados)
```

## outbox-relay

| Variável | Padrão | |
|---|---|---|
| `SOURCES` | — | `nome=dsn, nome2=dsn2` (espaços e quebras de linha tolerados; `nome` vira o `source` do CloudEvent) |
| `KAFKA_BOOTSTRAP` | — | |
| `BATCH_SIZE` | 200 | linhas por lote |
| `POLL_INTERVAL` | 5 | poll de segurança (s) |
| `BACKOFF_MAX` | 300 | teto do backoff (s) |
| `KAFKA_QUEUE_MAX_KB` | 2048 | fila local do librdkafka |
| `TOPIC_PREFIX` | vazio | só para testes (`pipetest.` → `pipetest.condoadmin.chamados`) |

- **Uma conexão por origem** (o papel `outbox_relay` tem `CONNECTION LIMIT 4`), numa thread
  por origem. O producer é compartilhado entre as threads.
- **Lote:** `SELECT ... WHERE publicado_em IS NULL ORDER BY id LIMIT 200 FOR UPDATE SKIP LOCKED`,
  produz, **espera todos os delivery reports** e, na mesma transação, marca `publicado_em`
  (sucesso) ou `tentativas += 1, ultimo_erro` (falha), e então faz COMMIT. As linhas ficam
  travadas enquanto o Kafka confirma, então duas réplicas nunca publicam a mesma linha ao
  mesmo tempo. Funciona só com `SELECT` + `UPDATE(publicado_em, tentativas, ultimo_erro)`:
  `FOR UPDATE` exige UPDATE em pelo menos uma coluna (testado com o papel real).
- **LISTEN só enquanto ocioso.** Ao drenar, o relay fica em `UNLISTEN`. Antes de dormir, faz
  `LISTEN outbox`, confere se sobrou pendente (fecha a janela de corrida) e espera um NOTIFY
  ou 5 s. Motivo: o backfill insere 60 mil linhas de uma vez, ou seja, 60 mil NOTIFY, e o
  psycopg guardava todos em memória (~20 MB medidos).
- **Producer:** `enable.idempotence=true`, `acks=all`, lz4, `message.timeout.ms=30000`.
- **Falha de entrega:** a linha volta a pendente com `ultimo_erro` e fica de fora por um
  backoff exponencial em memória (2^tentativas s, até `BACKOFF_MAX`). Se o lote inteiro falhar
  (Kafka fora), a thread da origem também espera com backoff. Não há limite de tentativas: uma
  linha "envenenada" fica pendente e dispara o alerta de outbox.
- **Envelope** (docs/contratos.md): `{specversion, id, source, type, subject, time, datacontenttype,
  dataschema, [traceparent], data}`. `time` é `ocorrido_em` no fuso de São Paulo, com
  microssegundos. `data` é o `payload::text` embutido sem recodificar. Key = `aggregate_id`.
  Headers: `ce_type`, `ce_id`, `ce_source` e `traceparent`.
- **SIGTERM:** termina o lote corrente (espera entregas por no máximo mais 5 s; o que não
  confirmar conta como falha e sai na próxima execução), faz flush e encerra a telemetria.
  Testado: encerra em menos de 10 s mesmo com o Kafka sem responder.

## analytics-consumer

| Variável | Padrão | |
|---|---|---|
| `KAFKA_BOOTSTRAP`, `KAFKA_GROUP_ID`, `TOPICS`, `DATABASE_URL` | — | ver docker-compose |
| `BATCH_SIZE` | 500 | máximo de mensagens por lote/transação |
| `MAX_TENTATIVAS` | 3 | falhas até a DLQ |
| `DLQ_TOPIC` | `dlq.analytics` | |
| `LAG_INTERVAL` | 15 | intervalo das estatísticas do librdkafka (s) |
| `TOPIC_PREFIX` | vazio | só para testes (aplicado a `TOPICS` e à DLQ) |

- **Micro-batch.** Espera a 1ª mensagem (até 1 s) e leva junto o que já estiver na fila local,
  até 500. O lote inteiro é aplicado numa transação; depois do COMMIT, o offset (último+1 por
  partição) é commitado de forma síncrona. *Por quê:* no backfill o custo dominante é o COMMIT
  (fsync) e o commit de offset; um por lote em vez de um por mensagem dá ~2.800 eventos/s
  aqui (60 mil em ~20 s). No dia a dia, o lote tem 1 mensagem e a latência ponta a ponta
  (INSERT na outbox → linha no fato) medida foi de ~15 ms.
- **Falha num lote:** ROLLBACK e reprocessamento mensagem a mensagem, cada uma em sua transação,
  com até 3 tentativas. Na 3ª falha, grava em `eventos_rejeitados` + envia a mensagem original
  (headers originais + `dlq_erro`, `dlq_topic_origem`, `dlq_particao`, `dlq_offset`) à DLQ, espera a
  confirmação e segue. A rejeição é idempotente por (tópico, partição, offset). Sem SAVEPOINT por
  mensagem: centenas de subtransações por transação degradam os snapshots do Postgres.
- **Postgres fora** não conta como falha da mensagem: reconecta com backoff e faz *seek* para o
  início do lote.
- **Idempotência:** `INSERT INTO eventos_recebidos ... ON CONFLICT DO NOTHING RETURNING 1`. Sem
  linha = duplicado, e o handler não roda. Tipos sem handler (ex.: `morador.atualizado`) são
  registrados e ignorados.
- **Handlers** (`pipeline/handlers/`), todos com o `ocorrido_em` do evento (nunca `now()`):

  | type | escreve |
  |---|---|
  | `chamado.criado`, `chamado.status_alterado` | `fato_chamados` (upsert por `ultimo_evento_em`), `fato_chamado_transicoes`, `dim_condominio` |
  | `boleto.segunda_via_emitida` | `fato_segundas_vias`, `dim_condominio` |
  | `reserva.criada`, `reserva.status_alterado` | `fato_reservas` (upsert por `ultimo_evento_em`), `dim_condominio` |
  | `reserva.lista_espera_*` | `fato_lista_espera` |
  | `interacao.registrada` | `fato_interacoes` |

- **Chamados fora de ordem.** Os dois tipos carregam o snapshot completo (`chamado_snapshot()`),
  então um `status_alterado` que chega antes do `criado` já cria a linha com as colunas NOT NULL.
  O estado atual só é sobrescrito por evento mais novo. Em empate de horário (várias transições na
  mesma transação têm o mesmo `now()`), `status_alterado` vence e `criado` não. `triado_em` (1ª
  saída de `aberto`), `resolvido_em` (último `resolvido`, zerado por reabertura), `fechado_em`,
  `cancelado_em` e `reaberturas` (saídas de `resolvido` que não foram para `fechado`) são
  **recalculados a partir de `fato_chamado_transicoes`** a cada transição, então o resultado
  independe da ordem de chegada.
- **Traces:** o span `<tópico> process` (CONSUMER) de cada mensagem usa como pai o `traceparent`
  do header (ou o do envelope).
- **Lag:** estatísticas do librdkafka (`consumer_lag` = high watermark − offset **commitado**). Uma
  versão com RPCs síncronas por partição travava o laço por 6 a 7 s a cada 15 s.

## Métricas (nomes exatos no Prometheus)

O exporter `prometheus` do collector (contrib 0.111, `resource_to_telemetry_conversion`) normaliza
os nomes: counters ganham `_total`, a unidade `s` vira `_seconds`. Todas as séries trazem também
`job` (= service.name), `service_name`, `deployment_environment` e os atributos `telemetry_sdk_*`.

| Prometheus | Tipo | Labels próprios | Origem (instrumento OTel) |
|---|---|---|---|
| `outbox_pendentes` | gauge | `source` | `outbox_pendentes` (observable gauge, sem unidade), atualizado a cada ≤ 5 s |
| `outbox_publicados_total` | counter | `source`, `topic` | `outbox_publicados` |
| `outbox_erros_total` | counter | `source`, `tipo` (`entrega`, `lote`, `banco`, `interno`) | `outbox_erros` |
| `outbox_atraso_publicacao_seconds_bucket` / `_sum` / `_count` | histogram | `source` | `outbox_atraso_publicacao` (unit `s`): ocorrido_em → confirmação do Kafka |
| `kafka_consumer_lag` | gauge | `topic`, `partition` | `kafka_consumer_lag` |
| `consumer_eventos_processados_total` | counter | `event_type` | `consumer_eventos_processados` |
| `consumer_eventos_duplicados_total` | counter | `event_type` | `consumer_eventos_duplicados` |
| `consumer_eventos_ignorados_total` | counter | `event_type` | `consumer_eventos_ignorados` (tipo sem handler) |
| `consumer_eventos_rejeitados_total` | counter | `topic` | `consumer_eventos_rejeitados` (enviados à DLQ) |
| `consumer_lote_duracao_seconds_bucket` / `_sum` / `_count` | histogram | — | `consumer_lote_duracao` (unit `s`) |

Os counters só aparecem depois do primeiro incremento (ex.: `outbox_erros_total` não existe até a
primeira falha). O histograma de atraso fica em meses durante o backfill, o que é esperado.

> Os nomes, tipos, unidades e atributos OTLP acima foram conferidos capturando o OTLP real dos
> dois processos. A forma final no Prometheus aplica as regras de normalização do collector 0.111;
> o collector em si não foi executado neste teste.

**Traces:** o relay cria um span `outbox publish` (PRODUCER) por lote, e o `traceparent` dele vai em
todas as mensagens do lote. Se a aplicação gravar `traceparent` no payload da outbox, o relay cria
um span por mensagem, filho desse contexto, e o trace da tela continua até o consumer.

## Testes

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[test]'
tests/integration/setup_dbs.sh               # cria pipe_condoadmin, pipe_crm, pipe_analytics
.venv/bin/pytest -q                          # handlers e processador; os que usam banco pulam sem Postgres
```

Integração (bancos `pipe_*` e tópicos `pipetest.*`, nunca os de dev):
`tests/integration/dados.sql` e `dados_crm.sql` geram eventos pelas triggers/pela "app";
`injetar.py` publica eventos fora de ordem, duplicados e inválidos; `backfill_carga.sql` gera
60 mil eventos históricos numa transação.

## Memória (medida em macOS/arm64, OTel ligado e exportando)

| | ocioso | pico no backfill de 60 mil | meta |
|---|---|---|---|
| relay | 36 MB footprint / 40 MB RSS | 51 MB footprint / 61–66 MB RSS | < 60 MB (limite 64) |
| consumer | 37 MB / 40 MB | 46 MB / 62 MB (junto com o relay) · 65 MB / 86 MB (recuperando 60 mil de backlog) | < 90 MB (limite 96) |

"Footprint" (`vmmap`) conta só a memória própria do processo. O RSS do `ps` no macOS também conta
páginas compartilhadas de bibliotecas do sistema. Confira com `docker stats` na EC2.
