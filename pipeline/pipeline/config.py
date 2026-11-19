"""Leitura de variáveis de ambiente comuns ao relay e ao consumer."""
from __future__ import annotations

import os


def env(nome: str, padrao: str | None = None) -> str:
    valor = os.getenv(nome, padrao)
    if valor is None or valor == "":
        raise SystemExit(f"variável de ambiente obrigatória ausente: {nome}")
    return valor


def env_int(nome: str, padrao: int) -> int:
    return int(os.getenv(nome) or padrao)


def env_float(nome: str, padrao: float) -> float:
    return float(os.getenv(nome) or padrao)


def parse_sources(raw: str) -> list[tuple[str, str]]:
    """'nome=dsn, nome2=dsn2' -> [(nome, dsn), ...]. Tolera espaços e quebras de linha.

    Só o primeiro '=' separa nome de DSN, então DSNs com '?sslmode=...' funcionam.
    """
    fontes: list[tuple[str, str]] = []
    for parte in raw.split(","):
        parte = parte.strip()
        if not parte:
            continue
        nome, sep, dsn = parte.partition("=")
        nome, dsn = nome.strip(), dsn.strip()
        if not sep or not nome or not dsn:
            raise ValueError(f"SOURCES inválido (esperado nome=dsn): {parte!r}")
        if any(nome == n for n, _ in fontes):
            raise ValueError(f"SOURCES com nome repetido: {nome}")
        fontes.append((nome, dsn))
    if not fontes:
        raise ValueError("SOURCES vazio")
    return fontes


def parse_topics(raw: str, prefixo: str = "") -> list[str]:
    return [prefixo + t.strip() for t in raw.split(",") if t.strip()]
