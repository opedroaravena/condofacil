from __future__ import annotations

from typing import Any

from ..envelope import Evento

UPSERT_DIM_CONDOMINIO = """
INSERT INTO dim_condominio AS d (condominio_id, codigo, nome, atualizado_em)
VALUES (%(condominio_id)s, %(codigo)s, %(nome)s, %(atualizado_em)s)
ON CONFLICT (condominio_id) DO UPDATE
   SET codigo = EXCLUDED.codigo, nome = EXCLUDED.nome, atualizado_em = EXCLUDED.atualizado_em
 WHERE (d.codigo, d.nome) IS DISTINCT FROM (EXCLUDED.codigo, EXCLUDED.nome)
   AND d.atualizado_em <= EXCLUDED.atualizado_em
"""


class PayloadInvalido(ValueError):
    pass


def obrigatorio(data: dict[str, Any], campo: str) -> Any:
    valor = data.get(campo)
    if valor is None or valor == "":
        raise PayloadInvalido(f"payload sem '{campo}'")
    return valor


def linha_dim_condominio(ev: Evento) -> dict[str, Any] | None:
    d = ev.data
    if d.get("condominio_id") is None or not d.get("condominio_codigo") or not d.get("condominio_nome"):
        return None
    return {"condominio_id": int(d["condominio_id"]), "codigo": d["condominio_codigo"],
            "nome": d["condominio_nome"], "atualizado_em": ev.time}


def upsert_dim_condominio(cur, ev: Evento) -> None:
    linha = linha_dim_condominio(ev)
    if linha is not None:
        cur.execute(UPSERT_DIM_CONDOMINIO, linha)
