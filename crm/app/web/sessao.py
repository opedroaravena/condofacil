"""Login de atendentes e sessões web (cookie opaco, hash em sessoes_web, CSRF por sessão)."""

from __future__ import annotations

import hmac
import ipaddress
import logging
from dataclasses import dataclass
from uuid import UUID

import psycopg
from fastapi import Request

from .. import db
from ..seguranca import (gerar_csrf, gerar_token_sessao, hash_senha, precisa_rehash, sha256_hex,
                         verificar_senha)

log = logging.getLogger(__name__)


class RedirecionarLogin(Exception):
    """Sem sessão válida: a UI manda para /login (HX-Redirect para requisições HTMX)."""


class CsrfInvalido(Exception):
    pass


class SemPermissao(Exception):
    pass


@dataclass(frozen=True)
class Sessao:
    token_hash: str
    csrf: str
    atendente_id: UUID
    nome: str
    login: str
    papel: str

    @property
    def supervisor(self) -> bool:
        return self.papel == "supervisor"


@dataclass(frozen=True)
class ResultadoLogin:
    ok: bool
    mensagem: str | None = None
    token: str | None = None


def _ip(request: Request) -> str | None:
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


def autenticar(request: Request, login: str, senha: str, cfg) -> ResultadoLogin:
    generico = "Login ou senha inválidos."
    login = (login or "").strip().lower()
    if not login or not senha or len(senha) > 256:
        verificar_senha(None, senha or "x")  # mesmo custo de tempo
        return ResultadoLogin(False, generico)

    with db.transacao() as conn:
        a = conn.execute(
            """SELECT id, senha_hash, ativo, tentativas_falhas, bloqueado_ate,
                      (bloqueado_ate IS NOT NULL AND bloqueado_ate > now()) AS bloqueado,
                      to_char(bloqueado_ate, 'HH24:MI') AS bloqueado_ate_txt
                 FROM atendentes WHERE login = %s FOR UPDATE""",
            (login,),
        ).fetchone()
        if a is None:
            verificar_senha(None, senha)
            log.info("login falhou: usuário inexistente")
            return ResultadoLogin(False, generico)
        if a["bloqueado"]:
            log.warning("login bloqueado atendente=%s", a["id"])
            return ResultadoLogin(False, f"Conta bloqueada por excesso de tentativas. Tente novamente após {a['bloqueado_ate_txt']}.")

        if not verificar_senha(a["senha_hash"], senha) or not a["ativo"]:
            falhas = a["tentativas_falhas"] + 1
            if falhas >= cfg.max_falhas_login:
                conn.execute(
                    """UPDATE atendentes SET tentativas_falhas = 0,
                              bloqueado_ate = now() + make_interval(mins => %s) WHERE id = %s""",
                    (cfg.bloqueio_minutos, a["id"]),
                )
                log.warning("atendente bloqueado após %s falhas atendente=%s", falhas, a["id"])
                return ResultadoLogin(False, f"Conta bloqueada por {cfg.bloqueio_minutos} minutos após "
                                             f"{cfg.max_falhas_login} tentativas inválidas.")
            conn.execute("UPDATE atendentes SET tentativas_falhas = %s WHERE id = %s", (falhas, a["id"]))
            return ResultadoLogin(False, generico)

        atualizacao = "tentativas_falhas = 0, bloqueado_ate = NULL"
        params: list = []
        if precisa_rehash(a["senha_hash"]):
            atualizacao += ", senha_hash = %s"
            params.append(hash_senha(senha))
        conn.execute(f"UPDATE atendentes SET {atualizacao} WHERE id = %s", (*params, a["id"]))

        token, token_hash = gerar_token_sessao()
        ua = (request.headers.get("user-agent") or "")[:200]
        conn.execute(
            """INSERT INTO sessoes_web (token_hash, atendente_id, csrf_token, ip, user_agent, expira_em)
               VALUES (%s, %s, %s, %s, %s, now() + make_interval(hours => %s))""",
            (token_hash, a["id"], gerar_csrf(), _ip(request), ua, cfg.sessao_horas),
        )
    log.info("login ok atendente=%s", a["id"])
    return ResultadoLogin(True, token=token)


def sessao_atual(request: Request) -> Sessao | None:
    cfg = request.app.state.cfg
    token = request.cookies.get(cfg.cookie_nome)
    if not token or len(token) > 100:
        return None
    th = sha256_hex(token)
    with db.transacao() as conn:
        r = conn.execute(
            """SELECT s.token_hash, s.csrf_token, a.id, a.nome, a.login::text AS login, a.papel
                 FROM sessoes_web s JOIN atendentes a ON a.id = s.atendente_id
                WHERE s.token_hash = %s AND s.revogada_em IS NULL AND s.expira_em > now() AND a.ativo""",
            (th,),
        ).fetchone()
    if r is None:
        return None
    return Sessao(token_hash=r["token_hash"], csrf=r["csrf_token"], atendente_id=r["id"], nome=r["nome"],
                  login=r["login"], papel=r["papel"])


def exigir_sessao(request: Request) -> Sessao:
    s = sessao_atual(request)
    if s is None:
        raise RedirecionarLogin()
    request.state.sessao = s
    return s


def exigir_supervisor(request: Request) -> Sessao:
    s = exigir_sessao(request)
    if not s.supervisor:
        raise SemPermissao()
    return s


def validar_csrf(sessao: Sessao, enviado: str | None) -> None:
    if not enviado or not hmac.compare_digest(enviado.encode(), sessao.csrf.encode()):
        raise CsrfInvalido()


def encerrar(conn: psycopg.Connection, sessao: Sessao) -> None:
    conn.execute("UPDATE sessoes_web SET revogada_em = now() WHERE token_hash = %s", (sessao.token_hash,))
