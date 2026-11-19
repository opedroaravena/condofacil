# Contratos entre componentes

Documento de referência para quem implementa CondoAdmin, CRM, pipeline e seed.
Quando algo aqui conflitar com o código, o código está errado.

## Runtime comum

- Python 3.12, imagens `python:3.12-slim-bookworm` (arm64 e amd64). Dependências
  fixadas em `pyproject.toml` (versões exatas) e instaladas com `pip install --no-cache-dir .`.
- Cada serviço HTTP escuta na porta 8000 do container e expõe `GET /healthz`, que
  responde 200 `{"status":"ok"}` e testa o banco com `SELECT 1`.
- Fuso: `America/Sao_Paulo`. Datas em `timestamptz`. Valores monetários em `Decimal`.
- Logs: logging padrão do Python, exportado via OTLP. Nada de `print`.

## OpenTelemetry (igual em todos os serviços)

- SDK configurado no código (sem `opentelemetry-instrument`): `TracerProvider`,
  `MeterProvider` e `LoggerProvider` com exportadores OTLP gRPC para
  `OTEL_EXPORTER_OTLP_ENDPOINT`. `service.name` vem de `OTEL_SERVICE_NAME`.
- `OTEL_SEMCONV_STABILITY_OPT_IN=http`: as métricas HTTP saem como
  `http.server.request.duration` (segundos), com `http.route`,
  `http.request.method` e `http.response.status_code`. No Prometheus:
  `http_server_request_duration_seconds_{bucket,count,sum}{service_name, http_route, http_request_method, http_response_status_code}`.
- Instrumentações: django ou fastapi, psycopg, logging (injeta trace_id), confluent-kafka
  quando houver.
- Se `OTEL_SDK_DISABLED=true` (testes e dev sem collector), nada é exportado e nada quebra.

## Bancos (papéis em deploy/postgres/init/00-roles-e-bancos.sh)

| Banco | Papel da app | Schema |
|---|---|---|
| condoadmin | condoadmin_app | condoadmin/sql/*.sql |
| crm | crm_app | crm/sql/*.sql |
| analytics | analytics_writer (escrita) · grafana_ro (leitura) | pipeline/sql/*.sql |

A outbox de condoadmin e crm é lida pelo papel `outbox_relay`.

## Hash de senha

**Parâmetros únicos nos dois sistemas: argon2id, m=19456 KiB (19 MiB), t=2, p=1**
(recomendação OWASP). Os padrões das bibliotecas (64 a 100 MiB por verificação) estouram
os containers de 128 a 224 MB. Hashes com parâmetros antigos são refeitos no login.

- CondoAdmin (`usuarios.senha_hash`): formato do Django,
  `argon2$argon2id$v=19$m=19456,t=2,p=1$<salt>$<hash>`, ou seja,
  `"argon2" + argon2.PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1).hash(senha)`.
  Na app, use uma subclasse de `Argon2PasswordHasher` com esses atributos, no topo de `PASSWORD_HASHERS`.
- CRM (`atendentes.senha_hash`): string PHC do argon2-cffi (`$argon2id$v=19$m=19456,t=2,p=1$...`),
  com `argon2.PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)`.

## TOTP (CondoAdmin, perfil gestor)

`usuarios.totp_secret` guarda o segredo base32 **cifrado com Fernet**, usando a chave
`TOTP_ENCRYPTION_KEY`. O seed cria os gestores com `totp_ativo=false` e `totp_secret NULL`.
O cadastro do TOTP acontece no primeiro login (QR code), e a partir daí ele é obrigatório.

## Contexto de sessão do CondoAdmin no banco

Em toda transação que altera `chamados.status`, a app executa
`SET LOCAL condoadmin.perfil = '<perfil>'` e `SET LOCAL condoadmin.usuario_id = '<id>'`.
A trigger usa esses valores para validar o perfil e preencher `usuario_id` no evento.

## Eventos

Os envelopes, tópicos e keys estão em docs/eventos.md. Os payloads de `condoadmin.*` são
exatamente os montados em condoadmin/sql/002_outbox.sql.

### `interacao.registrada` (tópico `crm.interacoes`, key = interacao_id)

```json
{
  "interacao_id": "uuid", "protocolo": "AT-2026-0001234",
  "morador_id": "uuid|null", "morador_ref_condoadmin": 123,
  "condominio_codigo": "CF012", "canal": "whatsapp", "direcao": "entrada",
  "motivo_codigo": "SEGUNDA_VIA_BOLETO", "motivo_grupo": "financeiro",
  "resultado": "resolvido", "atendente_id": "uuid", "atendente_nome": "Ana Souza",
  "referencia_externa": "SV-2026-000123|null",
  "iniciado_em": "ISO-8601", "finalizado_em": "ISO-8601", "duracao_seg": 312,
  "origem": "web|api|importacao"
}
```

O payload não leva `contato_valor` (telefone), por LGPD: o analítico não precisa dele.

### Envelope publicado no Kafka (relay)

O valor é o JSON CloudEvents:
`{specversion, id=event_id, source=<banco de origem>, type=event_type, subject=aggregate_id, time=ocorrido_em ISO-8601 com offset, datacontenttype, dataschema="condofacil/<type>/v1", data=payload}`.
Headers: `ce_type`, `ce_id`, `ce_source` e `traceparent` (quando houver contexto).
A key é `aggregate_id` (UTF-8).

## Ambiente local de desenvolvimento

- Postgres 16: `localhost:54329`, superusuário `postgres` (auth trust). Os papéis das apps
  têm a senha `dev`. Bancos de dev: `condoadmin`, `crm`, `analytics`, todos já migrados.
- Kafka 4.x KRaft: `localhost:19092`, com os tópicos de docs/eventos.md já criados.
- Binários: `/opt/homebrew/opt/postgresql@16/bin` (psql, etc.) e `/opt/homebrew/opt/kafka/bin`.
- Python 3.12: `uv` disponível (`uv venv --python 3.12`).
- Os testes criam bancos próprios a partir dos arquivos SQL e não mexem nos bancos de dev.
