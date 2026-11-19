"""Consultas e comandos do domínio (SQL explícito sobre psycopg 3)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

import psycopg
from psycopg import errors as pgerr
from psycopg.types.json import Jsonb

from .otel import tracer
from .problemas import ErroProblema
from .schemas import NovaInteracao

log = logging.getLogger(__name__)

TOPICO_INTERACOES = "crm.interacoes"


def mascarar_cpf(cpf: str | None) -> str | None:
    if not cpf or len(cpf) != 11:
        return None
    return f"***.{cpf[3:6]}.{cpf[6:9]}-**"


# --------------------------------------------------------------------------- moradores
_SQL_MORADOR = """
    SELECT m.id, m.ref_condoadmin, m.nome, m.cpf, m.email::text AS email, m.unidades_resumo,
           m.sincronizado_em,
           coalesce((SELECT jsonb_agg(jsonb_build_object(
                        'tipo', c.tipo, 'valor', c.valor, 'principal', c.principal,
                        'verificado', c.verificado, 'origem', c.origem)
                        ORDER BY c.principal DESC, c.tipo, c.valor)
                     FROM canais_contato c WHERE c.morador_id = m.id), '[]'::jsonb) AS canais
      FROM moradores m
"""


def _morador_dict(r: dict) -> dict:
    return {
        "id": r["id"],
        "ref_condoadmin": r["ref_condoadmin"],
        "nome": r["nome"],
        "cpf_mascarado": mascarar_cpf(r["cpf"]),
        "email": r["email"],
        "unidades": r["unidades_resumo"] or [],
        "canais": r["canais"] or [],
        "sincronizado_em": r["sincronizado_em"],
    }


def moradores_por_telefone(conn: psycopg.Connection, tel: str) -> list[dict]:
    rows = conn.execute(
        _SQL_MORADOR
        + """ WHERE m.id IN (SELECT morador_id FROM canais_contato
                             WHERE valor = %s AND tipo IN ('telefone','whatsapp'))
              ORDER BY m.nome""",
        (tel,),
    ).fetchall()
    return [_morador_dict(r) for r in rows]


def morador(conn: psycopg.Connection, morador_id: UUID) -> dict | None:
    r = conn.execute(_SQL_MORADOR + " WHERE m.id = %s", (morador_id,)).fetchone()
    return _morador_dict(r) if r else None


def morador_existe(conn: psycopg.Connection, morador_id: UUID) -> bool:
    return conn.execute("SELECT 1 FROM moradores WHERE id = %s", (morador_id,)).fetchone() is not None


def adicionar_canal_atendimento(conn: psycopg.Connection, morador_id: UUID, tipo: str, valor: str) -> None:
    """Canal informado pelo atendente (origem='atendimento'): o sync nunca o apaga."""
    conn.execute(
        """INSERT INTO canais_contato (morador_id, tipo, valor, origem)
           VALUES (%s, %s, %s, 'atendimento') ON CONFLICT (tipo, valor, morador_id) DO NOTHING""",
        (morador_id, tipo, valor),
    )


# --------------------------------------------------------------------------- motivos
def motivos(conn: psycopg.Connection, apenas_ativos: bool = True) -> list[dict]:
    sql = "SELECT id, codigo, descricao, grupo, ordem, ativo FROM motivos_contato"
    if apenas_ativos:
        sql += " WHERE ativo"
    return conn.execute(sql + " ORDER BY ordem, codigo").fetchall()


# --------------------------------------------------------------------------- interações
_SQL_INTERACAO = """
    SELECT i.id, i.protocolo, i.morador_id, i.canal, i.contato_valor, i.direcao, i.resultado,
           i.resumo, i.referencia_externa, i.iniciado_em, i.finalizado_em, i.duracao_seg,
           i.origem, i.criado_em,
           mc.codigo AS motivo_codigo, mc.descricao AS motivo_descricao, mc.grupo AS motivo_grupo,
           a.id AS atendente_id, a.nome AS atendente_nome
      FROM interacoes i
      JOIN motivos_contato mc ON mc.id = i.motivo_id
      JOIN atendentes a ON a.id = i.atendente_id
