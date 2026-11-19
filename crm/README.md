# CRM de Atendimento

Sistema "de 2022" que registra cada contato: canal, motivo, resumo, atendente e resultado. Tem API REST para integrações (URA, bot de WhatsApp) e uma UI mínima para os atendentes.

## Decisões

- **FastAPI + SQLAlchemy Core (psycopg 3).** OpenAPI em `/docs` e `/openapi.json`, gerado dos modelos Pydantic.
- **Autenticação por token.** O token tem o formato `cfk_<prefixo>_<segredo>`. Só o SHA-256 vai para o banco; o prefixo serve para localizar o registro e aparece nos logs. Escopos: `moradores:ler`, `interacoes:ler`, `interacoes:escrever` e `motivos:ler`. `Idempotency-Key` no POST.
- **UI em HTMX + Jinja**, sem build de front-end. A sessão é um cookie opaco, com o hash dela em `sessoes_web` e CSRF por sessão.
- **Cadastro próprio.** `moradores.ref_condoadmin` aponta para o legado e é alimentado pelo tópico `condoadmin.moradores`. Contatos de números desconhecidos ficam com `morador_id = NULL`.
- **Outbox gravada pela própria app**, na mesma transação da interação (sistema novo, feito do jeito certo).

## Endpoints (v1)

| Método | Rota | Escopo |
|---|---|---|
| GET | `/api/v1/moradores?telefone=5511987654321` | moradores:ler |
| GET | `/api/v1/moradores/{id}/interacoes?pagina=1` | interacoes:ler |
| POST | `/api/v1/interacoes` | interacoes:escrever |
| GET | `/api/v1/motivos` | motivos:ler |

## Status

Etapa 5 implementada.

- `app/main.py`: fábrica `criar_app()` (uvicorn `--factory app.main:criar_app`), `/healthz`, `/docs` e `/openapi.json`.
- `app/api/`: API v1 (Bearer `cfk_…`, escopos, expiração, revogação, rate limit de 60/min por token, `Idempotency-Key`, problem+json).
  Também há `GET /api/v1/interacoes/{id}`, que é o alvo do header `Location`.
- `app/web/`: UI em Jinja2 + HTMX (`static/htmx.min.js`, htmx 2.0.4 vendorizado): login, busca, linha do tempo, registro e tokens do supervisor.
- `app/sync_moradores.py`: consumer `crm-sync-moradores` numa thread do lifespan.
- `sql/002_idempotencia_corpo_hash.sql`: hash do corpo na tabela `idempotencia`, usado para responder 422 quando o corpo muda.

Variáveis além das do compose: `CRM_SYNC_ENABLED` (padrão true), `CRM_SYNC_TOPIC` (padrão `condoadmin.moradores`),
`CRM_SYNC_GROUP`, `CRM_DB_POOL_MAX` (padrão 5), `CRM_RATE_LIMIT_POR_MINUTO` (padrão 60) e `CRM_COOKIE_SECURE` (padrão true).

Primeiro supervisor: `CRM_SENHA=... python -m app.cli criar-atendente --login x --nome "..." --email ... --papel supervisor`.

Testes: `uv venv --python 3.12 && uv pip install -e ".[test]" && .venv/bin/pytest`. Eles criam e apagam bancos
`test_crm_*` e, quando há Kafka local, um tópico `test.crm.moradores.*`.
