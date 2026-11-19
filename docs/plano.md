# Plano de implementação

Cada etapa termina com algo **utilizável pela interface** e implantado na EC2. Memória = soma típica dos containers em regime (`make mem`), sem contar SO/Docker (~200 MB).

| # | Etapa | Entrega funcional | Profiles | Memória típica |
|---|---|---|---|---|
| 0 | Fundação | Infra no ar, TLS, Grafana, Kafka, schemas aplicados | — | ~890 MB |
| 1 | CondoAdmin: acesso e cadastro | Login, perfis, TOTP, busca de morador, ficha da unidade | `condoadmin` | ~1,04 GB |
| 2 | CondoAdmin: boletos + outbox | Lista de boletos, 2ª via com PDF/link, **primeiros eventos no Kafka** | `+pipeline` (relay) | ~1,09 GB |
| 3 | CondoAdmin: chamados + analítico | Abertura em 2 etapas, protocolo, máquina de estados, tela do prestador, consumer analítico, primeiros dashboards de negócio | `pipeline` (completo) | ~1,15 GB |
| 4 | CondoAdmin: reservas + relatório | Calendário, regras, lista de espera, relatório mensal | — | ~1,16 GB |
| 5 | CRM | API REST com token, OpenAPI, UI de histórico, sync de moradores, evento `interacao.registrada` | `+crm` | ~1,25 GB |
| 6 | Seed completo + dashboards | 12 meses de histórico realista, backfill analítico, 6 dashboards | — | ~1,35 GB |
| 7 | Operação | Restore testado, alertas, teste de carga (k6), endurecimento | — | ~1,35 GB |

---

## Etapa 0 — Fundação

**Entrega:** `tofu apply` cria VPC, SG, EC2, EIP, S3 e IAM. O bootstrap instala Docker, gera os segredos e sobe Caddy, Postgres, Kafka, OTel Collector, Prometheus, Loki, Tempo e Grafana. As migrations dos três bancos são aplicadas e o backup cron fica configurado.

**Teste manual**
1. `https://grafana.<dom>` → login `admin` (senha em SSM `/condofacil/app/grafana_admin_password`). Os 4 datasources devem estar verdes em *Connections*.
2. `https://admin.<dom>` → certificado válido e página "Sistema temporariamente indisponível" (502 tratado, a app ainda não existe).
3. Na instância: `make topics` mostra os 8 tópicos e `make migrate` responde `migrations ok` sem aplicar nada novo.
4. `sudo BACKUP_BUCKET=<bucket> infra/bootstrap/backup-postgres.sh` → 4 objetos em `s3://<bucket>/postgres/AAAA/MM/DD/`.

**Kafka:** tópicos criados e vazios, exceto `otel.*`, que ainda não recebe nada porque nenhuma app manda OTLP.
**Grafana:** Explore → Prometheus: `system_memory_usage_bytes`, `container_memory_usage_total_bytes`, `postgresql_backends`.
**Memória:** postgres 150 · kafka 360 · otel 70 · prometheus 100 · loki 80 · tempo 60 · grafana 100 · caddy 20 · proxy 8 → **~890 MB**.

## Etapa 1 — CondoAdmin: acesso e cadastro

**Entrega**
- Login com sessão do Django no banco, Argon2, bloqueio de 15 min após 5 falhas, auditoria de login. TOTP obrigatório para `gestor` (QR code no 1º acesso, segredo cifrado com Fernet).
- Busca de morador por telefone (aceita `(11) 98765-4321`, `11987654321`, `+55…`), CPF (valida DV) ou unidade (condomínio + bloco + número). Resultado paginado de 20 em 20.
- Ficha do morador: unidades, vínculos, telefones, últimos chamados e reservas (vazios por enquanto).
- Seed base: 40 condomínios, ~3.000 unidades, ~4.500 moradores, prestadores e usuários de teste (`atendente1`, `gestor1`, `prestador1`).
- Instrumentação OTel: traces por request, logs estruturados, métricas HTTP.

**Teste manual:** errar a senha 5× e ver a mensagem genérica "Usuário ou senha inválidos" (e o bloqueio na auditoria). Entrar como `gestor1` e configurar o TOTP. Buscar um telefone formatado de três jeitos e chegar ao mesmo morador.
**Kafka:** nenhum evento de domínio ainda. `otel.traces` e `otel.logs` começam a receber (`make consume t=otel.logs`).
**Grafana:** Explore → Tempo: traces `GET /moradores/buscar` com spans do Postgres. Loki: `{service_name="condoadmin"}`. Prometheus: `http_server_request_duration_seconds_count{service_name="condoadmin"}`.
**Memória:** +150 MB (condoadmin) → **~1,04 GB**.

## Etapa 2 — Boletos, 2ª via e outbox relay

**Entrega**
- Lista de boletos por unidade (pago, aberto, vencido derivado), com composição (taxa ordinária, fundo de reserva, água, rateio).
- 2ª via: recalcula multa de 2% e juros de 1% a.m. *pro rata die*, gera novo vencimento, linha digitável e código de barras FEBRABAN válidos (DV módulo 10/11), PDF via WeasyPrint e link com token que expira em 72 h. Protocolo `SV-AAAA-NNNNNN`. Confirmação em modal.
- Seed: 12 meses de boletos com inadimplência realista (~9% de atraso no mês, ~4% crônicos).
- `outbox-relay`: LISTEN/NOTIFY + poll de 5 s, envelope CloudEvents, `traceparent`, retry com backoff e marcação `publicado_em`.

