"""Autenticação da API por Bearer token (cfk_<prefixo8>_<segredo32>), escopos e rate limit."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from opentelemetry import trace

from .. import db
from ..problemas import ErroProblema
from ..seguranca import comparar_hash, separar_token_api

log = logging.getLogger(__name__)

bearer = HTTPBearer(
    auto_error=False,
    scheme_name="TokenCRM",
    bearerFormat="cfk_<prefixo8>_<segredo32>",
    description="Token criado por um supervisor em /supervisor/tokens. Exibido uma única vez.",
)


@dataclass(frozen=True)
class TokenAutenticado:
    id: UUID
    prefixo: str
    nome: str
    escopos: tuple[str, ...]
    atendente_id: UUID | None


def _nao_autenticado(detalhe: str) -> ErroProblema:
    return ErroProblema(401, "nao-autenticado", detalhe,
                        headers={"WWW-Authenticate": 'Bearer realm="crm", error="invalid_token"'})


def autenticar(request: Request, response: Response,
               cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> TokenAutenticado:
    if cred is None or cred.scheme.lower() != "bearer":
        raise ErroProblema(401, "nao-autenticado", "envie o header Authorization: Bearer <token>",
                           headers={"WWW-Authenticate": 'Bearer realm="crm"'})
    token = cred.credentials.strip()
    prefixo = separar_token_api(token)
    if prefixo is None:
        raise _nao_autenticado("token com formato inválido")

    with db.transacao() as conn:
        row = conn.execute(
            """SELECT id, nome, prefixo, token_hash, escopos, atendente_id, revogado_em,
                      expira_em, (expira_em IS NOT NULL AND expira_em <= now()) AS expirado
                 FROM api_tokens WHERE prefixo = %s""",
            (prefixo,),
        ).fetchone()
        # Sempre compara (com hash falso se não achou): o tempo não revela se o prefixo existe
        if not comparar_hash(row["token_hash"] if row else None, token):
            log.warning("token inválido prefixo=%s", prefixo)
            raise _nao_autenticado("token inválido")
        if row["revogado_em"] is not None:
            log.warning("token revogado usado prefixo=%s", prefixo)
            raise _nao_autenticado("token revogado")
        if row["expirado"]:
            raise _nao_autenticado("token expirado")

        permitido, restantes, espera = request.app.state.limitador.consumir(str(row["id"]))
        limite = int(request.app.state.limitador.capacidade)
        if not permitido:
            raise ErroProblema(429, "limite-de-taxa", f"limite de {limite} requisições por minuto excedido",
                               headers={"Retry-After": str(espera), "RateLimit-Limit": str(limite),
                                        "RateLimit-Remaining": "0"})
        response.headers["RateLimit-Limit"] = str(limite)
        response.headers["RateLimit-Remaining"] = str(restantes)

        # Grava o último uso no máximo uma vez por minuto (evita um UPDATE por requisição)
        conn.execute(
            """UPDATE api_tokens SET ultimo_uso_em = now()
                WHERE id = %s AND (ultimo_uso_em IS NULL OR ultimo_uso_em < now() - interval '1 minute')""",
            (row["id"],),
        )

    span = trace.get_current_span()
    span.set_attribute("crm.token_prefixo", prefixo)
    request.state.token_prefixo = prefixo
    return TokenAutenticado(id=row["id"], prefixo=prefixo, nome=row["nome"], escopos=tuple(row["escopos"]),
                            atendente_id=row["atendente_id"])


def exigir(escopo: str):
    """Dependência que exige um escopo específico do token."""

    def _dep(token: TokenAutenticado = Depends(autenticar)) -> TokenAutenticado:
        if escopo not in token.escopos:
            raise ErroProblema(
                403, "escopo-insuficiente", f"o token não tem o escopo '{escopo}'",
                headers={"WWW-Authenticate": f'Bearer realm="crm", error="insufficient_scope", scope="{escopo}"'},
            )
        return token

    _dep.__name__ = f"exigir_{escopo.replace(':', '_')}"
    return _dep
