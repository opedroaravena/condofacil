"""Aplicação FastAPI do CRM de atendimento."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config, db, otel, telefone
from .api.v1 import router as api_router
from .problemas import registrar_handlers
from .seguranca import LimitadorTaxa
from .web import rotas as web

log = logging.getLogger("app")
TZ = ZoneInfo("America/Sao_Paulo")

DESCRICAO = """
API REST do CRM de atendimento da CondoFácil, usada pela URA e pelo bot de WhatsApp.

**Autenticação:** `Authorization: Bearer cfk_<prefixo8>_<segredo32>`. Tokens são criados por um
supervisor na UI (`/supervisor/tokens`) e exibidos uma única vez. Cada token tem escopos
(`moradores:ler`, `interacoes:ler`, `interacoes:escrever`, `motivos:ler`), expiração opcional e pode ser revogado.

**Rate limit:** 60 requisições/minuto por token (token bucket). Acima disso: `429` com `Retry-After`.
Os headers `RateLimit-Limit` e `RateLimit-Remaining` acompanham as respostas.

**Erros:** RFC 9457 (`application/problem+json`), com `erros[]` por campo nas validações.

**Telefones:** sempre normalizados para E.164 sem `+` (`5511987654321`).
"""


def _fmt_dt(v, fmt: str = "%d/%m/%Y %H:%M") -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    return v.astimezone(TZ).strftime(fmt)


def _fmt_duracao(seg) -> str:
    if seg is None:
        return ""
    m, s = divmod(int(seg), 60)
    return f"{m} min {s:02d} s" if m else f"{s} s"


def criar_app(cfg: config.Config | None = None) -> FastAPI:
    cfg = cfg or config.carregar()
    otel.configurar(cfg.otel_disabled)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.abrir(cfg.database_url, cfg.pool_min, cfg.pool_max)
        sync = None
        if cfg.sync_enabled:
            from .sync_moradores import SyncMoradores

            sync = SyncMoradores(cfg.kafka_bootstrap, cfg.sync_topic, cfg.sync_group)
            sync.iniciar()
        app.state.sync = sync
        log.info("CRM iniciado (sync=%s)", "ligado" if sync else "desligado")
        try:
            yield
        finally:
            if sync:
                sync.parar()
            db.fechar()
            otel.desligar()

    app = FastAPI(
        title="CondoFácil CRM — API de atendimento",
        version="1.0.0",
        description=DESCRICAO,
        lifespan=lifespan,
        openapi_tags=[{"name": "v1", "description": "API v1"}, {"name": "infra", "description": "Saúde"}],
        swagger_ui_parameters={"persistAuthorization": True},
    )
    app.state.cfg = cfg
    app.state.limitador = LimitadorTaxa(cfg.rate_limit_por_minuto)

    templates = Jinja2Templates(directory=str(cfg.base_dir / "templates"))
    templates.env.filters["dt"] = _fmt_dt
    templates.env.filters["tel"] = telefone.formatar
    templates.env.filters["duracao"] = _fmt_duracao
    app.state.templates = templates

    registrar_handlers(app, web.pagina_erro)
    web.tratar_excecoes_web(app)

    @app.middleware("http")
    async def cabecalhos_seguranca(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        p = request.url.path
        if not (p.startswith("/docs") or p.startswith("/redoc")):
            # Swagger UI carrega JS/CSS de CDN; o resto do app é só 'self'
            resp.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                "frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
            )
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.get("/healthz", tags=["infra"], summary="Saúde (testa o banco)")
    def healthz():
        try:
            with db.pool().connection(timeout=3) as conn:
                conn.execute("SELECT 1")
        except Exception:
            log.exception("healthz: banco indisponível")
            return JSONResponse({"status": "erro", "banco": "indisponível"}, status_code=503)
        return {"status": "ok"}

    app.include_router(api_router)
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=str(cfg.base_dir / "static")), name="static")

    otel.instrumentar_app(app)
    return app
