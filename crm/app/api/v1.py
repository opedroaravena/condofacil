"""API REST v1."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from .. import db, repositorio, telefone
from ..problemas import MIDIA, ErroProblema, Problema
from ..schemas import Interacao, ListaMoradores, ListaMotivos, NovaInteracao, PaginaInteracoes
from .deps import TokenAutenticado, exigir

log = logging.getLogger(__name__)

_CHAVE_IDEMP = re.compile(r"^[A-Za-z0-9._:\-]{8,80}$")


def _erros(*codigos: int) -> dict:
    desc = {
        401: "Token ausente, inválido, revogado ou expirado",
        403: "Token sem o escopo necessário",
        404: "Recurso não encontrado",
        422: "Dados inválidos",
        429: "Limite de 60 requisições/minuto por token excedido (veja Retry-After)",
    }
    return {c: {"model": Problema, "description": desc[c], "content": {MIDIA: {}}} for c in codigos}


router = APIRouter(prefix="/api/v1", tags=["v1"])


@router.get(
    "/moradores",
    response_model=ListaMoradores,
    summary="Busca moradores por telefone",
    description="Escopo: `moradores:ler`. O telefone aceita qualquer formato brasileiro "
                "(`+55 (11) 98765-4321`, `011987654321`, `11 8765-4321`...) e é normalizado para E.164 sem '+'. "
                "Pode devolver mais de um morador (telefone compartilhado) ou nenhum (número não identificado).",
    responses=_erros(401, 403, 422, 429),
)
def buscar_moradores(
    telefone_q: str = Query(alias="telefone", min_length=8, max_length=30, examples=["5511987654321"]),
    _t: TokenAutenticado = Depends(exigir("moradores:ler")),
):
    norm = telefone.normalizar(telefone_q)
    if norm is None:
        raise ErroProblema(422, "telefone-invalido", "telefone não é um número brasileiro válido",
                           erros=[{"campo": "query.telefone", "mensagem": "formato inválido"}])
    with db.transacao() as conn:
        itens = repositorio.moradores_por_telefone(conn, norm)
    return {"telefone": norm, "itens": itens}


@router.get(
    "/moradores/{morador_id}/interacoes",
    response_model=PaginaInteracoes,
    summary="Linha do tempo de interações do morador",
    description="Escopo: `interacoes:ler`. Mais recentes primeiro, paginado.",
    responses=_erros(401, 403, 404, 422, 429),
)
def listar_interacoes(
    morador_id: UUID = Path(description="id do morador no CRM"),
    pagina: int = Query(1, ge=1, le=10_000),
    por_pagina: int = Query(20, ge=1, le=100),
    _t: TokenAutenticado = Depends(exigir("interacoes:ler")),
):
    with db.transacao() as conn:
        if not repositorio.morador_existe(conn, morador_id):
            raise ErroProblema(404, "nao-encontrado", "morador não encontrado")
        return repositorio.interacoes_do_morador(conn, morador_id, pagina, por_pagina)


@router.get(
    "/motivos",
    response_model=ListaMotivos,
    summary="Motivos de contato ativos",
    description="Escopo: `motivos:ler`.",
    responses=_erros(401, 403, 429),
)
def listar_motivos(_t: TokenAutenticado = Depends(exigir("motivos:ler"))):
    with db.transacao() as conn:
        return {"itens": repositorio.motivos(conn)}


@router.get(
    "/interacoes/{interacao_id}",
    response_model=Interacao,
    summary="Consulta uma interação",
    description="Escopo: `interacoes:ler`. É o recurso apontado pelo header `Location` do POST.",
    responses=_erros(401, 403, 404, 422, 429),
)
def obter_interacao(interacao_id: UUID, _t: TokenAutenticado = Depends(exigir("interacoes:ler"))):
    with db.transacao() as conn:
        i = repositorio.interacao(conn, interacao_id)
    if i is None:
        raise ErroProblema(404, "nao-encontrado", "interação não encontrada")
    return i


def _hash_corpo(dados: NovaInteracao) -> str:
    canon = json.dumps(jsonable_encoder(dados.model_dump()), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


@router.post(
    "/interacoes",
    status_code=201,
    response_model=Interacao,
    summary="Registra uma interação",
    description=(
        "Escopo: `interacoes:escrever`. A interação é assinada pelo atendente vinculado ao token e recebe um "
        "protocolo `AT-AAAA-NNNNNNN`. O evento `interacao.registrada` é gravado na outbox na mesma transação.\n\n"
        "**Idempotência:** envie `Idempotency-Key` (8 a 80 caracteres `[A-Za-z0-9._:-]`). Repetir a chave com o "
        "mesmo corpo devolve a resposta original (header `Idempotent-Replayed: true`); com outro corpo, 422."
    ),
    responses={**_erros(401, 403, 422, 429), 201: {"description": "Interação registrada",
                                                    "headers": {"Location": {"schema": {"type": "string"}}}}},
)
def criar_interacao(
    request: Request,
    dados: NovaInteracao,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key",
                                         examples=["ura-20261119-8f3a2c"]),
    token: TokenAutenticado = Depends(exigir("interacoes:escrever")),
):
    if token.atendente_id is None:
        raise ErroProblema(403, "token-sem-atendente",
                           "este token não tem atendente responsável e não pode registrar interações")
    if idempotency_key is not None and not _CHAVE_IDEMP.match(idempotency_key):
        raise ErroProblema(422, "idempotency-key-invalida",
                           "Idempotency-Key deve ter 8 a 80 caracteres [A-Za-z0-9._:-]")

    corpo_hash = _hash_corpo(dados)
    with db.transacao() as conn:
        if idempotency_key is not None:
            # Serializa requisições concorrentes com a mesma chave (lock até o fim da transação)
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                         (f"{token.id}:{idempotency_key}",))
            anterior = conn.execute(
                "SELECT resposta, status_http, corpo_hash FROM idempotencia WHERE token_id = %s AND chave = %s",
                (token.id, idempotency_key),
            ).fetchone()
            if anterior is not None:
                if anterior["corpo_hash"] != corpo_hash:
                    raise ErroProblema(422, "idempotency-key-reutilizada",
                                       "esta Idempotency-Key já foi usada com um corpo diferente")
                log.info("replay idempotente chave=%s token=%s", idempotency_key, token.prefixo)
                return JSONResponse(anterior["resposta"], status_code=anterior["status_http"],
                                    headers={"Idempotent-Replayed": "true",
                                             "Location": f"/api/v1/interacoes/{anterior['resposta']['id']}"})

        criada = repositorio.registrar_interacao(conn, dados, token.atendente_id, origem="api")
        corpo = jsonable_encoder(Interacao.model_validate(criada))
        if idempotency_key is not None:
            # Devolve o que ficou gravado (jsonb): a 1ª resposta e os replays saem byte a byte iguais
            corpo = conn.execute(
                """INSERT INTO idempotencia (chave, token_id, resposta, status_http, corpo_hash)
                   VALUES (%s, %s, %s, 201, %s) RETURNING resposta""",
                (idempotency_key, token.id, Jsonb(corpo), corpo_hash),
            ).fetchone()["resposta"]
    return JSONResponse(corpo, status_code=201, headers={"Location": f"/api/v1/interacoes/{corpo['id']}"})
