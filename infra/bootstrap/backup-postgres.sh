#!/bin/bash
# Dump diário de cada banco (formato custom, comprimido) + roles, enviado ao S3.
# Chamado pelo cron (/etc/cron.d/condofacil-backup), que define BACKUP_BUCKET.
# Restore: ver infra/README.md, seção "Restore".
set -euo pipefail

: "${BACKUP_BUCKET:?defina BACKUP_BUCKET}"
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
COMPOSE=(docker compose -f "$APP_DIR/deploy/docker-compose.yml" --env-file "$APP_DIR/deploy/.env")
STAMP="$(date +%Y%m%dT%H%M%S)"
PREFIX="s3://$BACKUP_BUCKET/postgres/$(date +%Y/%m/%d)"

log() { echo "$(date -Is) $*"; logger -t condofacil-backup "$*"; }

total=0
log "início → $PREFIX"
"${COMPOSE[@]}" exec -T postgres pg_dumpall -U postgres --globals-only --no-role-passwords \
  | gzip -9 | aws s3 cp - "$PREFIX/globals-$STAMP.sql.gz" --only-show-errors

for db in condoadmin crm analytics; do
  # pg_dump -Fc já comprime; streaming direto para o S3, sem ocupar disco local
  "${COMPOSE[@]}" exec -T postgres pg_dump -U postgres -Fc -Z 6 "$db" \
    | aws s3 cp - "$PREFIX/$db-$STAMP.dump" --only-show-errors
  size=$(aws s3api head-object --bucket "$BACKUP_BUCKET" \
           --key "${PREFIX#s3://$BACKUP_BUCKET/}/$db-$STAMP.dump" --query ContentLength --output text)
  # Dump vazio/minúsculo = algo errado (pg_dump falhou no meio do pipe)
  if [ "$size" -lt 1024 ]; then log "ERRO: dump de $db com $size bytes"; exit 1; fi
  log "ok $db ($size bytes)"
  total=$((total + size))
done

# Registro para o Grafana (alerta "backup ausente há mais de 26 h" lê vw_ultimo_backup)
"${COMPOSE[@]}" exec -T postgres psql -U postgres -d analytics -v ON_ERROR_STOP=1 -qc \
  "INSERT INTO ops_backups (destino, bytes, bancos) VALUES ('$PREFIX', $total, '{condoadmin,crm,analytics}')"
log "fim ($total bytes)"