**Teste manual:** buscar uma unidade inadimplente, emitir a 2ª via, conferir multa e juros no PDF e baixar pelo link. Depois da expiração, o link mostra "Link inválido ou expirado".
**Kafka:** `make consume t=condoadmin.boletos` → `boleto.segunda_via_emitida` com key = `boleto_id`. Também aparecem eventos `morador.atualizado` do seed (se ele rodar com triggers ligadas).
**Grafana:** trace único atravessando *POST emitir 2ª via → INSERT → relay publish* (pelo `traceparent`). Métrica `outbox_pendentes` em ~0.
**Memória:** +45 MB (relay) + ~10 MB do pico do WeasyPrint → **~1,09 GB**.

## Etapa 3 — Chamados e pipeline analítico

**Entrega**
- Abertura: condomínio → unidade (obrigatória só para algumas subcategorias, a "chatice") → categoria → subcategoria dependente (recarrega a página, como no legado), descrição ≥ 20 caracteres, prioridade sugerida pela subcategoria, tela de revisão e confirmação, protocolo `CH-AAAA-NNNNNN`.
- Lista com filtros e paginação. Detalhe com botões gerados a partir de `chamado_transicoes`, comentário obrigatório onde exigido e histórico.
- Perfil prestador: só vê os chamados atribuídos a ele; aceita, executa e resolve.
- `analytics-consumer`: idempotente por `event_id`, upserts por `ultimo_evento_em`, DLQ após 3 tentativas.
- Dashboards: *Chamados abertos por condomínio* e *Tempo médio de resolução*.

**Teste manual:** abrir um chamado de "Vazamento vindo de outra unidade" sem unidade e receber o erro genérico "Verifique os campos destacados". Seguir o fluxo `aberto → em_triagem → atribuido` (gestor) `→ em_execucao → resolvido` (prestador) `→ fechado` (atendente). Tentar pular etapa via POST forjado: a trigger rejeita.
**Kafka:** `condoadmin.chamados` com `chamado.criado` e um `chamado.status_alterado` por transição, todos com a mesma key. Lag do grupo `analytics-consumer` em 0.
**Grafana:** o chamado aparece em "abertos por condomínio" em segundos e, depois de fechado, entra no tempo médio de resolução.
**Memória:** +60 MB (consumer) → **~1,15 GB**.

## Etapa 4 — Reservas e relatório mensal

**Entrega**
- Calendário mensal por espaço com dias livres, parciais e lotados.
- Regras: antecedência mínima e máxima, horário de funcionamento, duração máxima, limite mensal por unidade, bloqueio de inadimplente (boleto vencido há mais de 30 dias) e cancelamento com antecedência mínima.
- Conflito tratado pelo `EXCLUDE` do banco. Se o horário está ocupado, a tela oferece lista de espera. Cancelar uma reserva promove o primeiro da fila.
- Relatório mensal por condomínio: arrecadação × inadimplência, chamados por categoria, SLA, reservas. Sai em HTML imprimível e PDF.
- Dashboard *Reservas por espaço*.

**Teste manual:** reservar o salão para daqui a 1 dia, quando o mínimo é 48 h, e ver o erro. Reservar 3× no mesmo mês para ver o limite. Duas abas tentando o mesmo horário: uma consegue e a outra cai na lista de espera. Cancelar a primeira promove a segunda.
**Kafka:** `reserva.criada`, `reserva.lista_espera_entrada`, `reserva.status_alterado` (cancelada) e `reserva.lista_espera_promovida`.
**Memória:** sem serviço novo → **~1,16 GB**.

## Etapa 5 — CRM de atendimento

**Entrega**
- API `/api/v1`: `GET /moradores?telefone=`, `GET /moradores/{id}/interacoes`, `POST /interacoes` (com `Idempotency-Key`), `GET /motivos`. Bearer token com escopos, rate limit por token e `/docs` (Swagger) mais `/openapi.json`.
- UI: login, busca por telefone, linha do tempo de interações e formulário de registro, que aceita o protocolo do CondoAdmin como referência.
- Sync de moradores via `condoadmin.moradores`.
- Evento `interacao.registrada` via outbox.

**Teste manual:** criar um token na UI de supervisor e fazer `curl` em cada endpoint. Repetir o POST com a mesma `Idempotency-Key` e receber a mesma resposta. Mudar o telefone de um morador no CondoAdmin e ver o CRM atualizado em segundos.
**Kafka:** `crm.interacoes` com `interacao.registrada`. O grupo `crm-sync-moradores` lê `condoadmin.moradores`.
**Grafana:** *Contatos por motivo e por dia* começa a ter dados reais.
**Memória:** +85 MB (crm) → **~1,25 GB**.

## Etapa 6 — Seed completo, backfill e dashboards finais

**Entrega:** seed idempotente (semente fixa, `ON CONFLICT`) com todos os volumes. O backfill gera os eventos históricos na outbox com o `ocorrido_em` original. Seis dashboards versionados em `deploy/grafana/dashboards/`: contatos por motivo/dia, tempo de resolução, chamados abertos por condomínio, reservas por espaço, erros por serviço e latência por endpoint (p50/p95/p99).
**Kafka:** cerca de 60 mil eventos no backfill, drenados em poucos minutos.
**Memória:** pico de ~1,6 GB durante o backfill (Postgres e Kafka sob carga) e ~1,35 GB em regime.

## Etapa 7 — Operação

**Entrega:** script de restore testado numa instância descartável, alertas do Grafana (5xx > 1%, lag > 1000, outbox pendente > 5 min, disco > 80%, backup ausente há 26 h), teste de carga com k6 (50 atendentes simultâneos), headers de segurança revisados e `pip-audit` no CI (GitHub Actions gratuito para repositório público).
**Memória:** igual à etapa 6. O relatório do k6 documenta o p95 e a memória sob carga.
