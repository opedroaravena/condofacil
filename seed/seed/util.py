"""Tempo, aleatoriedade determinística e calendário (feriados, expediente)."""
from __future__ import annotations

import bisect
import math
import random
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")

# Namespace dos uuid5 do seed (ids do CRM, event_id do backfill). Fixo: muda tudo se mudar.
NS = uuid.UUID("6f3a4b8e-2c1d-5e7f-9a0b-c4d5e6f70812")

CENTAVO = Decimal("0.01")


def dinheiro(v) -> Decimal:
    return Decimal(v).quantize(CENTAVO, rounding=ROUND_HALF_UP)


@dataclass
class Params:
    seed: int
    data_ref: date
    agora: datetime = field(init=False)     # instante de referência: 00:00 da data de referência
    inicio: datetime = field(init=False)    # 12 meses antes

    def __post_init__(self) -> None:
        self.agora = datetime.combine(self.data_ref, time(0), TZ)
        self.inicio = datetime.combine(menos_meses(self.data_ref, 12), time(0), TZ)

    def rng(self, nome: str) -> random.Random:
        # random.Random(str) usa sha512 da string: determinístico entre execuções/processos.
        return random.Random(f"condofacil:{self.seed}:{nome}")


def menos_meses(d: date, n: int) -> date:
    m = d.month - 1 - n
    y = d.year + m // 12
    m = m % 12 + 1
    dia = min(d.day, [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return date(y, m, dia)


def uuid_rng(rng: random.Random) -> uuid.UUID:
    return uuid.UUID(int=rng.getrandbits(128), version=4)


def uuid5(chave: str) -> uuid.UUID:
    return uuid.uuid5(NS, chave)


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def lognormal_mediana(rng: random.Random, mediana: float, sigma: float) -> float:
    return mediana * math.exp(rng.gauss(0.0, sigma))


class Escolha:
    """Amostragem ponderada O(log n) com pesos fixos."""

    def __init__(self, itens, pesos):
        self.itens = list(itens)
        acc, tot = [], 0.0
        for p in pesos:
            tot += p
            acc.append(tot)
        if not self.itens or tot <= 0:
            raise ValueError("Escolha vazia")
        self.acc, self.tot = acc, tot

    def __call__(self, rng: random.Random):
        return self.itens[bisect.bisect_right(self.acc, rng.random() * self.tot)]


def maiores_restos(total: int, pcts: dict[str, float]) -> dict[str, int]:
    """Divide `total` segundo as porcentagens, somando exatamente `total`."""
    s = sum(pcts.values())
    brutos = {k: total * v / s for k, v in pcts.items()}
    base = {k: int(math.floor(v)) for k, v in brutos.items()}
    falta = total - sum(base.values())
    for k in sorted(brutos, key=lambda k: (brutos[k] - base[k]), reverse=True)[:falta]:
        base[k] += 1
    return base


# --------------------------------------------------------------------------- calendário
def _pascoa(ano: int) -> date:
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


@lru_cache(maxsize=None)
def feriados(ano: int) -> frozenset[date]:
    p = _pascoa(ano)
    fixos = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)]
    moveis = [p - timedelta(days=48), p - timedelta(days=47),  # carnaval (ponto facultativo)
              p - timedelta(days=2), p + timedelta(days=60)]   # sexta santa, Corpus Christi
    return frozenset([date(ano, m, d) for m, d in fixos] + moveis)


def dia_util(d: date) -> bool:
    return d.weekday() < 5 and d not in feriados(d.year)


def proximo_expediente(rng: random.Random, ts: datetime, *, sabado: bool = False,
                       ini: int = 8, fim: int = 18) -> datetime:
    """Empurra `ts` para dentro do expediente (seg–sex ini..fim; sábado 8–12 se permitido)."""
    ts = ts.astimezone(TZ)
    for _ in range(15):
        d = ts.date()
        util = dia_util(d)
        sab = sabado and d.weekday() == 5 and d not in feriados(d.year)
        h_fim = 12 if sab and not util else fim
        if util or sab:
            if ts.hour < ini:
                return datetime.combine(d, time(ini), TZ) + timedelta(minutes=rng.randint(0, 50))
            if ts.hour < h_fim:
                return ts
        ts = datetime.combine(d + timedelta(days=1), time(0), TZ)
    return ts


# Distribuição de chegada do atendimento: horário comercial, pico às 9–11h e na segunda de manhã.
_PESO_HORA_UTIL = {8: 0.75, 9: 1.35, 10: 1.45, 11: 1.3, 12: 0.75, 13: 0.85,
                   14: 1.2, 15: 1.2, 16: 1.05, 17: 0.8}
_PESO_HORA_SAB = {8: 0.8, 9: 1.2, 10: 1.2, 11: 0.9}
_PESO_DIA_SEMANA = [1.38, 1.12, 1.02, 0.97, 0.9, 0.22, 0.0]
_PESO_MES = {1: 1.12, 2: 1.0, 3: 1.02, 4: 0.97, 5: 0.98, 6: 0.95, 7: 1.0,
             8: 0.98, 9: 0.97, 10: 1.0, 11: 1.03, 12: 1.06}


def peso_dia_atendimento(d: date) -> float:
    if d in feriados(d.year):
        return 0.04
    return _PESO_DIA_SEMANA[d.weekday()] * _PESO_MES[d.month]


def instante_no_dia(rng: random.Random, d: date) -> datetime:
    """Hora de chegada de um contato no dia `d` (segunda de manhã concentra mais)."""
    if d.weekday() == 5:
        tab = _PESO_HORA_SAB
    else:
        tab = dict(_PESO_HORA_UTIL)
        if d.weekday() == 0:
            for h in (8, 9, 10, 11):
                tab[h] *= 1.45
    horas = list(tab)
    h = rng.choices(horas, weights=[tab[x] for x in horas])[0]
    return datetime.combine(d, time(h, rng.randint(0, 59), rng.randint(0, 59)), TZ)


class Calendario:
    """Sorteia instantes de atendimento ao longo da janela [inicio, agora)."""

    def __init__(self, params: Params):
        self.params = params
        dias, pesos = [], []
        d = params.inicio.date()
        while d < params.data_ref:
            dias.append(d)
            pesos.append(peso_dia_atendimento(d))
            d += timedelta(days=1)
        self.dias = dias
        self.escolha = Escolha(dias, pesos)

    def instante(self, rng: random.Random) -> datetime:
        return instante_no_dia(rng, self.escolha(rng))

    def instante_entre(self, rng: random.Random, ini: datetime, fim: datetime) -> datetime | None:
        """Instante de atendimento (dia e hora comerciais) dentro de (ini, fim)."""
        d0, d1 = max(ini.date(), self.params.inicio.date()), min(fim.date(), self.params.data_ref - timedelta(days=1))
        if d1 < d0:
            return None
        for _ in range(30):
            d = d0 + timedelta(days=rng.randint(0, (d1 - d0).days))
            if rng.random() < peso_dia_atendimento(d) / 1.6:
                t = instante_no_dia(rng, d)
                if ini < t < fim:
                    return t
        return None

    def instante_perto(self, rng: random.Random, alvo: date, desvio_dias: float,
                       deslocamento: float = 0.0) -> datetime | None:
        """Instante de atendimento em torno de `alvo` (ex.: vencimento), dentro da janela."""
        for _ in range(12):
            d = alvo + timedelta(days=round(rng.gauss(deslocamento, desvio_dias)))
            if not (self.params.inicio.date() <= d < self.params.data_ref):
                continue
            if rng.random() < peso_dia_atendimento(d) / 1.6:
                return instante_no_dia(rng, d)
        return None
