"""Boleto de cobrança FEBRABAN: código de barras (44) e linha digitável (47 dígitos).

Código de barras: banco(3) moeda(1) DV(1) fator(4) valor(10) campo livre(25).
  DV geral: módulo 11, pesos 2..9 da direita para a esquerda; resto 0, 1 ou 10 -> 1.
Linha digitável: 3 campos com DV módulo 10 + DV geral + fator/valor.
Fator de vencimento: dias desde 07/10/1997; ao atingir 9999 (21/02/2025) recomeça em 1000
em 22/02/2025 (regra nova da FEBRABAN).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

BASE_FATOR = date(1997, 10, 7)
REINICIO_FATOR = date(2025, 2, 22)


def fator_vencimento(venc: date) -> str:
    if venc >= REINICIO_FATOR:
        f = 1000 + (venc - REINICIO_FATOR).days
    else:
        f = (venc - BASE_FATOR).days
    if not 1000 <= f <= 9999:
        raise ValueError(f"vencimento fora da faixa do fator: {venc}")
    return f"{f:04d}"


def modulo10(num: str) -> int:
    s, peso = 0, 2
    for d in reversed(num):
        p = int(d) * peso
        s += p // 10 + p % 10
        peso = 1 if peso == 2 else 2
    r = s % 10
    return 0 if r == 0 else 10 - r


def modulo11_barras(num: str) -> int:
    s, peso = 0, 2
    for d in reversed(num):
        s += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - s % 11
    return 1 if dv in (0, 10, 11) else dv


def modulo11_bradesco(num: str) -> str:
    """DV do nosso número Bradesco (base 7, resto 1 -> 'P', 0 -> '0')."""
    s, peso = 0, 2
    for d in reversed(num):
        s += int(d) * peso
        peso = 2 if peso == 7 else peso + 1
    r = s % 11
    if r == 0:
        return "0"
    if r == 1:
        return "P"
    return str(11 - r)


def modulo11_conta_bradesco(num: str) -> str:
    s, peso = 0, 2
    for d in reversed(num):
        s += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    r = 11 - s % 11
    return "0" if r >= 10 else str(r)


def campo_livre_itau(carteira: str, nosso8: str, agencia4: str, conta5: str) -> tuple[str, str]:
    """Itaú (341): carteira(3) nn(8) DAC agência(4) conta(5) DAC '000'. Retorna (campo, DAC nn)."""
    dac_nn = modulo10(agencia4 + conta5 + carteira + nosso8)
    dac_conta = modulo10(agencia4 + conta5)
    campo = f"{carteira}{nosso8}{dac_nn}{agencia4}{conta5}{dac_conta}000"
    assert len(campo) == 25
    return campo, str(dac_nn)


def campo_livre_bradesco(agencia4: str, carteira2: str, nosso11: str, conta7: str) -> str:
    """Bradesco (237): agência(4) carteira(2) nn(11) conta(7) '0'."""
    campo = f"{agencia4}{carteira2}{nosso11}{conta7}0"
    assert len(campo) == 25
    return campo


def montar_codigo_barras(banco: str, venc: date, valor: Decimal, campo_livre: str) -> str:
    centavos = int((valor * 100).to_integral_value())
    if not 0 < centavos < 10**10:
        raise ValueError("valor fora da faixa")
    sem_dv = f"{banco}9{fator_vencimento(venc)}{centavos:010d}{campo_livre}"
    assert len(sem_dv) == 43
    dv = modulo11_barras(sem_dv)
    return sem_dv[:4] + str(dv) + sem_dv[4:]


def linha_digitavel(codigo: str) -> str:
    """Formata a linha digitável 'AAAAA.AAAAA BBBBB.BBBBBB CCCCC.CCCCCC D EEEEEEEEEEEEEE'."""
    if len(codigo) != 44:
        raise ValueError("código de barras deve ter 44 dígitos")
    banco_moeda, dv, fator_valor, livre = codigo[:4], codigo[4], codigo[5:19], codigo[19:]
    c1 = banco_moeda + livre[:5]
    c2 = livre[5:15]
    c3 = livre[15:25]
    c1 += str(modulo10(c1))
    c2 += str(modulo10(c2))
    c3 += str(modulo10(c3))
    return f"{c1[:5]}.{c1[5:]} {c2[:5]}.{c2[5:]} {c3[:5]}.{c3[5:]} {dv} {fator_valor}"


def barras_da_linha(linha: str) -> str:
    """Reconstrói o código de barras a partir da linha digitável (para validação)."""
    d = "".join(ch for ch in linha if ch.isdigit())
    if len(d) != 47:
        raise ValueError("linha digitável deve ter 47 dígitos")
    c1, c2, c3, dv, fv = d[0:10], d[10:21], d[21:32], d[32], d[33:47]
    return c1[:4] + dv + fv + c1[4:9] + c2[:10] + c3[:10]


def linha_valida(linha: str) -> bool:
    d = "".join(ch for ch in linha if ch.isdigit())
    if len(d) != 47:
        return False
    c1, c2, c3 = d[0:10], d[10:21], d[21:32]
    if any(modulo10(c[:-1]) != int(c[-1]) for c in (c1, c2, c3)):
        return False
    return barras_valido(barras_da_linha(linha))


def barras_valido(codigo: str) -> bool:
    if len(codigo) != 44 or not codigo.isdigit():
        return False
    return modulo11_barras(codigo[:4] + codigo[5:]) == int(codigo[4])
