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

Até agora só existe o schema (`sql/`). O código entra na etapa 5.
