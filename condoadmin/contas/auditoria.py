"""Gravação na tabela `auditoria` (LGPD: quem viu/alterou o quê)."""

import json
import logging

from django.db import connection

from condoadmin.logs import log_acao

logger = logging.getLogger("condoadmin.auditoria")


def ip_do_request(request):
    if request is None:
        return None
    # Atrás do Caddy: o IP real vem no X-Forwarded-For (primeiro da lista).
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR")
    return ip or None


def auditar(request, acao, entidade=None, entidade_id=None, detalhes=None, usuario_id=None):
    if usuario_id is None and request is not None and getattr(request, "usuario", None):
        usuario_id = request.usuario.id
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO auditoria (usuario_id, acao, entidade, entidade_id, detalhes, ip) "
            "VALUES (%s, %s, %s, %s, %s::jsonb, %s::inet)",
            [usuario_id, acao, entidade, entidade_id,
             json.dumps(detalhes, default=str) if detalhes is not None else None,
             ip_do_request(request)],
        )
    log_acao(logger, acao, f"auditoria {acao}", entidade=entidade, entidade_id=entidade_id,
             usuario_id=usuario_id)
