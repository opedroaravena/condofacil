"""boleto.segunda_via_emitida -> fato_segundas_vias (ocorrência, append-only por event_id)."""
from __future__ import annotations

from typing import Any

from ..envelope import Evento
from .comum import obrigatorio, upsert_dim_condominio

INSERT = """
INSERT INTO fato_segundas_vias (event_id, boleto_id, condominio_id, unidade_id, competencia,
    valor_original, valor_atualizado, dias_atraso, canal, ocorrido_em)
VALUES (%(event_id)s, %(boleto_id)s, %(condominio_id)s, %(unidade_id)s, %(competencia)s::date,
    %(valor_original)s, %(valor_atualizado)s, %(dias_atraso)s, %(canal)s, %(ocorrido_em)s)
ON CONFLICT (event_id) DO NOTHING
"""


def linha(ev: Evento) -> dict[str, Any]:
    d = ev.data
    return {
        "event_id": ev.id,
        "boleto_id": int(obrigatorio(d, "boleto_id")),
        "condominio_id": int(obrigatorio(d, "condominio_id")),
        "unidade_id": int(obrigatorio(d, "unidade_id")),
        "competencia": obrigatorio(d, "competencia"),
        "valor_original": obrigatorio(d, "valor_original"),
        "valor_atualizado": obrigatorio(d, "valor_atualizado"),
        "dias_atraso": int(d.get("dias_atraso") or 0),
        "canal": obrigatorio(d, "canal"),
        "ocorrido_em": ev.time,
    }


def aplicar(cur, ev: Evento) -> None:
    row = linha(ev)
    upsert_dim_condominio(cur, ev)
    cur.execute(INSERT, row)
