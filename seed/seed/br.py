"""Documentos e contatos brasileiros: CPF, CNPJ, telefone E.164 (sem '+'), e-mail."""
from __future__ import annotations

import random
import re

from .util import sem_acento

# Mesmo regex do domínio telefone_br (condoadmin/sql/001_schema.sql) e do CHECK do CRM.
RE_TELEFONE = re.compile(r"^55[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})$")
RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------- CPF / CNPJ
def cpf_dvs(base9: str) -> str:
    s = sum(int(d) * (10 - i) for i, d in enumerate(base9))
    d1 = (s * 10) % 11 % 10
    s = sum(int(d) * (11 - i) for i, d in enumerate(base9 + str(d1)))
    d2 = (s * 10) % 11 % 10
    return f"{d1}{d2}"


def cpf_valido(c: str) -> bool:
    if not re.fullmatch(r"[0-9]{11}", c) or len(set(c)) == 1:
        return False
    return cpf_dvs(c[:9]) == c[9:]


def gerar_cpf(rng: random.Random) -> str:
    while True:
        base = f"{rng.randrange(10**9):09d}"
        if len(set(base)) > 1:
            return base + cpf_dvs(base)


_P1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
_P2 = [6] + _P1


def _dv_cnpj(nums: str, pesos: list[int]) -> int:
    r = sum(int(d) * p for d, p in zip(nums, pesos)) % 11
    return 0 if r < 2 else 11 - r


def cnpj_valido(c: str) -> bool:
    if not re.fullmatch(r"[0-9]{14}", c) or len(set(c)) == 1:
        return False
    return _dv_cnpj(c[:12], _P1) == int(c[12]) and _dv_cnpj(c[:13], _P2) == int(c[13])


def gerar_cnpj(rng: random.Random, filial: int = 1) -> str:
    base = f"{rng.randrange(10**7, 10**8):08d}{filial:04d}"
    d1 = _dv_cnpj(base, _P1)
    d2 = _dv_cnpj(base + str(d1), _P2)
    return f"{base}{d1}{d2}"


# --------------------------------------------------------------------------- telefones
def gerar_celular(rng: random.Random, ddd: str) -> str:
    # Celulares em uso começam com 9 e, na prática, 9[6-9]XXX-XXXX.
    return f"55{ddd}9{rng.choice('6789')}{rng.randrange(10**7):07d}"


def gerar_fixo(rng: random.Random, ddd: str) -> str:
    return f"55{ddd}{rng.choice('2345')}{rng.randrange(10**7):07d}"


def telefone_valido(t: str) -> bool:
    return bool(RE_TELEFONE.match(t))


# --------------------------------------------------------------------------- e-mail
DOMINIOS_EMAIL = [("gmail.com", 55), ("hotmail.com", 14), ("outlook.com", 8), ("yahoo.com.br", 6),
                  ("uol.com.br", 5), ("icloud.com", 4), ("terra.com.br", 3), ("bol.com.br", 3),
                  ("globo.com", 2)]
_PARTICULAS = {"de", "da", "do", "das", "dos", "e"}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z]", "", sem_acento(s).lower())


def email_de_nome(rng: random.Random, nome: str, ano_nasc: int | None, usados: set[str]) -> str:
    partes = [p for p in nome.split() if p.lower() not in _PARTICULAS]
    primeiro, ultimo = _slug(partes[0]), _slug(partes[-1])
    meio = _slug(partes[1]) if len(partes) > 2 else ""
    yy = f"{ano_nasc % 100:02d}" if ano_nasc else str(rng.randint(10, 99))
    padroes = [f"{primeiro}.{ultimo}", f"{primeiro}{ultimo}", f"{primeiro}.{ultimo}{yy}",
               f"{primeiro}_{ultimo}", f"{primeiro[0]}{ultimo}", f"{primeiro}{yy}",
               f"{primeiro}.{meio or ultimo}", f"{primeiro}{ultimo}{ano_nasc or yy}"]
    local = rng.choices(padroes, weights=[26, 14, 16, 6, 9, 6, 8, 15])[0]
    dom = rng.choices([d for d, _ in DOMINIOS_EMAIL], weights=[p for _, p in DOMINIOS_EMAIL])[0]
    email = f"{local}@{dom}"
    n = 1
    while email in usados:
        n += 1
        email = f"{local}{n}@{dom}"
    usados.add(email)
    return email


def email_corporativo(nome: str, dominio: str, usados: set[str]) -> str:
    partes = [p for p in nome.split() if p.lower() not in _PARTICULAS]
    base = f"{_slug(partes[0])}.{_slug(partes[-1])}"
    email, n = f"{base}@{dominio}", 1
    while email in usados:
        n += 1
        email = f"{base}{n}@{dominio}"
    usados.add(email)
    return email
