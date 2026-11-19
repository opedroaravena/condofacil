"""Modelos Pydantic da API v1 (também usados pela UI para validar o formulário)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from . import telefone

Canal = Literal["telefone", "whatsapp", "email"]
Direcao = Literal["entrada", "saida"]
Resultado = Literal["resolvido", "encaminhado", "pendente", "sem_retorno", "abandonado"]
Origem = Literal["web", "api", "importacao"]

REF_EXTERNA = re.compile(r"^(CH|RS|SV)-[0-9]{4}-[0-9]{6}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class NovaInteracao(BaseModel):
    """Corpo de POST /api/v1/interacoes."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "morador_id": "0f8b5a3e-7c1d-4e2a-9b6f-1d2c3e4f5a6b",
                    "canal": "whatsapp",
                    "contato_valor": "+55 (11) 98765-4321",
                    "direcao": "entrada",
                    "motivo_codigo": "SEGUNDA_VIA_BOLETO",
                    "resultado": "resolvido",
                    "resumo": "Morador pediu a 2ª via do boleto de novembro; enviada pelo WhatsApp.",
                    "referencia_externa": "SV-2026-000123",
                    "iniciado_em": "2026-11-19T14:30:00-03:00",
                    "finalizado_em": "2026-11-19T14:35:12-03:00",
                },
                {
                    "morador_id": None,
                    "canal": "telefone",
                    "contato_valor": "11 3456-7890",
                    "motivo_codigo": "INFORMACOES_GERAIS",
                    "resultado": "resolvido",
                    "resumo": "Número não identificado perguntou o horário da administradora.",
                    "iniciado_em": "2026-11-19T09:00:00-03:00",
                    "finalizado_em": "2026-11-19T09:02:30-03:00",
                },
            ]
        },
    )

    morador_id: UUID | None = Field(
        default=None, description="Morador do CRM. `null` registra um contato não identificado."
    )
    canal: Canal
    contato_valor: str = Field(
        min_length=3, max_length=120,
        description="Telefone (qualquer formato BR; é normalizado para E.164 sem '+') ou e-mail.",
    )
    direcao: Direcao = "entrada"
    motivo_codigo: str = Field(min_length=2, max_length=40, description="Código de um motivo ativo (GET /motivos).")
    resultado: Resultado
    resumo: str = Field(max_length=4000, description="Mínimo de 10 caracteres sem contar espaços nas pontas.")
    referencia_externa: str | None = Field(
        default=None,
        description="Protocolo do CondoAdmin (`CH-`, `RS-` ou `SV-AAAA-NNNNNN`). Obrigatório se resultado = encaminhado.",
        examples=["CH-2026-004812"],
    )
    iniciado_em: AwareDatetime = Field(description="ISO-8601 com fuso.")
    finalizado_em: AwareDatetime = Field(description="ISO-8601 com fuso; >= iniciado_em.")

    @field_validator("resumo")
    @classmethod
    def _resumo(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 10:
            raise ValueError("o resumo precisa ter pelo menos 10 caracteres")
        return v

    @field_validator("motivo_codigo")
    @classmethod
    def _motivo(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("referencia_externa", mode="before")
    @classmethod
    def _ref(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("referência externa deve ser texto")
        v = v.strip().upper()
        if not v:
            return None
        if not REF_EXTERNA.match(v):
            raise ValueError("referência externa deve ter o formato CH-AAAA-NNNNNN, RS-AAAA-NNNNNN ou SV-AAAA-NNNNNN")
        return v

    @model_validator(mode="after")
    def _regras(self) -> "NovaInteracao":
        if self.canal in ("telefone", "whatsapp"):
            norm = telefone.normalizar(self.contato_valor)
            if norm is None:
                raise ValueError("contato_valor não é um telefone brasileiro válido")
            self.contato_valor = norm
        else:
            v = self.contato_valor.strip().lower()
            if not _EMAIL.match(v):
                raise ValueError("contato_valor não é um e-mail válido")
            self.contato_valor = v
        if self.finalizado_em < self.iniciado_em:
            raise ValueError("finalizado_em não pode ser anterior a iniciado_em")
        if self.finalizado_em > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("finalizado_em está no futuro")
        if self.finalizado_em - self.iniciado_em > timedelta(hours=24):
            raise ValueError("uma interação não pode durar mais de 24 horas")
        if self.resultado == "encaminhado" and not self.referencia_externa:
            raise ValueError("resultado 'encaminhado' exige referencia_externa (protocolo do CondoAdmin)")
        return self


class Motivo(BaseModel):
    codigo: str = Field(examples=["SEGUNDA_VIA_BOLETO"])
    descricao: str = Field(examples=["Segunda via de boleto"])
    grupo: str = Field(examples=["financeiro"])
    ordem: int = Field(examples=[10])


class ListaMotivos(BaseModel):
    itens: list[Motivo]


class Canal_(BaseModel):
    tipo: Canal
    valor: str = Field(examples=["5511987654321"])
    principal: bool
    verificado: bool
    origem: Literal["condoadmin", "atendimento"]


class Unidade(BaseModel):
    model_config = ConfigDict(extra="allow")
    condominio_codigo: str | None = Field(default=None, examples=["CF012"])
    descricao: str | None = Field(default=None, examples=["Bloco B 304"])
    vinculo: str | None = Field(default=None, examples=["proprietario"])


class Morador(BaseModel):
    id: UUID
    ref_condoadmin: int | None = Field(examples=[123])
    nome: str = Field(examples=["Maria das Graças Oliveira"])
    cpf_mascarado: str | None = Field(examples=["***.456.789-**"])
    email: str | None = Field(examples=["maria@example.com"])
    unidades: list[Unidade]
    canais: list[Canal_]
    sincronizado_em: datetime | None


class ListaMoradores(BaseModel):
    telefone: str = Field(description="Telefone normalizado usado na busca", examples=["5511987654321"])
    itens: list[Morador]


class MotivoRef(BaseModel):
    codigo: str
    descricao: str
    grupo: str


class AtendenteRef(BaseModel):
    id: UUID
    nome: str


class Interacao(BaseModel):
    id: UUID
    protocolo: str = Field(examples=["AT-2026-0001234"])
    morador_id: UUID | None
    canal: Canal
    contato_valor: str
    direcao: Direcao
    motivo: MotivoRef
    resultado: Resultado
    resumo: str
    referencia_externa: str | None
    atendente: AtendenteRef
    iniciado_em: datetime
    finalizado_em: datetime
    duracao_seg: int
    origem: Origem
    criado_em: datetime


class PaginaInteracoes(BaseModel):
    itens: list[Interacao]
    pagina: int = Field(examples=[1])
    por_pagina: int = Field(examples=[20])
    total: int = Field(examples=[57])
    proxima_pagina: int | None = Field(examples=[2])
