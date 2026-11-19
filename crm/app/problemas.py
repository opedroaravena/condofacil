"""Erros no formato RFC 9457 (application/problem+json)."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

TIPO_BASE = "https://crm.condofacil.com.br/problemas/"
MIDIA = "application/problem+json"

_TITULOS = {
    400: "Requisição inválida",
    401: "Não autenticado",
    403: "Sem permissão",
    404: "Não encontrado",
    405: "Método não permitido",
    409: "Conflito",
    415: "Tipo de mídia não suportado",
    422: "Dados inválidos",
    429: "Muitas requisições",
    500: "Erro interno",
    503: "Serviço indisponível",
}


class ErroCampo(BaseModel):
    campo: str = Field(examples=["body.resumo"])
    mensagem: str = Field(examples=["o resumo precisa ter pelo menos 10 caracteres"])


class Problema(BaseModel):
    """Corpo de erro RFC 9457."""

    type: str = Field(examples=[TIPO_BASE + "dados-invalidos"])
    title: str = Field(examples=["Dados inválidos"])
    status: int = Field(examples=[422])
    detail: str | None = Field(default=None, examples=["motivo_codigo desconhecido ou inativo"])
    instance: str | None = Field(default=None, examples=["/api/v1/interacoes"])
    erros: list[ErroCampo] | None = None


class ErroProblema(Exception):
    """Exceção de domínio que vira problem+json."""

    def __init__(
        self,
        status: int,
        tipo: str,
        detail: str | None = None,
        *,
        title: str | None = None,
        erros: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail or tipo)
        self.status = status
        self.tipo = tipo
        self.detail = detail
        self.title = title or _TITULOS.get(status, "Erro")
        self.erros = erros
        self.headers = headers or {}


def corpo(status: int, tipo: str, detail: str | None, instance: str | None, *, title: str | None = None,
          erros: list[dict[str, str]] | None = None) -> dict[str, Any]:
    c: dict[str, Any] = {
        "type": TIPO_BASE + tipo,
        "title": title or _TITULOS.get(status, "Erro"),
        "status": status,
    }
    if detail:
        c["detail"] = detail
    if instance:
        c["instance"] = instance
    if erros:
        c["erros"] = erros
    return c


def resposta(status: int, tipo: str, detail: str | None, instance: str | None = None, *,
             title: str | None = None, erros=None, headers=None) -> JSONResponse:
    return JSONResponse(
        corpo(status, tipo, detail, instance, title=title, erros=erros),
        status_code=status,
        media_type=MIDIA,
        headers=headers,
    )


def _eh_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


_MSGS = {
    "missing": "campo obrigatório",
    "extra_forbidden": "campo não permitido",
    "string_too_short": "deve ter pelo menos {min_length} caracteres",
    "string_too_long": "deve ter no máximo {max_length} caracteres",
    "string_type": "deve ser texto",
    "literal_error": "valor inválido; use um de: {expected}",
    "uuid_parsing": "UUID inválido",
    "uuid_type": "UUID inválido",
    "timezone_aware": "data/hora precisa ter fuso horário (ex.: 2026-11-19T14:30:00-03:00)",
    "datetime_parsing": "data/hora inválida (use ISO-8601)",
    "datetime_from_date_parsing": "data/hora inválida (use ISO-8601)",
    "datetime_type": "data/hora inválida (use ISO-8601)",
    "int_parsing": "deve ser um número inteiro",
    "greater_than_equal": "deve ser maior ou igual a {ge}",
    "less_than_equal": "deve ser menor ou igual a {le}",
    "json_invalid": "JSON inválido",
    "model_attributes_type": "o corpo deve ser um objeto JSON",
    "dict_type": "o corpo deve ser um objeto JSON",
}


def traduzir_erro(e: dict) -> str:
    """Mensagem em português para um erro do Pydantic."""
    if e.get("type") == "value_error":
        return str(e.get("msg", "inválido")).removeprefix("Value error, ")
    modelo = _MSGS.get(e.get("type", ""))
    if modelo:
        try:
            return modelo.format(**(e.get("ctx") or {}))
        except (KeyError, IndexError):
            pass
    return str(e.get("msg", "inválido"))


def registrar_handlers(app, html_erro) -> None:
    """html_erro(request, status, mensagem) renderiza a página de erro da UI."""

    @app.exception_handler(ErroProblema)
    async def _problema(request: Request, exc: ErroProblema):
        if not _eh_api(request) and html_erro is not None:
            return html_erro(request, exc.status, exc.detail or exc.title)
        return resposta(exc.status, exc.tipo, exc.detail, request.url.path, title=exc.title,
                        erros=exc.erros, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validacao(request: Request, exc: RequestValidationError):
        erros = []
        for e in exc.errors():
            loc = ".".join(str(p) for p in e.get("loc", ()))
            erros.append({"campo": loc, "mensagem": traduzir_erro(e)})
        if not _eh_api(request) and html_erro is not None:
            return html_erro(request, 422, "; ".join(f"{x['campo']}: {x['mensagem']}" for x in erros))
        return resposta(422, "dados-invalidos", "a requisição tem campos inválidos", request.url.path, erros=erros)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        tipo = {404: "nao-encontrado", 405: "metodo-nao-permitido", 401: "nao-autenticado",
                403: "sem-permissao"}.get(exc.status_code, "erro-http")
        detail = exc.detail if isinstance(exc.detail, str) else None
        if detail and detail == HTTPStatus(exc.status_code).phrase:
            detail = None  # frase padrão em inglês do Starlette; o title em português basta
        if not _eh_api(request) and html_erro is not None:
            return html_erro(request, exc.status_code, detail or _TITULOS.get(exc.status_code, "Erro"))
        return resposta(exc.status_code, tipo, detail, request.url.path, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _interno(request: Request, exc: Exception):
        import logging

        logging.getLogger("app.erros").exception("erro não tratado em %s %s", request.method, request.url.path)
        if not _eh_api(request) and html_erro is not None:
            return html_erro(request, 500, "Erro interno. Tente novamente.")
        return resposta(500, "erro-interno", "erro inesperado; o incidente foi registrado", request.url.path)
