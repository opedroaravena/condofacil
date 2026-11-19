"""Boletos de 12 meses com itens, pagamentos (em dia, em atraso, crônicos) e pedidos de 2ª via."""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from . import febraban
from .modelo import Mundo
from .util import TZ, dia_util, dinheiro, menos_meses

FRACAO_CRONICAS = 0.042
# probabilidade-base de pagar com atraso por mês da competência (pico em janeiro: IPTU/IPVA/escola)
P_ATRASO_MES = {1: 0.115, 2: 0.075, 3: 0.055, 4: 0.05, 5: 0.048, 6: 0.05, 7: 0.052, 8: 0.048,
                9: 0.047, 10: 0.048, 11: 0.05, 12: 0.045}


def competencias(data_ref: date) -> list[date]:
    primeiro = data_ref.replace(day=1)
    return [menos_meses(primeiro, k) for k in range(11, -1, -1)]


def encargos(valor: Decimal, venc: date, pago: date, multa_pct: Decimal, juros_mes_pct: Decimal
             ) -> tuple[Decimal, Decimal, int]:
    """Multa (fixa) e juros simples pró-rata dia sobre o valor original."""
    dias = (pago - venc).days
    if dias <= 0:
        return Decimal("0.00"), Decimal("0.00"), 0
    multa = dinheiro(valor * multa_pct / 100)
    juros = dinheiro(valor * juros_mes_pct / 100 * Decimal(dias) / 30)
    return multa, juros, dias


def _dia_de_atendimento(d: date, minimo: date, maximo: date) -> date | None:
    """Ajusta para um dia útil (seg–sex, sem feriado) dentro de [minimo, maximo]."""
    for delta in (0, -1, 1, -2, 2, -3, 3):
        x = d + timedelta(days=delta)
        if minimo <= x <= maximo and dia_util(x):
            return x
    return None


def gerar_boletos(m: Mundo) -> None:
    p = m.p
    rng = p.rng("boletos")
    comps = competencias(p.data_ref)
    hoje = p.data_ref
    janela0 = p.inicio.date()

    unidades = m.ca["unidades"]
    n_cron = round(len(unidades) * FRACAO_CRONICAS)
    cronicas = sorted(rng.sample([u["id"] for u in unidades], n_cron))
    m.cronicas = set(cronicas)
    acordo_em: dict[int, date] = {}
    for uid in cronicas:
        if rng.random() < 0.3:
            acordo_em[uid] = comps[rng.randint(4, 10)] + timedelta(days=rng.randint(3, 25))
    m.acordos = acordo_em
    propensao = {u["id"]: rng.choices([0.3, 1.5, 4.0], weights=[60, 30, 10])[0] for u in unidades}

    contador = 10_000_001
    boletos = m.ca["boletos"]
    itens = m.ca["boleto_itens"]
    m.pedidos_2via = []

    for comp in comps:
        for u in unidades:
            c = u["_condo"]
            venc = date(comp.year, comp.month, c["dia_vencimento"])
            # orçamento do mês (reajuste anual a partir do mês da assembleia)
            idx = comps.index(comp)
            idx_reaj = next((k for k, x in enumerate(comps) if x.month == c["_reajuste_mes"]), 0)
            fator = Decimal(1) if idx >= idx_reaj else Decimal(1) / (1 + c["_reajuste_pct"])
            orcamento = c["_valor_m2"] * c["_area_total"] * fator
            taxa = dinheiro(u["fracao_ideal"] * orcamento)
            lin = [("Taxa ordinária", taxa), ("Fundo de reserva (10%)", dinheiro(taxa / 10))]
            if c["_agua"]:
                verao = comp.month in (12, 1, 2, 3)
                m3 = max(2.0, rng.lognormvariate(math.log(2.5 + float(u["area_m2"]) / 18), 0.35)) * (1.15 if verao else 1)
                m3 = round(m3, 1)
                lin.append((f"Consumo de água ({str(m3).replace('.', ',')} m³)", dinheiro(Decimal(str(m3)) * c["_tarifa_agua"])))
            if c["_rateio"]:
                ini, n_parc, obra, total = c["_rateio"]
                if ini <= idx < ini + n_parc:
                    lin.append((f"Rateio extra – {obra} ({idx - ini + 1}/{n_parc})",
                                dinheiro(u["fracao_ideal"] * total / n_parc)))
            if rng.random() < 0.004:
                lin.append(("Multa por infração ao regulamento interno", dinheiro(rng.choice([150, 200, 250, 300]))))
            valor = sum(v for _, v in lin)

            # nosso número e código de barras
            if c["banco_codigo"] == "341":
                nn8 = f"{contador % 10**8:08d}"
                campo, dac = febraban.campo_livre_itau(c["carteira"], nn8, c["agencia"], c["conta"][:5])
                nosso = f"{c['carteira']}/{nn8}-{dac}"
            else:
                nn11 = f"{contador:011d}"
                conta7 = c["conta"][:7]
                campo = febraban.campo_livre_bradesco(c["agencia"], c["carteira"], nn11, conta7)
                nosso = f"{c['carteira']}/{nn11}-{febraban.modulo11_bradesco(c['carteira'] + nn11)}"
            contador += 1
            barras = febraban.montar_codigo_barras(c["banco_codigo"], venc, valor, campo)
            linha = febraban.linha_digitavel(barras)
            criado = datetime.combine(venc - timedelta(days=12), time(3, rng.randint(0, 59), rng.randint(0, 59)), TZ)

            bid = len(boletos) + 1
            b = {"id": bid, "unidade_id": u["id"], "competencia": comp, "vencimento": venc,
                 "valor_original": valor, "nosso_numero": nosso, "linha_digitavel": linha,
                 "codigo_barras": barras, "status": "aberto", "valor_pago": None, "pago_em": None,
                 "criado_em": criado, "_unidade": u, "_condo": c}
            for desc, v in lin:
                itens.append({"id": len(itens) + 1, "boleto_id": bid, "descricao": desc, "valor": v})
            boletos.append(b)
            m.boletos_por_unidade[u["id"]].append(b)
            _decidir_pagamento(m, rng, b, propensao[u["id"]], acordo_em.get(u["id"]), hoje, janela0)