"""


def _interacao_dict(r: dict) -> dict:
    return {
        "id": r["id"],
        "protocolo": r["protocolo"],
        "morador_id": r["morador_id"],
        "canal": r["canal"],
        "contato_valor": r["contato_valor"],
        "direcao": r["direcao"],
        "motivo": {"codigo": r["motivo_codigo"], "descricao": r["motivo_descricao"], "grupo": r["motivo_grupo"]},
        "resultado": r["resultado"],
        "resumo": r["resumo"],
        "referencia_externa": r["referencia_externa"],
        "atendente": {"id": r["atendente_id"], "nome": r["atendente_nome"]},
        "iniciado_em": r["iniciado_em"],
        "finalizado_em": r["finalizado_em"],
        "duracao_seg": r["duracao_seg"],
        "origem": r["origem"],
        "criado_em": r["criado_em"],
    }


def interacoes_do_morador(conn: psycopg.Connection, morador_id: UUID, pagina: int, por_pagina: int) -> dict:
    total = conn.execute("SELECT count(*) AS n FROM interacoes WHERE morador_id = %s", (morador_id,)).fetchone()["n"]
    rows = conn.execute(
        _SQL_INTERACAO + " WHERE i.morador_id = %s ORDER BY i.iniciado_em DESC, i.id LIMIT %s OFFSET %s",
        (morador_id, por_pagina, (pagina - 1) * por_pagina),
    ).fetchall()
    return {
        "itens": [_interacao_dict(r) for r in rows],
        "pagina": pagina,
        "por_pagina": por_pagina,
        "total": total,
        "proxima_pagina": pagina + 1 if pagina * por_pagina < total else None,
    }


def interacao(conn: psycopg.Connection, interacao_id: UUID) -> dict | None:
    r = conn.execute(_SQL_INTERACAO + " WHERE i.id = %s", (interacao_id,)).fetchone()
    return _interacao_dict(r) if r else None


def interacoes_do_contato(conn: psycopg.Connection, contato: str, limite: int = 20) -> list[dict]:
    """Histórico de um número não identificado (morador_id NULL)."""
    rows = conn.execute(
        _SQL_INTERACAO + " WHERE i.morador_id IS NULL AND i.contato_valor = %s ORDER BY i.iniciado_em DESC LIMIT %s",
        (contato, limite),
    ).fetchall()
    return [_interacao_dict(r) for r in rows]


def _iso(dt) -> str:
    return dt.isoformat()


def payload_evento(interacao: dict, morador_row: dict | None, atendente_nome: str) -> dict[str, Any]:
    """Payload exato de `interacao.registrada` (docs/contratos.md). Sem contato_valor (LGPD)."""
    condominio = None
    if morador_row:
        for u in morador_row.get("unidades_resumo") or []:
            if isinstance(u, dict) and u.get("condominio_codigo"):
                condominio = u["condominio_codigo"]
                break
    return {
        "interacao_id": str(interacao["id"]),
        "protocolo": interacao["protocolo"],
        "morador_id": str(interacao["morador_id"]) if interacao["morador_id"] else None,
        "morador_ref_condoadmin": morador_row["ref_condoadmin"] if morador_row else None,
        "condominio_codigo": condominio,
        "canal": interacao["canal"],
        "direcao": interacao["direcao"],
        "motivo_codigo": interacao["motivo_codigo"],
        "motivo_grupo": interacao["motivo_grupo"],
        "resultado": interacao["resultado"],
        "atendente_id": str(interacao["atendente_id"]),
        "atendente_nome": atendente_nome,
        "referencia_externa": interacao["referencia_externa"],
        "iniciado_em": _iso(interacao["iniciado_em"]),
        "finalizado_em": _iso(interacao["finalizado_em"]),
        "duracao_seg": interacao["duracao_seg"],
        "origem": interacao["origem"],
    }


def registrar_interacao(conn: psycopg.Connection, dados: NovaInteracao, atendente_id: UUID, origem: str) -> dict:
    """Insere a interação e o evento na outbox. Deve rodar DENTRO da transação do chamador:
    se qualquer passo falhar, nada (nem interação, nem evento, nem protocolo) é gravado."""
    with tracer.start_as_current_span("registrar_interacao") as span:
        span.set_attribute("crm.origem", origem)
        motivo = conn.execute(
            "SELECT id, codigo, grupo, descricao FROM motivos_contato WHERE codigo = %s AND ativo",
            (dados.motivo_codigo,),
        ).fetchone()
        if motivo is None:
            raise ErroProblema(422, "motivo-invalido", f"motivo '{dados.motivo_codigo}' não existe ou está inativo",
                               erros=[{"campo": "body.motivo_codigo", "mensagem": "motivo desconhecido ou inativo"}])

        morador_row = None
        if dados.morador_id is not None:
            morador_row = conn.execute(
                "SELECT id, ref_condoadmin, unidades_resumo FROM moradores WHERE id = %s", (dados.morador_id,)
            ).fetchone()
            if morador_row is None:
                raise ErroProblema(422, "morador-inexistente", "morador_id não corresponde a um morador do CRM",
                                   erros=[{"campo": "body.morador_id", "mensagem": "morador não encontrado"}])

        atendente = conn.execute("SELECT id, nome, ativo FROM atendentes WHERE id = %s", (atendente_id,)).fetchone()
        if atendente is None or not atendente["ativo"]:
            raise ErroProblema(403, "atendente-inativo", "o atendente responsável está inativo ou não existe")

        try:
            with conn.transaction():  # savepoint: CHECK violado vira 422 sem abortar a transação externa
                protocolo = conn.execute("SELECT gerar_protocolo('AT') AS p").fetchone()["p"]
                row = conn.execute(
                    """INSERT INTO interacoes (protocolo, morador_id, canal, contato_valor, direcao, motivo_id,
                                               resumo, atendente_id, resultado, referencia_externa,
                                               iniciado_em, finalizado_em, origem)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING id, protocolo, morador_id, canal, contato_valor, direcao, resultado, resumo,
                                 referencia_externa, iniciado_em, finalizado_em, duracao_seg, origem, criado_em,
                                 atendente_id""",
                    (protocolo, dados.morador_id, dados.canal, dados.contato_valor, dados.direcao, motivo["id"],
                     dados.resumo, atendente_id, dados.resultado, dados.referencia_externa,
                     dados.iniciado_em, dados.finalizado_em, origem),
                ).fetchone()
        except pgerr.CheckViolation as e:
            raise ErroProblema(422, "regra-violada", f"a interação viola uma regra do cadastro ({e.diag.constraint_name})")

        row = dict(row)
        row.update(motivo_codigo=motivo["codigo"], motivo_descricao=motivo["descricao"],
                   motivo_grupo=motivo["grupo"], atendente_nome=atendente["nome"])

        payload = payload_evento(row, morador_row, atendente["nome"])
        conn.execute(
            """INSERT INTO outbox (topic, aggregate_type, aggregate_id, event_type, payload)
               VALUES (%s, 'interacao', %s, 'interacao.registrada', %s)""",
            (TOPICO_INTERACOES, str(row["id"]), Jsonb(payload)),
        )
        span.set_attribute("crm.protocolo", row["protocolo"])
        log.info("interação registrada protocolo=%s origem=%s motivo=%s", row["protocolo"], origem, motivo["codigo"])
        return _interacao_dict(row)
