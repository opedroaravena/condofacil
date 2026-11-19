#!/usr/bin/env bash
# Cria (ou recria) um banco de teste com o schema do CondoAdmin e os mesmos
# privilégios do banco de produção (deploy/postgres/init/00-roles-e-bancos.sh).
# Uso: scripts/criar_banco_teste.sh test_ca_dev
# Nunca toca nos bancos de dev (condoadmin, crm, analytics).
set -euo pipefail
cd "$(dirname "$0")/.."
DB="${1:?informe o nome do banco (test_ca_*)}"
[[ "$DB" == test_ca_* ]] || { echo "o nome deve começar com test_ca_" >&2; exit 2; }
PSQL="${PSQL:-psql -h ${PGHOST:-localhost} -p ${PGPORT:-54329} -U postgres} -v ON_ERROR_STOP=1 -qAt"
$PSQL -d postgres -c "DROP DATABASE IF EXISTS $DB WITH (FORCE)"
$PSQL -d postgres -c "CREATE DATABASE $DB"
$PSQL -d "$DB" <<SQL
REVOKE ALL ON DATABASE $DB FROM PUBLIC;
GRANT CONNECT ON DATABASE $DB TO condoadmin_app;
GRANT USAGE ON SCHEMA public TO condoadmin_app;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO condoadmin_app;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO condoadmin_app;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO condoadmin_app;
SQL
for f in sql/[0-9][0-9][0-9]_*.sql; do
  { echo "BEGIN;"; cat "$f"; echo; echo "COMMIT;"; } | $PSQL -d "$DB" >/dev/null
done
echo "banco $DB pronto"
