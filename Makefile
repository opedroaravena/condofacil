COMPOSE := docker compose -f deploy/docker-compose.yml --env-file deploy/.env

.PHONY: help up down ps logs mem migrate topics consume seed backfill backup infra-plan infra-apply

help:            ## lista os alvos
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

up:              ## sobe os serviços (respeita COMPOSE_PROFILES do .env)
	$(COMPOSE) up -d --build
down:            ## para tudo (volumes preservados)
	$(COMPOSE) down
ps:              ## status dos serviços
	$(COMPOSE) ps
logs:            ## logs (make logs s=condoadmin)
	$(COMPOSE) logs -f --tail=100 $(s)
mem:             ## uso de memória por container
	docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}'; free -m
migrate:         ## aplica migrations SQL
	./scripts/migrate.sh
topics:          ## lista tópicos e offsets
	$(COMPOSE) exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe
consume:         ## lê um tópico do início (make consume t=condoadmin.chamados)
	$(COMPOSE) exec kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 \
	  --topic $(t) --from-beginning --property print.key=true --property print.timestamp=true
seed:            ## carga de dados sintéticos (make seed a="--reset")
	$(COMPOSE) --profile seed run --rm seed python -m seed $(a)
backfill:        ## eventos históricos na outbox (make backfill a="--desde 2026-01-01")
	$(COMPOSE) --profile seed run --rm seed python -m seed.backfill $(a)
backup:          ## roda o backup agora (na EC2)
	sudo --preserve-env=BACKUP_BUCKET ./infra/bootstrap/backup-postgres.sh
infra-plan:      ## tofu plan
	cd infra/terraform && tofu init -input=false && tofu plan
infra-apply:     ## tofu apply
	cd infra/terraform && tofu apply
