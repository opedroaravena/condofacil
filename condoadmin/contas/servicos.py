"""Regras de login: bloqueio após falhas, etapa de TOTP do gestor, auditoria."""

import logging
import random

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from condoadmin.logs import log_acao
from contas import senhas
from contas.auditoria import auditar
from contas.models import Usuario

logger = logging.getLogger("condoadmin.contas")


def esta_bloqueado(usuario) -> bool:
    return bool(usuario.bloqueado_ate and usuario.bloqueado_ate > timezone.now())


def registrar_falha(request, usuario, login_digitado, motivo):
    """Conta a falha; na 5ª bloqueia por 15 min. Sempre audita."""
    bloqueou = False
    if usuario is not None:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "UPDATE usuarios SET tentativas_falhas = tentativas_falhas + 1 "
                "WHERE id = %s RETURNING tentativas_falhas", [usuario.id])
            (tentativas,) = cur.fetchone()
            if tentativas >= settings.LOGIN_TENTATIVAS_MAX:
                cur.execute(
                    "UPDATE usuarios SET bloqueado_ate = now() + make_interval(mins => %s), "
                    "tentativas_falhas = 0 WHERE id = %s",
                    [settings.LOGIN_BLOQUEIO_MINUTOS, usuario.id])
                bloqueou = True
    auditar(request, "login_falha", "usuario", usuario.id if usuario else None,
            {"login": login_digitado[:60], "motivo": motivo},
            usuario_id=usuario.id if usuario else None)
    if bloqueou:
        auditar(request, "login_bloqueado", "usuario", usuario.id,
                {"minutos": settings.LOGIN_BLOQUEIO_MINUTOS}, usuario_id=usuario.id)
    return bloqueou


def autenticar_senha(request, login, senha):
    """Retorna o usuário se a senha confere e ele não está bloqueado; senão None."""
    login = (login or "").strip()
    usuario = Usuario.objects.filter(login=login).first() if login else None
    if usuario is not None and esta_bloqueado(usuario):
        auditar(request, "login_falha", "usuario", usuario.id,
                {"login": login[:60], "motivo": "bloqueado"}, usuario_id=usuario.id)
        return None
    valido = usuario is not None and usuario.ativo
    ok = senhas.verificar(senha or "", usuario.senha_hash if valido else None,
                          ao_atualizar=(lambda novo: _rehash(request, usuario, novo)) if valido else None)
    if not ok:
        motivo = "senha" if valido else ("inativo" if usuario else "login_inexistente")
        registrar_falha(request, usuario, login, motivo)
        return None
    return usuario


def _rehash(request, usuario, novo_hash):
    """Hash com parâmetros antigos do argon2: regrava com os do contrato."""
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET senha_hash = %s WHERE id = %s", [novo_hash, usuario.id])
    usuario.senha_hash = novo_hash
    auditar(request, "senha_rehash", "usuario", usuario.id, {"motivo": "parametros_argon2"},
            usuario_id=usuario.id)


def concluir_login(request, usuario, metodo="senha"):
    request.session.cycle_key()  # evita fixação de sessão
    for chave in ("pre_uid", "pre_em", "totp_pendente"):
        request.session.pop(chave, None)
    request.session["uid"] = usuario.id
    request.session["ultimo_acesso"] = int(timezone.now().timestamp())
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET tentativas_falhas = 0, bloqueado_ate = NULL, "
                    "ultimo_login = now() WHERE id = %s", [usuario.id])
    auditar(request, "login_ok", "usuario", usuario.id, {"metodo": metodo}, usuario_id=usuario.id)
    log_acao(logger, "login_ok", "login concluído", usuario=usuario.login, perfil=usuario.perfil)
    # Limpeza preguiçosa das sessões expiradas (não há cron para clearsessions).
    if random.random() < 0.05:
        with connection.cursor() as cur:
            cur.execute("DELETE FROM django_session WHERE expire_date < now()")


def usuario_pre_autenticado(request):
    """Usuário que passou na senha e está na etapa do TOTP (validade de 5 min)."""
    uid = request.session.get("pre_uid")
    em = request.session.get("pre_em", 0)
    if not uid or timezone.now().timestamp() - em > 300:
        return None
    usuario = Usuario.objects.filter(id=uid, ativo=True).first()
    if usuario is None or esta_bloqueado(usuario):
        return None
    return usuario


def ativar_totp(request, usuario, segredo_cifrado):
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET totp_secret = %s, totp_ativo = true "
                    "WHERE id = %s AND NOT totp_ativo", [segredo_cifrado, usuario.id])
        ok = cur.rowcount == 1
    if ok:
        auditar(request, "totp_ativado", "usuario", usuario.id, usuario_id=usuario.id)
    return ok


def logout(request):
    if request.usuario:
        auditar(request, "logout", "usuario", request.usuario.id)
    request.session.flush()


