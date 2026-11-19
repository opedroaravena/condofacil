# Eventos de domínio

## Envelope (CloudEvents 1.0, JSON estruturado)

O relay monta o envelope a partir da linha da outbox:

```json
{
  "specversion": "1.0",
  "id": "8d0c5b8e-6f1e-4d7a-9a51-2f0f6c1b9e10",
  "source": "condoadmin",
  "type": "chamado.status_alterado",
  "subject": "48213",
  "time": "2026-11-19T14:32:05.120-03:00",
  "datacontenttype": "application/json",
  "dataschema": "condofacil/chamado.status_alterado/v1",
  "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
  "data": { "...": "payload da outbox" }
}
```

- **Key Kafka** = `aggregate_id`, o que garante ordem por chamado, reserva ou boleto dentro da partição.
- **Headers Kafka**: `ce_type`, `ce_id`, `traceparent`. Este último liga o trace da tela ao trace do consumer no Tempo.
- **Entrega:** at-least-once. O consumer deduplica por `id` (PK de `eventos_recebidos`).

## Catálogo

| Tópico | Tipo | Produtor | Origem |
|---|---|---|---|
| `condoadmin.chamados` | `chamado.criado` | CondoAdmin | trigger AFTER INSERT em `chamados` |
| `condoadmin.chamados` | `chamado.status_alterado` | CondoAdmin | trigger AFTER UPDATE OF status |
| `condoadmin.boletos` | `boleto.segunda_via_emitida` | CondoAdmin | trigger em `boleto_emissoes` |
| `condoadmin.reservas` | `reserva.criada`, `reserva.status_alterado` | CondoAdmin | triggers em `reservas` |
| `condoadmin.reservas` | `reserva.lista_espera_entrada`, `reserva.lista_espera_{promovida,expirada,cancelada}` | CondoAdmin | trigger em `lista_espera` |
| `condoadmin.moradores` | `morador.atualizado` (snapshot completo) | CondoAdmin | triggers em `moradores`, `morador_telefones`, `vinculos` |
| `crm.interacoes` | `interacao.registrada` | CRM | a própria aplicação, na transação |
| `dlq.analytics` | mensagem original + erro | analytics-consumer | falha de processamento após 3 tentativas |
| `otel.traces`, `otel.logs` | OTLP JSON | OTel Collector | toda a telemetria das apps |

## Consumidores

| Grupo | Lê | Escreve |
|---|---|---|
| `analytics-consumer` | chamados, boletos, reservas, interações | banco `analytics` |
| `crm-sync-moradores` | `condoadmin.moradores` | `crm.moradores`, `crm.canais_contato` |
