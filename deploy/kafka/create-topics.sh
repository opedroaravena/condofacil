#!/bin/bash
# Tópicos do CondoFácil. 1 nó → replication-factor 1. Partições: 3 nos tópicos de
# domínio (key = id do agregado garante ordem por chamado/reserva), 1 no resto.
set -euo pipefail
BS="${BOOTSTRAP:-kafka:9092}"
K="${KAFKA_TOPICS:-/opt/kafka/bin/kafka-topics.sh}"

create() {  # nome partições retenção_ms
  $K --bootstrap-server "$BS" --create --if-not-exists --topic "$1" \
     --partitions "$2" --replication-factor 1 \
     --config retention.ms="$3" --config cleanup.policy=delete >/dev/null
  echo "ok: $1"
}
SETE_DIAS=$((7 * 24 * 3600 * 1000))
UM_DIA=$((24 * 3600 * 1000))

create condoadmin.chamados   3 "$SETE_DIAS"
create condoadmin.boletos    3 "$SETE_DIAS"
create condoadmin.reservas   3 "$SETE_DIAS"
create condoadmin.moradores  1 "$SETE_DIAS"
create crm.interacoes        3 "$SETE_DIAS"
create dlq.analytics         1 "$SETE_DIAS"
# Publicados pelo OTel Collector (telemetria crua para quem quiser consumir)
create otel.logs             1 "$UM_DIA"
create otel.traces           1 "$UM_DIA"

$K --bootstrap-server "$BS" --list
