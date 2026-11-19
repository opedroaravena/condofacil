# Pipeline de dados

Montado pela área de operações depois dos dois sistemas.

```
condoadmin.outbox ┐                  ┌─► condoadmin.* ─┐
                  ├─► outbox-relay ──┤                 ├─► analytics-consumer ─► banco analytics ─► Grafana
crm.outbox ───────┘                  └─► crm.*  ───────┘          │
                                                                   └─► dlq.analytics (após 3 falhas)
```

## outbox-relay

- Conecta nos dois bancos com o papel `outbox_relay`, que só tem `SELECT` e `UPDATE(publicado_em, tentativas, ultimo_erro)` na outbox.
- Acorda por `LISTEN outbox` e faz poll de segurança a cada 5 s. Lê lotes de 200 com `FOR UPDATE SKIP LOCKED`, publica com `acks=all` e idempotência do producer, e marca `publicado_em`.
- O envelope é CloudEvents. Key = `aggregate_id`. Headers `ce_type`, `ce_id` e `traceparent`.
- Métricas: `outbox_pendentes`, `outbox_publicados_total` e `outbox_erros_total`, por origem.

## analytics-consumer

- Grupo `analytics-consumer`, com commit manual **depois** do COMMIT no Postgres.
- Idempotência: `INSERT INTO eventos_recebidos ... ON CONFLICT DO NOTHING`. Se nada foi inserido, o evento é duplicado e o handler não roda.
- Fatos de estado (`fato_chamados`, `fato_reservas`) só são atualizados se `ocorrido_em > ultimo_evento_em`.
- Falha 3× → `eventos_rejeitados` e tópico `dlq.analytics`, e o consumo continua.

## Bibliotecas

`confluent-kafka` (librdkafka, Apache-2.0), `psycopg[binary]` 3 e `opentelemetry-*`.

## Status

Até agora só existe o schema analítico (`sql/`). O relay entra na etapa 2 e o consumer na etapa 3.
