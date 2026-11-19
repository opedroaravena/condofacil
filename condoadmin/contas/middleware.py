"""Autenticação própria sobre `usuarios` (sem django.contrib.auth).

A sessão guarda `uid` só depois do login completo (senha e, para gestor, TOTP).
A etapa intermediária usa `pre_uid`. Sessão expira com 30 min de inatividade
(SESSION_COOKIE_AGE + SESSION_SAVE_EVERY_REQUEST).
"""

import time

from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode

from condoadmin.logs import usuario_atual
from contas.models import Usuario

ROTAS_PUBLICAS = ("/login", "/healthz", "/boleto/", "/static/", "/favicon.ico")


class AutenticacaoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.usuario = None
        uid = request.session.get("uid")
        if uid:
            # Defesa extra além do cookie: inatividade medida no servidor.
            ultimo = request.session.get("ultimo_acesso", 0)
            if time.time() - ultimo > settings.SESSION_COOKIE_AGE:
                request.session.flush()
            else:
                usuario = Usuario.objects.filter(id=uid, ativo=True).first()
                if usuario is None:
                    request.session.flush()
                else:
                    request.usuario = usuario
                    request.session["ultimo_acesso"] = int(time.time())
        token = usuario_atual.set(request.usuario.login if request.usuario else "-")
        try:
            if request.usuario is None and not request.path.startswith(ROTAS_PUBLICAS):
                destino = reverse("contas:login")
                if request.method == "GET" and request.path != "/":
                    destino += "?" + urlencode({"next": request.get_full_path()})
                return redirect(destino)
            return self.get_response(request)
        finally:
            usuario_atual.reset(token)
