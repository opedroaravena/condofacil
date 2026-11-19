"""chamado.criado / chamado.status_alterado -> fato_chamados, fato_chamado_transicoes, dim_condominio.

Ordem e reentrega:
* Os dois tipos carregam o snapshot completo do chamado (chamado_snapshot() em
  condoadmin/sql/002_outbox.sql), então um status_alterado que chegue antes do criado
  (backfill, reentrega) cria a linha com todas as colunas NOT NULL.
* O "estado atual" (status, prioridade, prestador...) só é sobrescrito por evento mais
  novo (ultimo_evento_em). Empate de horário (várias transições na mesma transação têm
  o mesmo now()): status_alterado vence, criado não — a ordem de chegada dentro da
  partição é a ordem da outbox.
* triado_em, resolvido_em, fechado_em, cancelado_em e reaberturas são RECALCULADOS a
  partir de fato_chamado_transicoes (append-only por event_id) a cada transição. Assim o
  resultado não depende da ordem de chegada e todos usam o ocorrido_em do evento.
"""
from __future__ import annotations

from typing import Any

from ..envelope import Evento
from .comum import PayloadInvalido, obrigatorio, upsert_dim_condominio

UPSERT_FATO = """
INSERT INTO fato_chamados AS f (chamado_id, protocolo, condominio_id, categoria, subcategoria,
    prioridade, canal_origem, status_atual, prestador_id, criado_em, prazo_sla, ultimo_evento_em)
VALUES (%(chamado_id)s, %(protocolo)s, %(condominio_id)s, %(categoria)s, %(subcategoria)s,
    %(prioridade)s, %(canal_origem)s, %(status_atual)s, %(prestador_id)s,
    %(criado_em)s::timestamptz, %(prazo_sla)s::timestamptz, %(ultimo_evento_em)s)
ON CONFLICT (chamado_id) DO UPDATE SET
    protocolo = EXCLUDED.protocolo, condominio_id = EXCLUDED.condominio_id,
    categoria = EXCLUDED.categoria, subcategoria = EXCLUDED.subcategoria,
    prioridade = EXCLUDED.prioridade, canal_origem = EXCLUDED.canal_origem,
    status_atual = EXCLUDED.status_atual, prestador_id = EXCLUDED.prestador_id,
    criado_em = EXCLUDED.criado_em, prazo_sla = EXCLUDED.prazo_sla,
    ultimo_evento_em = EXCLUDED.ultimo_evento_em
WHERE f.ultimo_evento_em < EXCLUDED.ultimo_evento_em
   OR (%(vence_empate)s AND f.ultimo_evento_em = EXCLUDED.ultimo_evento_em)
"""

INSERT_TRANSICAO = """
INSERT INTO fato_chamado_transicoes (event_id, chamado_id, condominio_id, status_anterior, status_novo, ocorrido_em)
VALUES (%(event_id)s, %(chamado_id)s, %(condominio_id)s, %(status_anterior)s, %(status_novo)s, %(ocorrido_em)s)
ON CONFLICT (event_id) DO NOTHING
"""

# Marcos derivados das transições. resolvido_em só vale enquanto o chamado está
# resolvido/fechado: uma reabertura (resolvido -> em_execucao) o zera, como no CondoAdmin.
RECALCULAR_MARCOS = """
UPDATE fato_chamados f SET
    triado_em    = t.triado_em,
    resolvido_em = CASE WHEN f.status_atual IN ('resolvido', 'fechado') THEN t.ultimo_resolvido END,
    fechado_em   = t.fechado_em,
    cancelado_em = t.cancelado_em,
    reaberturas  = t.reaberturas
FROM (
    SELECT min(ocorrido_em) FILTER (WHERE status_anterior = 'aberto')      AS triado_em,
           max(ocorrido_em) FILTER (WHERE status_novo = 'resolvido')       AS ultimo_resolvido,
           max(ocorrido_em) FILTER (WHERE status_novo = 'fechado')         AS fechado_em,
           max(ocorrido_em) FILTER (WHERE status_novo = 'cancelado')       AS cancelado_em,
           count(*) FILTER (WHERE status_anterior IN ('resolvido', 'fechado')
                              AND status_novo NOT IN ('fechado', 'cancelado'))::smallint AS reaberturas
      FROM fato_chamado_transicoes WHERE chamado_id = %(chamado_id)s
) t
WHERE f.chamado_id = %(chamado_id)s
  AND (f.triado_em, f.resolvido_em, f.fechado_em, f.cancelado_em, f.reaberturas) IS DISTINCT FROM
      (t.triado_em, CASE WHEN f.status_atual IN ('resolvido', 'fechado') THEN t.ultimo_resolvido END,
       t.fechado_em, t.cancelado_em, t.reaberturas)
"""


def linha_fato(ev: Evento) -> dict[str, Any]:
    d = ev.data
    alterado = ev.type == "chamado.status_alterado"
    status = obrigatorio(d, "status_novo") if alterado else obrigatorio(d, "status")
    return {
        "chamado_id": int(obrigatorio(d, "chamado_id")),
        "protocolo": obrigatorio(d, "protocolo"),
        "condominio_id": int(obrigatorio(d, "condominio_id")),
        "categoria": obrigatorio(d, "categoria"),
        "subcategoria": obrigatorio(d, "subcategoria"),
        "prioridade": obrigatorio(d, "prioridade"),
        "canal_origem": obrigatorio(d, "canal_origem"),
        "status_atual": status,
        "prestador_id": d.get("prestador_id"),
        "criado_em": obrigatorio(d, "criado_em"),
        "prazo_sla": obrigatorio(d, "prazo_sla"),
        "ultimo_evento_em": ev.time,
        "vence_empate": alterado,
    }


def linha_transicao(ev: Evento) -> dict[str, Any]:
    d = ev.data
    return {
        "event_id": ev.id,
        "chamado_id": int(obrigatorio(d, "chamado_id")),
        "condominio_id": int(obrigatorio(d, "condominio_id")),
        "status_anterior": obrigatorio(d, "status_anterior"),
        "status_novo": obrigatorio(d, "status_novo"),
        "ocorrido_em": ev.time,
    }


def aplicar(cur, ev: Evento) -> None:
    if ev.type not in ("chamado.criado", "chamado.status_alterado"):
        raise PayloadInvalido(f"tipo inesperado para chamados: {ev.type}")
    fato = linha_fato(ev)
    transicao = linha_transicao(ev) if ev.type == "chamado.status_alterado" else None
    upsert_dim_condominio(cur, ev)
    cur.execute(UPSERT_FATO, fato)
    if transicao is not None:
        cur.execute(INSERT_TRANSICAO, transicao)
        cur.execute(RECALCULAR_MARCOS, {"chamado_id": transicao["chamado_id"]})
