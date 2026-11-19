"""Código de barras e linha digitável de boleto (padrão FEBRABAN, 44 posições).

Código de barras:
    [0:3]   banco (341 = Itaú)
    [3]     moeda (9 = real)
    [4]     DV geral (módulo 11, pesos 2..9 da direita para a esquerda)
    [5:9]   fator de vencimento
    [9:19]  valor em centavos (10 dígitos)
    [19:44] campo livre (25 posições, definido pelo banco)

Linha digitável (47 dígitos): três campos com DV módulo 10, o DV geral e
fator+valor.

Fator de vencimento: dias desde 07/10/1997. Ao chegar a 9999 (21/02/2025) ele
recomeça em 1000 (22/02/2025), regra FEBRABAN em vigor desde 2025.

Campo livre: padrão Itaú, carteiras "comuns" (109, 157, 175...):
    carteira(3) + nosso número(8) + DAC[agência+conta+carteira+nosso número](1)
    + agência(4) + conta(5) + DAC[agência+conta](1) + "000"
Para as carteiras 126, 131, 146, 150 e 168 o DAC do nosso número usa só
carteira + nosso número (manual Itaú "Cobrança - layout de código de barras").
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

DATA_BASE = date(1997, 10, 7)
CARTEIRAS_DAC_CURTO = {"126", "131", "146", "150", "168"}


def modulo10(numero: str) -> int:
    soma = 0
    peso = 2
    for ch in reversed(numero):
        p = int(ch) * peso
        soma += p // 10 + p % 10
        peso = 1 if peso == 2 else 2
    return (10 - soma % 10) % 10


def modulo11_geral(numero: str) -> int:
    """DV geral do código de barras: resto 0, 1 ou 10 → 1."""
    soma = 0
    peso = 2
    for ch in reversed(numero):
        soma += int(ch) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - soma % 11
    return 1 if dv in (0, 1, 10, 11) else dv


def fator_vencimento(vencimento: date) -> str:
    dias = (vencimento - DATA_BASE).days
    if dias < 1000:
        raise ValueError("vencimento anterior a 03/07/2000 não tem fator válido")
    # 1000..9999 e recomeça: 22/02/2025 → 1000 (e assim a cada 9000 dias)
    return f"{(dias - 1000) % 9000 + 1000:04d}"


def data_do_fator(fator: int, referencia: date) -> date:
    """Data mais próxima de `referencia` que tem esse fator (o fator é cíclico)."""
    from datetime import timedelta

    candidatos = []
    for ciclo in range(-1, 6):
        dias = fator + ciclo * 9000
        if dias >= 1000:
            candidatos.append(DATA_BASE + timedelta(days=dias))
    return min(candidatos, key=lambda d: abs((d - referencia).days))


def _centavos(valor: Decimal) -> str:
    c = int((Decimal(valor) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if c < 0 or c > 9_999_999_999:
        raise ValueError("valor fora do intervalo do código de barras")
    return f"{c:010d}"


def _digitos(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def campo_livre_itau(carteira: str, nosso_numero: str, agencia: str, conta: str) -> str:
    """25 posições do campo livre Itaú. `conta` pode vir como '12345-6' ou '12345'."""
    cart = _digitos(carteira).zfill(3)[-3:]
    # Aceita o formato impresso 'CCC/NNNNNNNN-D' (carteira/número-DAC) ou só dígitos.
    nn_txt = nosso_numero or ""
    if "/" in nn_txt or "-" in nn_txt:
        nn_txt = nn_txt.split("/")[-1].split("-")[0]
    nn = _digitos(nn_txt).zfill(8)[-8:]
    ag = _digitos(agencia).zfill(4)[-4:]
    conta_sem_dv = _digitos((conta or "").split("-")[0]).zfill(5)[-5:]
    dac_conta = modulo10(ag + conta_sem_dv)
    base_dac_nn = cart + nn if cart in CARTEIRAS_DAC_CURTO else ag + conta_sem_dv + cart + nn
    dac_nn = modulo10(base_dac_nn)
    campo = f"{cart}{nn}{dac_nn}{ag}{conta_sem_dv}{dac_conta}000"
    assert len(campo) == 25
    return campo


def campo_livre_bradesco(carteira: str, nosso_numero: str, agencia: str, conta: str) -> str:
    """25 posições do campo livre Bradesco: agência(4) carteira(2) nosso número(11) conta(7) '0'.

    `nosso_numero` vem no formato impresso 'CC/NNNNNNNNNNN-D' (carteira/número-DV) ou só dígitos;
    o DV do nosso número e o da conta não entram no código de barras.
    """
    ag = _digitos(agencia).zfill(4)[-4:]
    cart = _digitos(carteira).zfill(2)[-2:]
    nn_txt = (nosso_numero or "").split("/")[-1].split("-")[0]
    nn = _digitos(nn_txt).zfill(11)[-11:]
    conta_sem_dv = _digitos((conta or "").split("-")[0]).zfill(7)[-7:]
    campo = f"{ag}{cart}{nn}{conta_sem_dv}0"
    assert len(campo) == 25
    return campo


def montar_codigo_barras(banco: str, vencimento: date, valor: Decimal, campo_livre: str) -> str:
    banco = _digitos(banco).zfill(3)
    if len(campo_livre) != 25 or not campo_livre.isdigit():
        raise ValueError("campo livre deve ter 25 dígitos")
    sem_dv = f"{banco}9{fator_vencimento(vencimento)}{_centavos(valor)}{campo_livre}"
    dv = modulo11_geral(sem_dv)
    return sem_dv[:4] + str(dv) + sem_dv[4:]


def linha_digitavel(codigo_barras: str, formatada: bool = True) -> str:
    cb = codigo_barras
    if len(cb) != 44 or not cb.isdigit():
        raise ValueError("código de barras deve ter 44 dígitos")
    livre = cb[19:44]
    c1 = cb[0:4] + livre[0:5]
    c2 = livre[5:15]
    c3 = livre[15:25]
    c1 += str(modulo10(c1))
    c2 += str(modulo10(c2))
    c3 += str(modulo10(c3))
    c4 = cb[4]
    c5 = cb[5:19]
    if not formatada:
        return c1 + c2 + c3 + c4 + c5
    return f"{c1[:5]}.{c1[5:]} {c2[:5]}.{c2[5:]} {c3[:5]}.{c3[5:]} {c4} {c5}"


def codigo_barras_da_linha(linha: str) -> str:
    """Reconstrói o código de barras a partir da linha digitável (valida os DVs)."""
    d = _digitos(linha)
    if len(d) != 47:
        raise ValueError("linha digitável deve ter 47 dígitos")
    c1, c2, c3, c4, c5 = d[0:10], d[10:21], d[21:32], d[32], d[33:47]
    for campo in (c1, c2, c3):
        if modulo10(campo[:-1]) != int(campo[-1]):
            raise ValueError("DV de campo da linha digitável inválido")
    cb = c1[0:4] + c4 + c5 + c1[4:9] + c2[0:10] + c3[0:10]
    if not codigo_barras_valido(cb):
        raise ValueError("DV geral inválido")
    return cb


def codigo_barras_valido(cb: str) -> bool:
    if len(cb) != 44 or not cb.isdigit():
        return False
    return modulo11_geral(cb[:4] + cb[5:]) == int(cb[4])


@dataclass(frozen=True)
class Boleto:
    codigo_barras: str
    linha_digitavel: str


def gerar(banco: str, carteira: str, agencia: str, conta: str, nosso_numero: str,
          vencimento: date, valor: Decimal) -> Boleto:
    codigo_banco = _digitos(banco).zfill(3)
    if codigo_banco == "341":
        livre = campo_livre_itau(carteira, nosso_numero, agencia, conta)
    elif codigo_banco == "237":
        livre = campo_livre_bradesco(carteira, nosso_numero, agencia, conta)
    else:
        raise NotImplementedError(f"campo livre do banco {banco} não implementado")
    cb = montar_codigo_barras(banco, vencimento, valor, livre)
    return Boleto(cb, linha_digitavel(cb))
