#!/usr/bin/env bash
# Reconcilia o banco analytics (montado por eventos) com as fontes da verdade.
# Uso local:  PSQL="psql -h localhost -p 54329 -U postgres" scripts/reconciliar.sh
# Na EC2:     scripts/reconciliar.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PSQL="${PSQL:-docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T postgres psql -U postgres}"
q() { $PSQL -d "$1" -Atc "$2"; }
falhas=0
compara() {  # descricao fonte analitico
  if [[ "$2" == "$3" ]]; then echo "  ok     $1"; else echo "  DIFERE $1"; echo "    fonte:     $2"; echo "    analytics: $3"; falhas=$((falhas+1)); fi
}

compara "chamados por status" \
  "$(q condoadmin "select string_agg(status||'='||n, ' ' order by status) from (select status, count(*) n from chamados group by 1) x")" \
  "$(q analytics  "select string_agg(status_atual||'='||n, ' ' order by status_atual) from (select status_atual, count(*) n from fato_chamados group by 1) x")"
compara "chamados resolvidos/fechados com resolvido_em (horas totais)" \
  "$(q condoadmin "select round(sum(extract(epoch from resolvido_em-criado_em))/3600) from chamados where resolvido_em is not null")" \
  "$(q analytics  "select round(sum(extract(epoch from resolvido_em-criado_em))/3600) from fato_chamados where resolvido_em is not null")"
compara "transições de chamado" \
  "$(q condoadmin "select count(*) from chamado_historico where status_anterior is not null")" \
  "$(q analytics  "select count(*) from fato_chamado_transicoes")"
compara "2ªs vias emitidas" \
  "$(q condoadmin "select count(*)||' / R$ '||sum(valor_atualizado) from boleto_emissoes")" \
  "$(q analytics  "select count(*)||' / R$ '||sum(valor_atualizado) from fato_segundas_vias")"
compara "reservas por status" \
  "$(q condoadmin "select string_agg(status||'='||n, ' ' order by status) from (select status, count(*) n from reservas group by 1) x")" \
  "$(q analytics  "select string_agg(status_atual||'='||n, ' ' order by status_atual) from (select status_atual, count(*) n from fato_reservas group by 1) x")"
compara "interações por motivo" \
  "$(q crm "select string_agg(codigo||'='||n, ' ' order by codigo) from (select m.codigo, count(*) n from interacoes i join motivos_contato m on m.id=i.motivo_id group by 1) x")" \
  "$(q analytics "select string_agg(motivo_codigo||'='||n, ' ' order by motivo_codigo) from (select motivo_codigo, count(*) n from fato_interacoes group by 1) x")"
compara "eventos rejeitados (DLQ)" "0" "$(q analytics "select count(*) from eventos_rejeitados")"

echo; [[ $falhas -eq 0 ]] && echo "reconciliação OK" || { echo "$falhas divergência(s)"; exit 1; }
