"""Normalização de telefone e CPF digitados pelo atendente."""

import re


def so_digitos(valor: str | None) -> str:
    return re.sub(r"\D", "", valor or "")


def normalizar_telefone(valor: str | None) -> str | None:
    """Converte para o formato do domínio telefone_br (E.164 sem '+': 55+DDD+número).

    Aceita '(11) 98765-4321', '11987654321', '+55 11 98765-4321', '0xx11 98765-4321',
    '011 98765-4321' e '5511987654321'. Retorna None se não for um telefone válido.
    """
    d = so_digitos(valor)
    if d.startswith("00"):          # discagem internacional 0055...
        d = d[2:]
    if len(d) in (12, 13) and d.startswith("55"):
        pass
    else:
        d = d.lstrip("0")           # 0 de longa distância (011..., 0xx11 → já sem 'xx')
        if len(d) in (12, 13) and d.startswith("55") and len(d[2:]) in (10, 11):
            pass
        elif len(d) in (10, 11):
            d = "55" + d
        elif len(d) in (12, 13):   # operadora: 0 + 2 dígitos da operadora + DDD + número
            d = "55" + d[2:]
        else:
            return None
    if re.fullmatch(r"55[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})", d):
        return d
    return None


def cpf_valido(cpf: str) -> bool:
    if not re.fullmatch(r"\d{11}", cpf or "") or cpf == cpf[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(cpf[i]) * (n + 1 - i) for i in range(n))
        dv = (soma * 10) % 11 % 10
        if dv != int(cpf[n]):
            return False
    return True


def normalizar_cpf(valor: str | None) -> str | None:
    d = so_digitos(valor)
    return d if cpf_valido(d) else None
