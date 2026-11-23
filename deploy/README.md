# deploy — Docker Compose

## Serviços

| Serviço | Imagem | Exposto | Limite | Típico |
|---|---|---|---|---|
| caddy | caddy:2.8.4-alpine | 80, 443, 443/udp | 48M | 20M |
| postgres | postgres:16.6-alpine | — | 320M | 150M |
| kafka | apache/kafka:3.9.1 (KRaft) | — | 512M | 360M |
| kafka-init | (mesma) | one-shot | 256M | — |
| volume-init | busybox | one-shot | 16M | — |
| docker-proxy | tecnativa/docker-socket-proxy | — | 24M | 8M |
| otel-collector | otel/opentelemetry-collector-contrib:0.111.0 | — | 192M | 70M (picos de ~150M em backfill) |
| prometheus | prom/prometheus:v2.55.1 | — | 192M | 110M |
| loki | grafana/loki:3.2.1 | — | 192M | 90M |
| tempo | grafana/tempo:2.6.1 | — | 160M | 80M |
| grafana | grafana/grafana-oss:11.3.1 | via Caddy | 192M | 110M |
| condoadmin | build `../condoadmin` | via Caddy | 224M | 150M |
| crm | build `../crm` | via Caddy | 128M | 85M |
| outbox-relay | build `../pipeline` | — | 64M | 45M |
| analytics-consumer | build `../pipeline` | — | 96M | 60M |
| kafka-ui *(debug)* | kafbat/kafka-ui | 127.0.0.1:8080 | 320M | 250M |

Todas as imagens existem para arm64. As versões estão fixadas, e atualizar é uma decisão consciente (PR que muda a tag).

## Como o orçamento de 2 GiB fecha

- A soma dos **limites** é ~2,0 GiB, mas limite é teto, não reserva. O **uso típico** com tudo ligado fica em ~1,35 GiB.
- O SO, o Docker e o cache de página ocupam ~200–350 MB.
- 2 GiB de swap com `swappiness=10` absorvem picos raros: build de imagem, WeasyPrint, backfill.
- Os maiores consumidores estão domados: Kafka com heap de 256 MB e SerialGC, Postgres com `shared_buffers=96MB`, `memory_limiter` no Collector e retenções curtas (Prometheus 7d/1 GB, Loki 7d, Tempo 72h).
- O `kafka-ui` é JVM e fica num profile de debug. Suba, use e derrube.

## Profiles por etapa

```bash
COMPOSE_PROFILES=                          # etapa 0: só infraestrutura
COMPOSE_PROFILES=condoadmin                # etapa 1
COMPOSE_PROFILES=condoadmin,pipeline       # etapas 2–4
COMPOSE_PROFILES=condoadmin,pipeline,crm   # etapa 5+
```

## Comandos úteis

```bash
make mem                              # memória por container + free -m
make topics                           # tópicos, partições, offsets
make consume t=condoadmin.chamados    # lê eventos desde o início
make logs s=outbox-relay
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec postgres psql -U postgres -d condoadmin
```

## Rodar localmente (Docker Desktop)

```bash
cp deploy/.env.example deploy/.env     # BASE_DOMAIN=localhost
make up && make migrate
```

O Caddy emite certificados locais para `admin.localhost` e similares. A maioria dos navegadores resolve `*.localhost` para 127.0.0.1.