def _pedido(m: Mundo, b: dict, dia: date, venc_novo: date, tipo: str) -> None:
    c = b["_condo"]
    multa, juros, dias = encargos(b["valor_original"], b["vencimento"], venc_novo, c["multa_pct"], c["juros_mes_pct"])
    m.pedidos_2via.append({"boleto": b, "dia": dia, "vencimento_novo": venc_novo, "multa": multa, "juros": juros,
                           "dias_atraso": dias, "valor_atualizado": b["valor_original"] + multa + juros,
                           "tipo": tipo})


def _decidir_pagamento(m: Mundo, rng, b: dict, propensao: float, acordo: date | None, hoje: date,
                       janela0: date) -> None:
    venc, uid = b["vencimento"], b["unidade_id"]
    criado = b["criado_em"].date()
    ultimo = hoje - timedelta(days=1)

    cronica = uid in m.cronicas and (acordo is None or venc < acordo)
    if cronica:
        if rng.random() < 0.08:  # paga alguma coisa de vez em quando, sempre atrasado
            pago = venc + timedelta(days=rng.randint(20, 120))
            if pago < hoje:
                _pagar(b, pago)
                return
        if acordo and acordo < hoje:
            b["status"] = "acordo"
        if venc < hoje:
            d = venc + timedelta(days=rng.randint(1, 60))
            if rng.random() < 0.12 and d < hoje:
                dd = _dia_de_atendimento(d, venc + timedelta(days=1), min(ultimo, acordo or ultimo))
                if dd:
                    _pedido(m, b, dd, dd + timedelta(days=rng.choice([0, 1, 2, 3])), "cronica")
        return

    if venc >= hoje:
        # ainda não venceu: alguns já pagaram, alguns pediram 2ª via
        if criado < hoje and rng.random() < 0.07:
            d = _dia_de_atendimento(criado + timedelta(days=rng.randint(1, max(1, (hoje - criado).days))),
                                    criado + timedelta(days=1), ultimo)
            if d:
                _pedido(m, b, d, venc, "antecipada")
        if (venc - hoje).days <= 10 and rng.random() < 0.3:
            pago = hoje - timedelta(days=rng.randint(1, 4))
            if pago > criado:
                _pagar(b, pago)
        return

    p_atraso = min(0.6, P_ATRASO_MES[b["competencia"].month] * propensao)
    if rng.random() < p_atraso:
        atraso = int(min(120, max(1, round(rng.lognormvariate(math.log(7), 0.9)))))
        pago = venc + timedelta(days=atraso)
        if pago < hoje:
            if rng.random() < 0.72:
                d = _dia_de_atendimento(pago - timedelta(days=rng.choice([0, 0, 0, 1, 1, 2, 3])),
                                        venc + timedelta(days=1), pago)
                if d:
                    _pedido(m, b, d, pago, "atraso")
            _pagar(b, pago)
        else:
            # vai pagar depois da data de referência: hoje está vencido em aberto
            if rng.random() < 0.4:
                d = _dia_de_atendimento(venc + timedelta(days=rng.randint(1, max(1, (hoje - venc).days))),
                                        venc + timedelta(days=1), ultimo)
                if d:
                    _pedido(m, b, d, min(d + timedelta(days=rng.choice([0, 1, 2, 3])), hoje + timedelta(days=5)),
                            "vencido")
        return

    # paga em dia
    antecedencia = rng.choices([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10], weights=[30, 15, 10, 8, 7, 6, 6, 5, 5, 4, 4])[0]
    pago = max(criado + timedelta(days=1), venc - timedelta(days=antecedencia))
    if rng.random() < 0.135:
        d0 = venc - timedelta(days=rng.choices(range(7), weights=[20, 25, 18, 12, 10, 8, 7])[0])
        d = _dia_de_atendimento(d0, max(criado + timedelta(days=1), janela0), min(venc, ultimo))
        if d:
            _pedido(m, b, d, venc, "em_dia")
            pago = max(pago, d)
    _pagar(b, min(pago, venc))


def _pagar(b: dict, pago: date) -> None:
    c = b["_condo"]
    multa, juros, _ = encargos(b["valor_original"], b["vencimento"], pago, c["multa_pct"], c["juros_mes_pct"])
    b["status"] = "pago"
    b["pago_em"] = pago
    b["valor_pago"] = b["valor_original"] + multa + juros
