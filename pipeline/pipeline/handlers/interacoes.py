"""interacao.registrada (CRM) -> fato_interacoes (append-only por interacao_id)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..envelope import Evento
from .comum import obrigatorio

INSERT = """
INSERT INTO fato_interacoes (interacao_id, protocolo, morador_identificado, canal, motivo_codigo,
    motivo_grupo, resultado, atendente, condominio_codigo, referencia_externa, iniciado_em, duracao_seg)
VALUES (%(interacao_id)s, %(protocolo)s, %(morador_identificado)s, %(canal)s, %(motivo_codigo)s,
    %(motivo_grupo)s, %(resultado)s, %(atendente)s, %(condominio_codigo)s, %(referencia_externa)s,
    %(iniciado_em)s::timestamptz, %(duracao_seg)s)
ON CONFLICT (interacao_id) DO NOTHING
"""


def linha(ev: Evento) -> dict[str, Any]:
    d = ev.data
    iniciado = obrigatorio(d, "iniciado_em")
    duracao = d.get("duracao_seg")
    if duracao is None:
        fim = obrigatorio(d, "finalizado_em")
        duracao = (datetime.fromisoformat(fim) - datetime.fromisoformat(iniciado)).total_seconds()
    return {
        "interacao_id": obrigatorio(d, "interacao_id"),
        "protocolo": obrigatorio(d, "protocolo"),
        # morador_id (uuid do CRM) é a identificação; morador_ref_condoadmin pode faltar
        # mesmo com morador identificado (contato existe só no CRM)
        "morador_identificado": d.get("morador_id") is not None,
        "canal": obrigatorio(d, "canal"),
        "motivo_codigo": obrigatorio(d, "motivo_codigo"),
        "motivo_grupo": obrigatorio(d, "motivo_grupo"),
        "resultado": obrigatorio(d, "resultado"),
        "atendente": d.get("atendente_nome") or obrigatorio(d, "atendente_id"),
        "condominio_codigo": d.get("condominio_codigo"),
        "referencia_externa": d.get("referencia_externa"),
        "iniciado_em": iniciado,
        "duracao_seg": int(duracao),
    }


def aplicar(cur, ev: Evento) -> None:
    cur.execute(INSERT, linha(ev))
