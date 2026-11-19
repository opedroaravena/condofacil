"""Permissões por perfil.

- atendente: todos os condomínios.
- gestor: só os condomínios da sua carteira (usuario_condominios).
- prestador: nenhum cadastro; só chamados com o seu prestador_id.
"""

from functools import wraps

from django.db import connection
from django.http import Http404
from django.shortcuts import render

TODOS = None  # sentinela: sem restrição de condomínio


def condominios_permitidos(usuario):
    """None = todos; set() = nenhum; set de ids = carteira."""
    if usuario.perfil == "atendente":
        return TODOS
    if usuario.perfil == "gestor":
        cache = getattr(usuario, "_carteira", None)
        if cache is None:
            with connection.cursor() as cur:
                cur.execute("SELECT condominio_id FROM usuario_condominios WHERE usuario_id = %s",
                            [usuario.id])
                cache = {r[0] for r in cur.fetchall()}
            usuario._carteira = cache
        return cache
    return set()


def pode_condominio(usuario, condominio_id) -> bool:
    permitidos = condominios_permitidos(usuario)
    return permitidos is TODOS or condominio_id in permitidos


def exigir_condominio(usuario, condominio_id):
    """404 (e não 403) para não revelar a existência de registros fora da carteira."""
    if not pode_condominio(usuario, condominio_id):
        raise Http404("fora da carteira")


def filtrar_condominios(qs, usuario, campo="condominio_id"):
    permitidos = condominios_permitidos(usuario)
    if permitidos is TODOS:
        return qs
    return qs.filter(**{f"{campo}__in": permitidos})


def perfil_requerido(*perfis):
    def decorador(view):
        @wraps(view)
        def envolvida(request, *args, **kwargs):
            if request.usuario.perfil not in perfis:
                return render(request, "erro.html", {
                    "titulo": "Acesso negado",
                    "mensagem": "Seu perfil não tem acesso a esta tela.",
                }, status=403)
            return view(request, *args, **kwargs)
        return envolvida
    return decorador
