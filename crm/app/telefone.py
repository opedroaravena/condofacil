"""Normalização de telefones brasileiros para E.164 sem '+' (55 + DDD + número).

Aceita os formatos que aparecem de verdade em URA, bot e digitação:
"+55 (11) 98765-4321", "5511987654321", "011 98765-4321", "(11) 8765-4321",
"11987654321", "0xx11987654321", "+55 11 9 8765 4321".
Celular sem o nono dígito (8 dígitos começando em 6-9) recebe o 9 na frente.
"""

from __future__ import annotations

import re

# Mesma regra do CHECK em canais_contato e do domínio telefone_br do CondoAdmin
E164_BR = re.compile(r"^55[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})$")
_SEPARADORES = re.compile(r"[\s().\-/]")


def normalizar(bruto: str | None) -> str | None:
    """Devolve o telefone normalizado ou None se não for um número BR válido."""
    if not bruto:
        return None
    s = _SEPARADORES.sub("", bruto.strip().lower())
    s = s.replace("xx", "")  # "0xx11..."
    if s.startswith("+"):
        s = s[1:]
        if not s.startswith("55"):
            return None  # número estrangeiro
    if not s.isdigit():
        return None
    if s.startswith("00"):  # discagem internacional "0055..."
        s = s[2:]
    if s.startswith("0"):  # discagem DDD "011...", "01511..." (código de operadora)
        s = s[1:]
        if len(s) in (12, 13) and not s.startswith("55"):
            s = s[2:]  # remove código da operadora (15, 21, 41...)
    if len(s) in (10, 11):
        s = "55" + s
    elif len(s) in (12, 13) and not s.startswith("55"):
        return None
    if len(s) == 12 and s[4] in "6789":
        s = s[:4] + "9" + s[4:]  # celular antigo, sem o nono dígito
    return s if E164_BR.match(s) else None


def formatar(e164: str | None) -> str:
    """5511987654321 -> (11) 98765-4321, para exibição."""
    if not e164 or not E164_BR.match(e164):
        return e164 or ""
    ddd, num = e164[2:4], e164[4:]
    return f"({ddd}) {num[:-4]}-{num[-4:]}"
