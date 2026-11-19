#!/usr/bin/env bash
# Aplica migrations SQL em ordem, uma transação por arquivo, registrando em
# schema_migrations (com checksum: arquivo já aplicado e alterado = erro).
#
# Uso: scripts/migrate.sh            # todos os bancos
#      scripts/migrate.sh crm        # só um
set -euo pipefail
cd "$(dirname "$0")/.."

dir_of() { case "$1" in condoadmin) echo condoadmin/sql;; crm) echo crm/sql;; analytics) echo pipeline/sql;;
  *) echo "banco desconhecido: $1" >&2; exit 2;; esac; }
sha() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"
# MIGRATE_PSQL permite rodar fora do Compose (dev/CI), ex.:
#   MIGRATE_PSQL="psql -h localhost -p 54329 -U postgres" scripts/migrate.sh
PSQL="${MIGRATE_PSQL:-$COMPOSE exec -T postgres psql -U postgres} -v ON_ERROR_STOP=1 -qAt"

migrate_db() {
  local db="$1" dir; dir="$(dir_of "$1")"
  $PSQL -d "$db" -c "CREATE TABLE IF NOT EXISTS schema_migrations (
      arquivo text PRIMARY KEY, sha256 char(64) NOT NULL, aplicado_em timestamptz NOT NULL DEFAULT now());"
  for f in "$dir"/[0-9][0-9][0-9]_*.sql; do
    local name sum applied
    name="$(basename "$f")"
    sum="$(sha "$f")"
    applied="$($PSQL -d "$db" -c "SELECT sha256 FROM schema_migrations WHERE arquivo = '$name'")"
    if [[ -n "$applied" ]]; then
      [[ "$applied" == "$sum" ]] || { echo "ERRO: $db/$name já aplicado e foi alterado" >&2; exit 1; }
      continue
    fi
    echo "→ $db: aplicando $name"
    { echo "BEGIN;"; cat "$f"; echo;
      echo "INSERT INTO schema_migrations (arquivo, sha256) VALUES ('$name', '$sum');"
      echo "COMMIT;"; } | $PSQL -d "$db"
  done
}

if [[ $# -gt 0 ]]; then migrate_db "$1"; else for db in condoadmin crm analytics; do migrate_db "$db"; done; fi
echo "migrations ok"
