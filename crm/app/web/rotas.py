"""UI web do atendente (Jinja2 + HTMX)."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from .. import db, repositorio, telefone
from ..problemas import ErroProblema, traduzir_erro
from ..schemas import NovaInteracao
from ..seguranca import ESCOPOS, assinar, gerar_token_api, verificar_assinatura
from . import sessao as S

log = logging.getLogger(__name__)
TZ = ZoneInfo("America/Sao_Paulo")
router = APIRouter(include_in_schema=False)

RESULTADOS = [
    ("resolvido", "Resolvido"),
    ("encaminhado", "Encaminhado ao CondoAdmin"),
    ("pendente", "Pendente"),
    ("sem_retorno", "Sem retorno"),
    ("abandonado", "Abandonado"),
]
CANAIS = [("telefone", "Telefone"), ("whatsapp", "WhatsApp"), ("email", "E-mail")]
PROPOSITO_ABERTURA = "form-interacao"
VALIDADE_FORM = timedelta(hours=12)


def _tpl(request: Request, nome: str, ctx: dict | None = None, status: int = 200, headers=None) -> HTMLResponse:
    c = {"request": request, "sessao": getattr(request.state, "sessao", None)}
    c.update(ctx or {})
    return request.app.state.templates.TemplateResponse(request, nome, c, status_code=status, headers=headers)


def _htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


# --------------------------------------------------------------------------- login
def _csrf_login(request: Request) -> tuple[str, str]:
    """Double-submit assinado para o formulário de login (ainda não há sessão)."""
    nonce = secrets.token_urlsafe(16)
    return nonce, assinar(request.app.state.cfg.secret_key, "login", {"n": nonce})


def _render_login(request: Request, erro: str | None = None, login: str = "", status: int = 200):
    nonce, assinado = _csrf_login(request)
    resp = _tpl(request, "login.html", {"erro": erro, "login": login, "csrf_login": assinado}, status=status)
    cfg = request.app.state.cfg
    resp.set_cookie("crm_login_nonce", nonce, max_age=1800, httponly=True, secure=cfg.cookie_secure,
                    samesite="lax", path="/login")
    return resp


@router.get("/login")
def pagina_login(request: Request):
    if S.sessao_atual(request) is not None:
        return RedirectResponse("/", status_code=303)
    return _render_login(request)


@router.post("/login")
def fazer_login(request: Request, login: str = Form(""), senha: str = Form(""), csrf_login: str = Form("")):
    cfg = request.app.state.cfg
    dados = verificar_assinatura(cfg.secret_key, "login", csrf_login)
    nonce = request.cookies.get("crm_login_nonce")
    if not dados or not nonce or not secrets.compare_digest(dados.get("n", ""), nonce):
        return _render_login(request, "Formulário expirado. Tente novamente.", login, status=403)

    r = S.autenticar(request, login, senha, cfg)
    if not r.ok:
        return _render_login(request, r.mensagem, login, status=401)

    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(cfg.cookie_nome, r.token, max_age=cfg.sessao_horas * 3600, httponly=True,
                    secure=cfg.cookie_secure, samesite="lax", path="/")
    resp.delete_cookie("crm_login_nonce", path="/login")
    return resp


@router.post("/logout")
def sair(request: Request, csrf_token: str = Form(""), s: S.Sessao = Depends(S.exigir_sessao)):
    S.validar_csrf(s, csrf_token or request.headers.get("x-csrf-token"))
    with db.transacao() as conn:
        S.encerrar(conn, s)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(request.app.state.cfg.cookie_nome, path="/", secure=request.app.state.cfg.cookie_secure,
                       httponly=True, samesite="lax")
    return resp


# --------------------------------------------------------------------------- busca
@router.get("/")
def inicio(request: Request, telefone_q: str | None = Query(None, alias="telefone"),
           s: S.Sessao = Depends(S.exigir_sessao)):
    ctx = {"telefone": telefone_q or ""}
    if telefone_q:
        ctx.update(_contexto_busca(telefone_q))
    return _tpl(request, "busca.html", ctx)


def _contexto_busca(bruto: str) -> dict:
    norm = telefone.normalizar(bruto)
    if norm is None:
        return {"buscou": True, "erro_busca": "Telefone inválido. Use DDD + número, por exemplo (11) 98765-4321."}
    with db.transacao() as conn:
        moradores = repositorio.moradores_por_telefone(conn, norm)
        historico = [] if moradores else repositorio.interacoes_do_contato(conn, norm)
    return {"buscou": True, "normalizado": norm, "moradores": moradores, "historico_desconhecido": historico}


@router.get("/buscar")
def buscar(request: Request, telefone_q: str = Query("", alias="telefone"), s: S.Sessao = Depends(S.exigir_sessao)):
    if not _htmx(request):
        return RedirectResponse("/?" + urlencode({"telefone": telefone_q}), status_code=303)
    ctx = _contexto_busca(telefone_q)
    headers = {"HX-Push-Url": f"/?telefone={ctx['normalizado']}"} if ctx.get("normalizado") else None
    return _tpl(request, "parciais/resultado.html", ctx, headers=headers)


@router.get("/moradores/{morador_id}/linha-do-tempo")
def linha_do_tempo(request: Request, morador_id: UUID, pagina: int = Query(1, ge=1, le=10_000),
                   s: S.Sessao = Depends(S.exigir_sessao)):
    with db.transacao() as conn:
        pg = repositorio.interacoes_do_morador(conn, morador_id, pagina, 10)
    return _tpl(request, "parciais/linha_tempo.html", {"pg": pg, "morador_id": morador_id})


# --------------------------------------------------------------------------- registro de interação
def _ctx_form(request: Request, s: S.Sessao, morador_id: UUID | None, contato: str, canal: str,
              valores: dict | None = None, erros: list[str] | None = None, abertura: str | None = None) -> dict:
    cfg = request.app.state.cfg
    if abertura is None:
        abertura = assinar(cfg.secret_key, PROPOSITO_ABERTURA, {
            "iniciado_em": datetime.now(timezone.utc).isoformat(),
            "atendente_id": str(s.atendente_id),
            "morador_id": str(morador_id) if morador_id else None,
        })
    with db.transacao() as conn:
        motivos = repositorio.motivos(conn)
        mor = repositorio.morador(conn, morador_id) if morador_id else None
    canais_conhecidos = {c["valor"] for c in mor["canais"]} if mor else set()
    return {
        "morador": mor, "contato": contato, "canal": canal, "motivos": motivos, "resultados": RESULTADOS,
        "canais": CANAIS, "abertura": abertura, "valores": valores or {}, "erros": erros or [],
        "contato_novo": bool(mor and contato and contato not in canais_conhecidos),
    }


@router.get("/interacoes/nova")
def form_interacao(request: Request, morador_id: UUID | None = None, contato: str = "", canal: str = "telefone",
                   s: S.Sessao = Depends(S.exigir_sessao)):
    if canal not in dict(CANAIS):
        canal = "telefone"
    return _tpl(request, "parciais/form_interacao.html", _ctx_form(request, s, morador_id, contato, canal))


@router.post("/interacoes")
def registrar(
    request: Request,
    abertura: str = Form(""),
    csrf_token: str = Form(""),
    canal: str = Form(""),
    contato_valor: str = Form(""),
    direcao: str = Form("entrada"),
    motivo_codigo: str = Form(""),
    resultado: str = Form(""),
    resumo: str = Form(""),
    referencia_externa: str = Form(""),
    salvar_contato: str | None = Form(None),
    s: S.Sessao = Depends(S.exigir_sessao),
):
    S.validar_csrf(s, csrf_token or request.headers.get("x-csrf-token"))
    cfg = request.app.state.cfg
    ab = verificar_assinatura(cfg.secret_key, PROPOSITO_ABERTURA, abertura)
    valores = {"canal": canal, "contato_valor": contato_valor, "direcao": direcao, "motivo_codigo": motivo_codigo,
               "resultado": resultado, "resumo": resumo, "referencia_externa": referencia_externa,
               "salvar_contato": bool(salvar_contato)}
    if not ab or ab.get("atendente_id") != str(s.atendente_id):
        raise ErroProblema(400, "formulario-adulterado", "formulário inválido ou adulterado; abra-o novamente")
    iniciado = datetime.fromisoformat(ab["iniciado_em"])
    agora = datetime.now(timezone.utc)
    morador_id = UUID(ab["morador_id"]) if ab.get("morador_id") else None
    if agora - iniciado > VALIDADE_FORM:
        raise ErroProblema(400, "formulario-expirado", "formulário aberto há mais de 12 horas; abra-o novamente")

    def reexibir(erros: list[str]):
        ctx = _ctx_form(request, s, morador_id, contato_valor, canal or "telefone", valores, erros, abertura)
        return _tpl(request, "parciais/form_interacao.html", ctx)

    try:
        dados = NovaInteracao(
            morador_id=morador_id, canal=canal, contato_valor=contato_valor, direcao=direcao,
            motivo_codigo=motivo_codigo, resultado=resultado, resumo=resumo,
            referencia_externa=referencia_externa or None, iniciado_em=iniciado, finalizado_em=agora,
        )
    except ValidationError as e:
        return reexibir([_msg(err) for err in e.errors()])

    try:
        with db.transacao() as conn:
            criada = repositorio.registrar_interacao(conn, dados, s.atendente_id, origem="web")
            if salvar_contato and morador_id:
                tipo = "email" if dados.canal == "email" else dados.canal
                repositorio.adicionar_canal_atendimento(conn, morador_id, tipo, dados.contato_valor)
    except ErroProblema as e:
        if e.status == 422:
            return reexibir([e.detail or e.title])
        raise
    return _tpl(request, "parciais/interacao_ok.html", {"i": criada, "morador_id": morador_id},
                headers={"HX-Trigger": "interacao-registrada"})


_CAMPOS = {"canal": "Canal", "contato_valor": "Contato", "direcao": "Direção", "motivo_codigo": "Motivo",
           "resultado": "Resultado", "resumo": "Resumo", "referencia_externa": "Referência externa"}


def _msg(err: dict) -> str:
    loc = [p for p in err.get("loc", ()) if isinstance(p, str)]
    msg = "selecione uma opção válida" if err.get("type") == "literal_error" else traduzir_erro(err)
    return f"{_CAMPOS.get(loc[0], loc[0])}: {msg}" if loc else msg


@router.get("/parciais/vazio")
def vazio(s: S.Sessao = Depends(S.exigir_sessao)):
    return HTMLResponse("")


# --------------------------------------------------------------------------- supervisor: tokens
def _ctx_tokens(token_novo: str | None = None, erro: str | None = None) -> dict:
    with db.transacao() as conn:
        tokens = conn.execute(
            """SELECT t.id, t.nome, t.prefixo, t.escopos, t.criado_em, t.expira_em, t.revogado_em, t.ultimo_uso_em,
                      a.nome AS atendente_nome,
                      (t.expira_em IS NOT NULL AND t.expira_em <= now()) AS expirado
                 FROM api_tokens t LEFT JOIN atendentes a ON a.id = t.atendente_id
                ORDER BY t.revogado_em IS NOT NULL, t.criado_em DESC"""
        ).fetchall()
        atendentes = conn.execute("SELECT id, nome, papel FROM atendentes WHERE ativo ORDER BY nome").fetchall()
    return {"tokens": tokens, "atendentes": atendentes, "escopos": ESCOPOS, "token_novo": token_novo, "erro": erro}


@router.get("/supervisor/tokens")
def tokens(request: Request, s: S.Sessao = Depends(S.exigir_supervisor)):
    return _tpl(request, "supervisor_tokens.html", _ctx_tokens(), headers={"Cache-Control": "no-store"})


@router.post("/supervisor/tokens")
def criar_token(
    request: Request,
    csrf_token: str = Form(""),
    nome: str = Form(""),
    escopos: list[str] = Form(default=[]),
    atendente_id: str = Form(""),
    validade_dias: str = Form(""),
    s: S.Sessao = Depends(S.exigir_supervisor),
):
    S.validar_csrf(s, csrf_token)
    nome = nome.strip()
    erro = None
    escopos = sorted(set(escopos))
    if not (3 <= len(nome) <= 80):
        erro = "Informe um nome entre 3 e 80 caracteres."
    elif not escopos or any(e not in ESCOPOS for e in escopos):
        erro = "Selecione ao menos um escopo válido."
    dias = None
    if not erro and validade_dias.strip():
        try:
            dias = int(validade_dias)
            if not 1 <= dias <= 730:
                raise ValueError
        except ValueError:
            erro = "Validade deve ser de 1 a 730 dias (ou vazio para sem expiração)."
    try:
        aid = UUID(atendente_id) if atendente_id else None
    except ValueError:
        aid, erro = None, erro or "Atendente inválido."
    if not erro and "interacoes:escrever" in escopos and aid is None:
        erro = "Tokens com 'interacoes:escrever' precisam de um atendente responsável."
    if erro:
        return _tpl(request, "supervisor_tokens.html", _ctx_tokens(erro=erro), status=422)

    token, prefixo, th = gerar_token_api()
    with db.transacao() as conn:
        conn.execute(
            """INSERT INTO api_tokens (nome, prefixo, token_hash, escopos, atendente_id, expira_em)
               VALUES (%s, %s, %s, %s, %s, CASE WHEN %s::int IS NULL THEN NULL
                                                ELSE now() + make_interval(days => %s::int) END)""",
            (nome, prefixo, th, escopos, aid, dias, dias),
        )
    log.info("token criado prefixo=%s por=%s escopos=%s", prefixo, s.atendente_id, ",".join(escopos))
    # O token em claro só existe nesta resposta (no-store: não fica em cache)
    return _tpl(request, "supervisor_tokens.html", _ctx_tokens(token_novo=token), status=201,
                headers={"Cache-Control": "no-store"})


@router.post("/supervisor/tokens/{token_id}/revogar")
def revogar_token(request: Request, token_id: UUID, csrf_token: str = Form(""),
                  s: S.Sessao = Depends(S.exigir_supervisor)):
    S.validar_csrf(s, csrf_token or request.headers.get("x-csrf-token"))
    with db.transacao() as conn:
        r = conn.execute("UPDATE api_tokens SET revogado_em = now() WHERE id = %s AND revogado_em IS NULL "
                         "RETURNING prefixo", (token_id,)).fetchone()
    if r:
        log.info("token revogado prefixo=%s por=%s", r["prefixo"], s.atendente_id)
    return RedirectResponse("/supervisor/tokens", status_code=303)


def tratar_excecoes_web(app) -> None:
    @app.exception_handler(S.RedirecionarLogin)
    async def _login(request: Request, exc):
        if _htmx(request):
            return Response(status_code=401, headers={"HX-Redirect": "/login"})
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(S.CsrfInvalido)
    async def _csrf(request: Request, exc):
        log.warning("CSRF inválido em %s", request.url.path)
        return _tpl(request, "erro.html", {"status": 403, "mensagem": "Token CSRF inválido. Recarregue a página."},
                    status=403)

    @app.exception_handler(S.SemPermissao)
    async def _perm(request: Request, exc):
        return _tpl(request, "erro.html", {"status": 403, "mensagem": "Área restrita a supervisores."}, status=403)


def pagina_erro(request: Request, status: int, mensagem: str):
    if _htmx(request):
        return HTMLResponse(f'<div class="alerta erro" role="alert">{_esc(mensagem)}</div>', status_code=status)
    return _tpl(request, "erro.html", {"status": status, "mensagem": mensagem}, status=status)


def _esc(s: str) -> str:
    from markupsafe import escape

    return str(escape(s))
