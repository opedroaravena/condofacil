"""Cálculo da 2ª via: multa fixa + juros simples pro rata die até o novo vencimento."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

CENTAVO = Decimal("0.01")


def proximo_dia_util(d: date) -> date:
    # Sem calendário de feriados (lacuna conhecida): só pula sábado e domingo.
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def vencimento_sugerido(hoje: date, vencimento_original: date, prazo_dias: int) -> date:
    if vencimento_original >= hoje:
        return vencimento_original
    return proximo_dia_util(hoje + timedelta(days=prazo_dias))


@dataclass(frozen=True)
class SegundaVia:
    valor_original: Decimal
    vencimento_original: date
    vencimento_novo: date
    dias_atraso: int
    multa: Decimal
    juros: Decimal

    @property
    def valor_atualizado(self) -> Decimal:
        return self.valor_original + self.multa + self.juros


def calcular(valor_original: Decimal, vencimento_original: date, vencimento_novo: date,
             multa_pct: Decimal, juros_mes_pct: Decimal) -> SegundaVia:
    """Multa de `multa_pct`% uma vez; juros de `juros_mes_pct`% ao mês, pro rata die
    (mês comercial de 30 dias), contados do vencimento original ao novo vencimento.

    Boleto ainda não vencido (novo vencimento <= original): sem encargos.
    """
    valor = Decimal(valor_original)
    dias = max(0, (vencimento_novo - vencimento_original).days)
    if dias == 0:
        return SegundaVia(valor, vencimento_original, vencimento_novo, 0, Decimal("0.00"),
                          Decimal("0.00"))
    multa = (valor * Decimal(multa_pct) / 100).quantize(CENTAVO, ROUND_HALF_UP)
    juros = (valor * Decimal(juros_mes_pct) / 100 / 30 * dias).quantize(CENTAVO, ROUND_HALF_UP)
    return SegundaVia(valor, vencimento_original, vencimento_novo, dias, multa, juros)
