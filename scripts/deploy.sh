#!/usr/bin/env bash
# Deploy/atualização na instância: código → imagens → serviços → migrations.
# Uso (na instância): ./scripts/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f deploy/docker-compose.yml --env-file deploy/.env)

git pull --ff-only || echo "aviso: git pull falhou, seguindo com o código local"

"${COMPOSE[@]}" pull --ignore-buildable --quiet
# Build sequencial: na t4g.small, builds paralelos estouram a memória.
COMPOSE_PARALLEL_LIMIT=1 "${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d --remove-orphans

echo "aguardando postgres..."
until "${COMPOSE[@]}" exec -T postgres pg_isready -U postgres -q; do sleep 2; done
./scripts/migrate.sh

"${COMPOSE[@]}" ps --format 'table {{.Service}}\t{{.Status}}'
docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'
