# Arquitetura do CondoFácil

## Visão geral

```
                    Atendentes · Gestores · Prestadores (navegador)
                                        │ HTTPS 443 (Let's Encrypt)
                     DuckDNS / Route 53 ─► Elastic IP
┌─────────────────────────── EC2 t4g.small · Ubuntu 24.04 · 2 GiB RAM + 2 GiB swap ─────────────────────────┐
│                                                                                                            │
│  ┌───────────┐  admin.<dom>   ┌──────────────────────────┐                                                 │
│  │  Caddy    │───────────────►│ CondoAdmin (legado)      │──┐                                              │
│  │  TLS/ACME │                │ Django · SSR · sessão    │  │ SQL                                          │
│  │  HTTP/3   │  crm.<dom>     ├──────────────────────────┤  │       ┌──────────── PostgreSQL 16 ─────────┐ │
│  │           │───────────────►│ CRM (novo)               │──┼──────►│ condoadmin │   crm    │ analytics  │ │
│  │           │                │ FastAPI · REST+token     │  │       │ triggers ─►│ app ────►│ fatos +    │ │
│  │           │  grafana.<dom> │ UI HTMX · OpenAPI        │  │       │ outbox     │ outbox   │ views      │ │
│  └───────────┘──────┐         └───────────▲──────────────┘  │       └─────┬──────┴────┬─────┴─────▲──────┘ │
│                     │                     │ consome         │             │ poll +    │           │ upsert │
│                     │                     │ moradores       │             │ LISTEN    │           │ idemp. │
│                     │                     │           ┌─────┴─────────────▼───────────▼──┐  ┌─────┴──────┐ │
│                     │                     │           │ outbox-relay                     │  │ analytics- │ │
│                     │                     │           └───────────────┬──────────────────┘  │ consumer   │ │
│                     │                     │                           ▼ produce             └─────▲──────┘ │
│                     │            ┌────────┴───────────────────────────────────────────────────────┴─────┐  │
│                     │            │ Apache Kafka 3.9 (KRaft, 1 nó)                                       │  │
│                     │            │ condoadmin.chamados · .boletos · .reservas · .moradores              │  │
│                     │            │ crm.interacoes · dlq.analytics · otel.logs · otel.traces             │  │
│                     │            └──────────────────────────────────────────────────────▲───────────────┘  │
│                     │                                                                   │ kafka exporter   │
│   apps ── OTLP/gRPC ─────────────────────────────────────────────► OpenTelemetry Collector                 │
│   (traces, logs, métricas)                    hostmetrics · docker_stats · postgresql ─┤                   │
│                     │                                          ┌────────────┬──────────┼────────────┐      │
│                     │                                          ▼            ▼          ▼            │      │
│                     └──────────────────────► Grafana ◄──── Tempo        Loki     :8889 ◄─ Prometheus│      │
│                                              (+ datasource Postgres analytics, read-only)                  │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
      cron 03:15 → pg_dump -Fc (3 bancos + roles) ─► S3 (gateway endpoint, SSE, versionado, expira 14d)
      Segredos ─► SSM Parameter Store (SecureString, tier standard)
```

## Decisões técnicas

### Por que CondoAdmin e CRM são sistemas separados

Não é uma escolha "de arquitetura bonita": é a história da empresa, e o sistema precisa refletir isso.

1. **Épocas e donos diferentes.** O CondoAdmin é o ERP operacional de ~2014, feito por uma software house, dono do cadastro, do financeiro e dos chamados. O CRM nasceu em ~2022, quando o volume de WhatsApp explodiu e a gestão do atendimento passou a pedir métricas (motivo, tempo, resultado) que o legado não registrava.
2. **Ritmos de mudança diferentes.** Mexer no CondoAdmin é caro e arriscado (boleto errado vira processo). O CRM muda toda semana. Separar isola o risco.
3. **Contratos diferentes.** O legado não tem API: integra-se por tela (o atendente digita duas vezes) e, depois, por triggers + outbox instalados pela operação **sem alterar o código**. O CRM já nasceu com API REST + OpenAPI, para URA e bot.
4. **Cadastro duplicado de propósito.** O CRM tem sua própria cópia de moradores (`ref_condoadmin`), atualizada pelo tópico `condoadmin.moradores`, além de contatos desconhecidos que só existem nele. Divergências (telefone novo no CRM e antigo no CondoAdmin) acontecem de verdade e ficam visíveis.
5. **Bancos separados, mesma instância.** Um banco Postgres por sistema, com papéis distintos e sem *grants* cruzados: nenhum sistema faz JOIN no outro. Compartilhar a instância é só uma questão de custo (um Postgres de 150 MB contra três).

### Stack

