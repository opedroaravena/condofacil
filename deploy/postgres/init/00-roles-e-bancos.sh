#!/bin/bash
# Executado UMA vez pelo entrypoint oficial do postgres, quando o volume está vazio.
# Cria um banco por sistema e um papel de mínimo privilégio por consumidor.
set -euo pipefail

: "${CONDOADMIN_DB_PASSWORD:?}" "${CRM_DB_PASSWORD:?}" "${RELAY_DB_PASSWORD:?}"
: "${ANALYTICS_DB_PASSWORD:?}" "${GRAFANA_DB_PASSWORD:?}" "${OTEL_DB_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE condoadmin_app  LOGIN PASSWORD '${CONDOADMIN_DB_PASSWORD}' CONNECTION LIMIT 15;
CREATE ROLE crm_app         LOGIN PASSWORD '${CRM_DB_PASSWORD}'        CONNECTION LIMIT 10;
CREATE ROLE outbox_relay    LOGIN PASSWORD '${RELAY_DB_PASSWORD}'      CONNECTION LIMIT 4;
CREATE ROLE analytics_writer LOGIN PASSWORD '${ANALYTICS_DB_PASSWORD}' CONNECTION LIMIT 4;
CREATE ROLE grafana_ro      LOGIN PASSWORD '${GRAFANA_DB_PASSWORD}'    CONNECTION LIMIT 5;
-- Receiver postgresql do OTel Collector (estatísticas, sem acesso a dados)
CREATE ROLE otel_monitor    LOGIN PASSWORD '${OTEL_DB_PASSWORD}'       CONNECTION LIMIT 3 IN ROLE pg_monitor;

CREATE DATABASE condoadmin;
CREATE DATABASE crm;
CREATE DATABASE analytics;

REVOKE ALL ON DATABASE condoadmin, crm, analytics FROM PUBLIC;
GRANT CONNECT ON DATABASE condoadmin TO condoadmin_app, outbox_relay;
GRANT CONNECT ON DATABASE crm        TO crm_app, outbox_relay;
GRANT CONNECT ON DATABASE analytics  TO analytics_writer, grafana_ro;
GRANT CONNECT ON DATABASE condoadmin, crm, analytics TO otel_monitor;

ALTER ROLE grafana_ro SET statement_timeout = '15s';
ALTER ROLE grafana_ro SET default_transaction_read_only = on;
SQL

# Privilégios padrão: tabelas criadas pelo superusuário (migrations) já nascem
# acessíveis ao papel da aplicação dona do banco.
grant_defaults() {
  local db="$1" role="$2"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" <<SQL
GRANT USAGE ON SCHEMA public TO ${role};
ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ${role};
ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO ${role};
ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO ${role};
SQL
}
grant_defaults condoadmin condoadmin_app
grant_defaults crm crm_app
grant_defaults analytics analytics_writer

for db in condoadmin crm; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" \
       -c "GRANT USAGE ON SCHEMA public TO outbox_relay;"
done
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname analytics <<SQL
GRANT USAGE ON SCHEMA public TO grafana_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE ${POSTGRES_USER} IN SCHEMA public GRANT SELECT ON TABLES TO grafana_ro;
SQL

# Estatísticas de queries (útil para achar as telas lentas do legado)
for db in condoadmin crm analytics; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" \
       -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;"
done
