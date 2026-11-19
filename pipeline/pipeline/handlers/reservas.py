"""reserva.criada / reserva.status_alterado -> fato_reservas (estado, por ultimo_evento_em);
reserva.lista_espera_* -> fato_lista_espera (ocorrência, por event_id)."""
from __future__ import annotations

from typing import Any

from ..envelope import Evento
from .comum import obrigatorio, upsert_dim_condominio

UPSERT_RESERVA = """
INSERT INTO fato_reservas AS r (reserva_id, protocolo, condominio_id, espaco_id, espaco_nome,
    unidade_id, data, inicio, fim, status_atual, criado_em, ultimo_evento_em)
VALUES (%(reserva_id)s, %(protocolo)s, %(condominio_id)s, %(espaco_id)s, %(espaco_nome)s,
    %(unidade_id)s, %(data)s::date, %(inicio)s::time, %(fim)s::time, %(status_atual)s,
    %(criado_em)s::timestamptz, %(ultimo_evento_em)s)
ON CONFLICT (reserva_id) DO UPDATE SET
    protocolo = EXCLUDED.protocolo, condominio_id = EXCLUDED.condominio_id,
    espaco_id = EXCLUDED.espaco_id, espaco_nome = EXCLUDED.espaco_nome,
    unidade_id = EXCLUDED.unidade_id, data = EXCLUDED.data, inicio = EXCLUDED.inicio,
    fim = EXCLUDED.fim, status_atual = EXCLUDED.status_atual, criado_em = EXCLUDED.criado_em,
    ultimo_evento_em = EXCLUDED.ultimo_evento_em
WHERE r.ultimo_evento_em < EXCLUDED.ultimo_evento_em
   OR (%(vence_empate)s AND r.ultimo_evento_em = EXCLUDED.ultimo_evento_em)
"""

INSERT_LISTA = """
INSERT INTO fato_lista_espera (event_id, espaco_id, unidade_id, data, status, ocorrido_em)
VALUES (%(event_id)s, %(espaco_id)s, %(unidade_id)s, %(data)s::date, %(status)s, %(ocorrido_em)s)
ON CONFLICT (event_id) DO NOTHING
"""


def linha_reserva(ev: Evento) -> dict[str, Any]:
    d = ev.data
    alterado = ev.type == "reserva.status_alterado"
    return {
        "reserva_id": int(obrigatorio(d, "reserva_id")),
        "protocolo": obrigatorio(d, "protocolo"),
        "condominio_id": int(obrigatorio(d, "condominio_id")),
        "espaco_id": int(obrigatorio(d, "espaco_id")),
        "espaco_nome": obrigatorio(d, "espaco_nome"),
        "unidade_id": int(obrigatorio(d, "unidade_id")),
        "data": obrigatorio(d, "data"),
        "inicio": obrigatorio(d, "inicio"),
        "fim": obrigatorio(d, "fim"),
        "status_atual": obrigatorio(d, "status_novo") if alterado else obrigatorio(d, "status"),
        "criado_em": obrigatorio(d, "criado_em"),
        "ultimo_evento_em": ev.time,
        "vence_empate": alterado,
    }


def linha_lista_espera(ev: Evento) -> dict[str, Any]:
    d = ev.data
    status = d.get("status") or ev.type.removeprefix("reserva.lista_espera_")
    if status == "entrada":
        status = "aguardando"
    return {
        "event_id": ev.id,
        "espaco_id": int(obrigatorio(d, "espaco_id")),
        "unidade_id": int(obrigatorio(d, "unidade_id")),
        "data": obrigatorio(d, "data"),
        "status": status,
        "ocorrido_em": ev.time,
    }


def aplicar_reserva(cur, ev: Evento) -> None:
    row = linha_reserva(ev)
    upsert_dim_condominio(cur, ev)
    cur.execute(UPSERT_RESERVA, row)


def aplicar_lista_espera(cur, ev: Evento) -> None:
    cur.execute(INSERT_LISTA, linha_lista_espera(ev))
