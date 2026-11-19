from decimal import ROUND_HALF_UP, Decimal

from django import template

from chamados.models import STATUS_NOMES

register = template.Library()


@register.filter
def brl(valor):
    if valor is None or valor == "":
        return "—"
    v = Decimal(valor).quantize(Decimal("0.01"), ROUND_HALF_UP)
    sinal = "-" if v < 0 else ""
    inteiro, dec = f"{abs(v):.2f}".split(".")
    grupos = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    return f"{sinal}R$ {'.'.join(grupos)},{dec}"


@register.filter
def pct(valor):
    if valor is None:
        return "—"
    return f"{Decimal(valor):.1f}".replace(".", ",") + "%"


@register.filter
def status_chamado(valor):
    return STATUS_NOMES.get(valor, valor)


@register.filter
def get(dicionario, chave):
    return dicionario.get(chave) if dicionario else None


@register.inclusion_tag("_campo.html")
def campo(field, classe=""):
    return {"field": field, "classe": classe}
