"""Helpers de banco: contexto de perfil para as triggers e tradução de erros."""

from django.db import connection

# SQLSTATEs que as triggers e constraints do schema usam
CHECK_VIOLATION = "23514"
EXCLUSION_VIOLATION = "23P01"
UNIQUE_VIOLATION = "23505"
INSUFFICIENT_PRIVILEGE = "42501"


def definir_contexto(usuario):
    """SET LOCAL condoadmin.perfil/usuario_id (vale só até o fim da transação).

    Tem de ser chamado DENTRO de transaction.atomic(). set_config(..., true) é o
    equivalente parametrizável de SET LOCAL.
    """
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('condoadmin.perfil', %s, true), "
                    "set_config('condoadmin.usuario_id', %s, true)",
                    [usuario.perfil, str(usuario.id)])


def sqlstate(exc):
    """SQLSTATE do erro do psycopg embrulhado pelo Django (ou None)."""
    causa = exc
    while causa is not None:
        estado = getattr(causa, "sqlstate", None)
        if estado:
            return estado
        causa = causa.__cause__
    return None


def diagnostico(exc):
    causa = exc
    while causa is not None:
        diag = getattr(causa, "diag", None)
        if diag is not None:
            return diag
        causa = causa.__cause__
    return None
