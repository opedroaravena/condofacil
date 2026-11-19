#!/bin/bash
# Cria bancos de teste isolados (pipe_condoadmin, pipe_crm, pipe_analytics) a partir
# dos SQL do repositório, com os mesmos privilégios de deploy/postgres/init.
# Uso: PGHOST=localhost PGPORT=54329 ./setup_dbs.sh [prefixo]
set -euo pipefail
P="${1:-pipe}"
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
export PGHOST="${PGHOST:-localhost}" PGPORT="${PGPORT:-54329}" PGUSER="${PGUSER:-postgres}"
PSQL="psql -v ON_ERROR_STOP=1 -q"

for db in condoadmin crm analytics; do
  $PSQL -d postgres -c "DROP DATABASE IF EXISTS ${P}_${db} WITH (FORCE)"
  $PSQL -d postgres -c "CREATE DATABASE ${P}_${db}"
  $PSQL -d postgres -c "REVOKE ALL ON DATABASE ${P}_${db} FROM PUBLIC"
done
$PSQL -d postgres -c "GRANT CONNECT ON DATABASE ${P}_condoadmin, ${P}_crm TO outbox_relay"
$PSQL -d postgres -c "GRANT CONNECT ON DATABASE ${P}_analytics TO analytics_writer, grafana_ro"

for db in condoadmin crm; do
  $PSQL -d "${P}_${db}" -c "GRANT USAGE ON SCHEMA public TO outbox_relay"
  for f in "$ROOT/$db"/sql/[0-9][0-9][0-9]_*.sql; do $PSQL -d "${P}_${db}" -f "$f"; done
  # Reaplica o GRANT da outbox (o DO block do SQL já faz, mas garantimos)
  $PSQL -d "${P}_${db}" -c "GRANT SELECT ON outbox TO outbox_relay; GRANT UPDATE (publicado_em, tentativas, ultimo_erro) ON outbox TO outbox_relay"
done

$PSQL -d "${P}_analytics" <<SQL
GRANT USAGE ON SCHEMA public TO analytics_writer, grafana_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO analytics_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO analytics_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO analytics_writer;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO grafana_ro;
SQL
for f in "$ROOT"/pipeline/sql/[0-9][0-9][0-9]_*.sql; do $PSQL -d "${P}_analytics" -f "$f"; done
echo "ok: ${P}_condoadmin ${P}_crm ${P}_analytics"