| Camada | Escolha | Por quê | Alternativa descartada |
|---|---|---|---|
| Legado | **Django 5 + templates** | Sessão, CSRF, hash de senha (Argon2), forms e validação "de verdade" já prontos; tem cara de sistema interno antigo. Models `managed=False` sobre o SQL. | FastAPI+Jinja: obrigaria reescrever sessão, CSRF e forms à mão |
| CRM | **FastAPI + SQLAlchemy Core + HTMX** | OpenAPI automático, tokens, async; UI sem build de JS (HTMX ≈ 14 KB) | React/Next: build, Node e memória sem ganho para 3 telas |
| Schema | **SQL-first** (`*/sql/NNN_*.sql` + `scripts/migrate.sh`) | Triggers, EXCLUDE, domínios e funções são o núcleo das regras e não cabem bem em migrations de ORM | Alembic/Django migrations como fonte da verdade |
| Banco | **PostgreSQL 16** | `EXCLUDE USING gist` impede overbooking de reservas; domínios validam CPF/CNPJ/telefone; LISTEN/NOTIFY acorda o relay | — |
| Broker | **Apache Kafka 3.9 em KRaft** | Apache-2.0 (open source de fato). JVM limitada a 256 MB de heap + SerialGC cabe em ~360 MB | **Redpanda**: o Community Edition é **BSL 1.1** (*source-available*, não open source). Pela regra "se houver alternativa open source, use-a", fica Kafka. Como o protocolo é o mesmo, trocar é só mudar um serviço no Compose |
| Integração de eventos | **Transactional outbox + relay** | Evento e mudança gravados na mesma transação, sem *dual write*. At-least-once e dedupe por `event_id` | Publicar no Kafka direto do request (perde evento se o Kafka cair) |
| Telemetria | **OTel Collector → Tempo / Loki / Prometheus** | Um ponto de entrada; as apps só falam OTLP. O Collector também coleta host, containers e Postgres, então não há exporters extras | cAdvisor (~100 MB), postgres_exporter (+1 container) |
| Proxy/TLS | **Caddy 2** | ACME automático, HTTP/3, config de 30 linhas | Traefik: mais memória e mais config para o mesmo resultado |
| PDF | **WeasyPrint** | HTML/CSS → PDF, BSD | wkhtmltopdf (abandonado) |
| IaC | **OpenTofu** (compatível com Terraform) | MPL-2.0. O Terraform virou BSL na 1.6; o código roda nos dois | — |
| DNS | **DuckDNS** (ou Route 53 se já houver zona) | Gratuito, aceita subdomínios (`admin.x.duckdns.org`) | — |

### Por que um único Postgres com três bancos

- Custo e memória: um processo, um `shared_buffers`.
- Isolamento lógico garantido por papéis (`condoadmin_app`, `crm_app`, `outbox_relay`, `analytics_writer`, `grafana_ro`, `otel_monitor`), cada um com `CONNECT` só no seu banco.
- O analítico fica em banco separado para que uma query pesada do Grafana (`statement_timeout=15s`, `read_only`) nunca encoste nas tabelas transacionais.

### Segurança (resumo)

- Só as portas 80 e 443 (TCP/UDP) abertas. SSH fica fechado por padrão e o acesso é por **SSM Session Manager**.
- IMDSv2 obrigatório com *hop limit* 1: containers não alcançam as credenciais da instância.
- A role IAM só tem `PutObject/GetObject` em `postgres/*` do bucket, sem `DeleteObject`. Com o versionamento ligado, nem um host comprometido apaga os backups.
- Segredos são gerados no primeiro boot e guardados no SSM. O `.env` (modo 600) é derivado deles.
- O Docker socket fica atrás de um proxy somente leitura (`docker-proxy`).
- A admin API do Caddy escuta só no loopback do container.

## Custo mensal estimado (us-east-1, on-demand)

| Item | Cálculo | US$/mês |
|---|---|---|
| EC2 t4g.small (2 vCPU ARM, 2 GiB) | 0,0168 × 730 h | 12,26 |
| EBS gp3 20 GiB (3000 IOPS/125 MB/s inclusos) | 0,08 × 20 | 1,60 |
| IPv4 público (Elastic IP associado) | 0,005 × 730 h | 3,65 |
| S3 backups (~1 GiB com 14 dias + versões) | 0,023/GB + PUTs | 0,05 |
| Transferência de saída | 100 GB/mês grátis (suficiente) | 0,00 |
| S3 Gateway Endpoint, SSM Parameter Store standard, Session Manager | gratuitos | 0,00 |
| DuckDNS + Let's Encrypt | gratuitos | 0,00 |
| **Total** | | **≈ 17,56** |
| *Opcional:* hosted zone Route 53 | 0,50 + consultas | +0,51 |
| *Opcional:* t3.small (x86) no lugar da t4g | 0,0208 × 730 | +2,92 |
| *Economia:* Savings Plan / RI 1 ano sem entrada (t4g) | ≈ −37% na EC2 | ≈ −4,50 |

**sa-east-1 (São Paulo)** sai em ≈ US$ 26–27/mês (EC2 ≈ 19,9, gp3 ≈ 3,0, IPv4 3,65) e **estoura o alvo**. A latência a partir de us-east-1 é de ~110–130 ms, aceitável para um sistema interno. Se a LGPD exigir dados no Brasil, a saída é sa-east-1 com RI de 1 ano (≈ US$ 20).

> Preços de referência da AWS no fim de 2025/2026; confira na calculadora antes de aplicar. Uma variável `cpu_credits = "standard"` impede cobrança de burst da família T.
