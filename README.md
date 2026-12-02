# CondoFácil - sistemas internos de uma administradora de condomínios

Administradora fictícia com 40 condomínios, ~3.000 unidades e ~4.500 moradores. A empresa cresceu aos poucos e por isso tem:

- **CondoAdmin**: o ERP legado de operações. Server-side, sem API, com as "chatices" de sempre.
- **CRM de atendimento**: sistema mais novo, com API REST e histórico de interações.
- **Pipeline de dados**: montado depois pela área de operações. Outbox → Kafka → analítico, mais observabilidade completa.

Tudo é open source, roda em **uma EC2 t4g.small** com Docker Compose e custa **≈ US$ 17,60/mês**.

## Mapa do repositório

```
condofacil/
├── README.md                    ← você está aqui
├── Makefile                     ← atalhos (make help)
├── docs/
│   ├── arquitetura.md           ← diagrama, decisões, custos
│   ├── eventos.md               ← catálogo de eventos e tópicos
│   └── plano.md                 ← etapas, testes manuais, memória
├── infra/
│   ├── README.md                ← como provisionar, restore, custos
│   ├── terraform/               ← OpenTofu/Terraform: VPC, SG, EC2, EIP, S3, IAM, SSM
│   └── bootstrap/
│       ├── bootstrap.sh.tftpl   ← user_data: swap, Docker, segredos, DuckDNS, cron, deploy
│       └── backup-postgres.sh   ← pg_dump diário → S3
├── deploy/
│   ├── README.md                ← serviços, memória, portas
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── caddy/Caddyfile
│   ├── postgres/init/           ← bancos e papéis (1º boot)
│   ├── kafka/create-topics.sh
│   ├── otel/config.yaml
│   ├── prometheus/  loki/  tempo/
│   └── grafana/{provisioning,dashboards}/
├── condoadmin/                  ← Django (etapas 1–4)
│   ├── README.md
│   └── sql/                     ← 001_schema · 002_outbox · 003_dados_referencia
├── crm/                         ← FastAPI + HTMX (etapa 5)
│   ├── README.md
│   └── sql/001_schema.sql
├── pipeline/                    ← relay da outbox + consumer analítico (etapas 2–3)
│   ├── README.md
│   └── sql/001_analytics.sql
├── seed/                        ← gerador de dados sintéticos (etapas 1, 2 e 6)
│   └── README.md
└── scripts/
    ├── migrate.sh               ← aplica */sql/NNN_*.sql com checksum
    └── deploy.sh                ← pull → build → up → migrate
```

Estrutura de cada aplicação, criada nas etapas seguintes:

```
condoadmin/                         crm/                              pipeline/
├── Dockerfile                      ├── Dockerfile                    ├── Dockerfile
├── pyproject.toml                  ├── pyproject.toml                ├── pyproject.toml
├── manage.py                       ├── app/                          ├── pipeline/
├── condoadmin/  (settings, urls,   │   ├── main.py  (FastAPI)        │   ├── relay.py
│   otel.py, middleware.py)         │   ├── api/  (v1: moradores,     │   ├── consumer.py
├── contas/      (login, TOTP,      │   │   interacoes, motivos)      │   ├── handlers/ (por tipo
│   perfis, bloqueio)               │   ├── web/  (HTMX + Jinja)      │   │   de evento)
├── cadastro/    (moradores,        │   ├── auth.py (tokens, sessão)  │   └── envelope.py
│   unidades, busca)                │   ├── sync_moradores.py         └── tests/
├── financeiro/  (boletos, 2ª via,  │   └── db.py                     seed/
│   febraban.py, pdf)               ├── templates/                    ├── pyproject.toml
├── chamados/                       └── tests/                        ├── seed/ (geradores por
├── reservas/                                                         │   domínio, cpf.py, br.py)
├── relatorios/                                                       └── backfill.py
├── templates/  static/
└── tests/
```

## Começo rápido

```bash
# 1. Infra (na sua máquina)
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # preencha domínio, token DuckDNS, repo
tofu init && tofu apply

# 2. Acompanhe o bootstrap (~6 min)
$(tofu output -raw ssm_session)
sudo tail -f /var/log/condofacil-bootstrap.log

# 3. Na instância, ative as etapas implantadas
cd /opt/condofacil
sed -i 's/^COMPOSE_PROFILES=.*/COMPOSE_PROFILES=condoadmin/' deploy/.env
./scripts/deploy.sh && make mem
```

Depois da primeira subida, popule e verifique:

```bash
make seed a="--reset" && make backfill   # 12 meses de histórico + ~63 mil eventos na outbox
scripts/reconciliar.sh                   # analytics (via Kafka) bate com as fontes?
```

Leia na ordem: [docs/arquitetura.md](docs/arquitetura.md), [docs/plano.md](docs/plano.md), [infra/README.md](infra/README.md) e [deploy/README.md](deploy/README.md). Os contratos entre componentes estão em [docs/contratos.md](docs/contratos.md).

## Estado

As etapas 1 a 7 estão implementadas. Verificações, todas rodadas localmente (Postgres 16 + Kafka 4 em macOS, sem Docker):

| Componente | Testes automatizados | Ponta a ponta |
|---|---|---|
| CondoAdmin (Django) | 81 pytest | `scripts/e2e_condoadmin.py`: login, busca em 3 formatos, 2ª via + PDF, fluxo de chamado com prestador, POST forjado barrado pela trigger |
| CRM (FastAPI) | 97 pytest | `scripts/e2e_crm.py`: token criado pela UI, API REST, idempotência, UI HTMX |
| Pipeline | 34 pytest | outbox → Kafka → analytics: 63.429 eventos em ~20 s; `scripts/reconciliar.sh` sem divergências; sync de moradores CondoAdmin → CRM em < 1 s |
| Seed | 20 pytest | Idempotente, 35.316 códigos de barras idênticos aos da implementação FEBRABAN do CondoAdmin |

**Ainda não verificado** (falta Docker na máquina de desenvolvimento):
- build das imagens e `docker compose up`;
- memória dos containers no Linux ARM;
- OTel Collector, Prometheus, Loki e Tempo de verdade: os nomes das métricas nos dashboards e o PromQL/LogQL seguem a normalização documentada do collector 0.111, mas não foram executados;
- alertas carregados num Grafana.

O primeiro `deploy.sh` na EC2 é onde isso se confirma: rode `make mem` e abra os dashboards.

Para desenvolver localmente sem Docker, cada componente tem um `.venv` (`uv venv --python 3.12`) e testes que criam bancos descartáveis; veja o README de cada um.
