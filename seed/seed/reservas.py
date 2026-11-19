"""Reservas de espaços comuns sem sobreposição, cancelamentos e lista de espera."""
from __future__ import annotations

import heapq
import math
from datetime import date, datetime, time, timedelta

from .cadastro import quem_mora
from .modelo import Mundo
from .util import TZ, Calendario, Escolha, feriados, instante_no_dia, proximo_expediente

PEDIDOS = 1560

SLOTS = {
    "Salão de festas": ([(10, 16), (12, 18), (17, 23), (18, 23)], [30, 15, 40, 15]),
    "Churrasqueira": ([(11, 16), (12, 17), (17, 22)], [45, 15, 40]),
    "Espaço gourmet": ([(11, 16), (18, 23)], [45, 55]),
    "Quadra poliesportiva": ([(h, h + 2) for h in range(8, 22, 2)], [1, 1, 1, 1, 1.3, 1.6, 1.8]),
    "Salão de jogos": ([(9, 12), (13, 16), (16, 19), (19, 22)], [1, 1.2, 1.4, 1.2]),
    "Brinquedoteca": ([(9, 12), (13, 16), (16, 19)], [1, 1.3, 1.3]),
}
MOTIVOS_CANCELAMENTO = ["Evento cancelado pelo morador.", "Mudança de data da comemoração.",
                        "Viagem de última hora.", "Problema de saúde na família.",
                        "Morador optou por outro local.", "Previsão de chuva; evento adiado."]


def inicio_dt(d: date, h: time) -> datetime:
    return datetime.combine(d, h, TZ)


def momento_fim_lista(le: dict) -> datetime:
    """Quando uma entrada da lista de espera saiu de 'aguardando' (expirada/cancelada).

    O banco não guarda esse instante; seed e backfill usam a mesma regra:
    expira no início do horário pedido; cancelamento na metade do caminho até lá.
    """
    alvo = inicio_dt(le["data"], le["inicio"])
    if le["status"] == "expirada":
        return alvo
    return le["criado_em"] + (alvo - le["criado_em"]) / 2


def _sobrepoe(a: tuple[time, time], b: tuple[time, time]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _peso_data(d: date) -> float:
    w = [0.35, 0.3, 0.35, 0.45, 2.0, 3.6, 1.6][d.weekday()]
    if d.month == 12:
        w *= 2.6 if d.day < 24 else 1.6
        if d.weekday() in (4, 5) and d.day <= 20:
            w *= 4.0      # confraternizações de fim de ano
    elif d.month == 11:
        w *= 1.2
    if d in feriados(d.year):
        w *= 1.6
    return w


def gerar_reservas(m: Mundo, cal: Calendario) -> None:
    p = m.p
    rng = p.rng("reservas")
    espacos = m.ca["espacos_comuns"]
    esc_espaco = Escolha(espacos, [e["_popularidade"] * e["_condo"]["_n_unid"] ** 1.4 for e in espacos])
    d0, d1 = p.inicio.date() + timedelta(days=3), p.data_ref + timedelta(days=60)
    dias = [d0 + timedelta(days=k) for k in range((d1 - d0).days)]
    esc_dia = Escolha(dias, [_peso_data(d) for d in dias])
    atendentes = [u for u in m.ca["usuarios"] if u["perfil"] == "atendente"]

    fila: list = []
    seq = 0

    def push(t: datetime, tipo: str, dado) -> None:
        nonlocal seq
        if t < p.agora:
            seq += 1
            heapq.heappush(fila, (t, seq, tipo, dado))

    # pedidos
    for _ in range(PEDIDOS):
        e = esc_espaco(rng)
        for _tent in range(6):
            d = esc_dia(rng)
            if not e["_concorrido"] and d.month == 12 and rng.random() < 0.5:
                continue
            slots, pesos = SLOTS[e["_base"]]
            ini_h, fim_h = rng.choices(slots, weights=pesos)[0]
            ini, fim = time(ini_h), time(fim_h)
            evento = inicio_dt(d, ini)
            med = 18 if e["_concorrido"] else 4
            lead = min(e["antecedencia_max_dias"], max(2, round(rng.lognormvariate(math.log(med), 0.75))))
            dia_pedido = d - timedelta(days=lead)
            t = instante_no_dia(rng, dia_pedido) if dia_pedido.weekday() != 6 else None
            if t is None or not (p.inicio <= t < p.agora):
                continue
            if evento - t < timedelta(hours=e["antecedencia_min_horas"]):
                continue
            push(t, "pedido", {"espaco": e, "data": d, "inicio": ini, "fim": fim})
            break

    ocupado: dict[tuple[int, date], list[dict]] = {}
    por_unidade_mes: dict[tuple[int, int, int, int], int] = {}
    lista: list[dict] = []
    reservas: list[dict] = []
    m.interacoes_reserva = []   # consumidas pelo atendimento

    def unidade_apta(e: dict, u: dict, d: date) -> bool:
        if e["bloqueia_inadimplente"] and u["id"] in m.cronicas:
            return False
        return por_unidade_mes.get((e["id"], u["id"], d.year, d.month), 0) < e["limite_mensal_por_unidade"]

    def livre(e: dict, d: date, ini: time, fim: time) -> bool:
        return not any(_sobrepoe((ini, fim), (r["inicio"], r["fim"])) for r in ocupado.get((e["id"], d), []))

    def criar(e, u, morador, d, ini, fim, t, criado_por, via_crm, origem) -> dict:
        r = {"espaco_id": e["id"], "unidade_id": u["id"], "morador_id": morador, "data": d, "inicio": ini,
             "fim": fim, "convidados": rng.randint(0, max(0, e["capacidade"] - 5)) if e["_concorrido"] else rng.randint(0, 8),
             "status": "confirmada", "criado_por": criado_por, "criado_em": t, "cancelado_em": None,
             "motivo_cancelamento": None, "_espaco": e, "_origem": origem}
        reservas.append(r)
        ocupado.setdefault((e["id"], d), []).append(r)
        k = (e["id"], u["id"], d.year, d.month)
        por_unidade_mes[k] = por_unidade_mes.get(k, 0) + 1
        # cancelamento futuro (~10%)
        if origem != "promovida" and rng.random() < 0.115:
            limite = inicio_dt(d, ini) - timedelta(hours=e["cancelamento_min_horas"])
            if limite - t > timedelta(hours=6):
                tc = t + (limite - t) * rng.uniform(0.1, 0.95)
                tc = proximo_expediente(rng, tc)
                if tc < limite:
                    push(tc, "cancela", r)
        return r

    while fila:
        t, _, tipo, dado = heapq.heappop(fila)
        if tipo == "pedido":
            e, d, ini, fim = dado["espaco"], dado["data"], dado["inicio"], dado["fim"]
            unidades = m.unidades_por_condo[e["condominio_id"]]
            u = rng.choice(unidades)
            for _t in range(4):
                if unidade_apta(e, u, d):
                    break
                u = rng.choice(unidades)
            morador = quem_mora(m, rng, u["id"])
            via_crm = rng.random() < 0.9
            atendente = rng.choice(atendentes)
            criado_por = atendente["id"] if via_crm else m.gestor_do_condo[e["condominio_id"]]
            if not unidade_apta(e, u, d):
                bloqueio = e["bloqueia_inadimplente"] and u["id"] in m.cronicas
                if via_crm:
                    m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": morador,
                                                 "unidade_id": u["id"], "atendente": atendente["login"],
                                                 "resultado": "resolvido", "ref": None,
                                                 "contexto": "inadimplente" if bloqueio else "limite",
                                                 "espaco": e["nome"], "data": d})
                continue
            if livre(e, d, ini, fim):
                r = criar(e, u, morador, d, ini, fim, t, criado_por, via_crm, "crm" if via_crm else "gestor")
                if via_crm:
                    m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": morador,
                                                 "unidade_id": u["id"], "atendente": atendente["login"],
                                                 "resultado": "resolvido", "reserva": r, "contexto": "reservada",
                                                 "espaco": e["nome"], "data": d})
                continue
            # ocupado: tenta o outro horário do dia; se concorrido, entra na lista de espera
            alternativas = [s for s in SLOTS[e["_base"]][0] if livre(e, d, time(s[0]), time(s[1]))]
            if alternativas and rng.random() < 0.3:
                a = rng.choice(alternativas)
                r = criar(e, u, morador, d, time(a[0]), time(a[1]), t, criado_por, via_crm,
                          "crm" if via_crm else "gestor")
                if via_crm:
                    m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": morador,
                                                 "unidade_id": u["id"], "atendente": atendente["login"],
                                                 "resultado": "resolvido", "reserva": r, "contexto": "outro_horario",
                                                 "espaco": e["nome"], "data": d})
                continue
            ja = any(le["espaco_id"] == e["id"] and le["unidade_id"] == u["id"] and le["data"] == d
                     and le["inicio"] == ini and le["status"] == "aguardando" for le in lista)
            if e["_concorrido"] and via_crm and not ja:
                le = {"espaco_id": e["id"], "unidade_id": u["id"], "morador_id": morador, "data": d, "inicio": ini,
                      "fim": fim, "status": "aguardando", "reserva_id": None, "criado_por": atendente["id"],
                      "criado_em": t, "_reserva": None}
                lista.append(le)
                m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": morador,
                                             "unidade_id": u["id"], "atendente": atendente["login"],
                                             "resultado": "pendente", "ref": None, "contexto": "lista_espera",
                                             "espaco": e["nome"], "data": d})
            elif via_crm:
                m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": morador,
                                             "unidade_id": u["id"], "atendente": atendente["login"],
                                             "resultado": "resolvido", "ref": None, "contexto": "indisponivel",
                                             "espaco": e["nome"], "data": d})
        elif tipo == "cancela":
            r = dado
            e = r["_espaco"]
            r["status"] = "cancelada"
            r["cancelado_em"] = t
            r["motivo_cancelamento"] = rng.choice(MOTIVOS_CANCELAMENTO)
            ocupado[(e["id"], r["data"])].remove(r)
            k = (e["id"], r["unidade_id"], r["data"].year, r["data"].month)
            por_unidade_mes[k] -= 1
            if r["_origem"] == "crm" or rng.random() < 0.7:
                at = rng.choice(atendentes)
                m.interacoes_reserva.append({"motivo": "CANCELAR_RESERVA", "ts": t, "morador_id": r["morador_id"],
                                             "unidade_id": r["unidade_id"], "atendente": at["login"],
                                             "resultado": "resolvido", "reserva": r, "contexto": "cancelada",
                                             "espaco": e["nome"], "data": r["data"]})
                r["_cancelado_por_crm"] = True
            # promove o primeiro da fila que caiba no horário liberado
            candidatos = sorted((le for le in lista if le["espaco_id"] == e["id"] and le["data"] == r["data"]
                                 and le["status"] == "aguardando"
                                 and _sobrepoe((le["inicio"], le["fim"]), (r["inicio"], r["fim"]))),
                                key=lambda x: x["criado_em"])
            if candidatos:
                push(proximo_expediente(rng, t + timedelta(minutes=rng.randint(30, 300))), "promove", candidatos[0])
        elif tipo == "promove":
            le = dado
            e = m.ca["espacos_comuns"][le["espaco_id"] - 1]
            if le["status"] != "aguardando" or inicio_dt(le["data"], le["inicio"]) - t < timedelta(hours=24):
                continue
            if not livre(e, le["data"], le["inicio"], le["fim"]):
                continue
            u = m.unidade[le["unidade_id"]]
            at = rng.choice(atendentes)
            r = criar(e, u, le["morador_id"], le["data"], le["inicio"], le["fim"], t, at["id"], True, "promovida")
            le["status"] = "promovida"
            le["_reserva"] = r
            m.interacoes_reserva.append({"motivo": "RESERVA_ESPACO", "ts": t, "morador_id": le["morador_id"],
                                         "unidade_id": u["id"], "atendente": at["login"], "resultado": "resolvido",
                                         "reserva": r, "contexto": "promovida", "direcao": "saida",
                                         "espaco": e["nome"], "data": le["data"]})

    # estados finais
    for r in reservas:
        if r["status"] == "cancelada":
            continue
        if inicio_dt(r["data"], r["fim"]) <= p.agora:
            r["status"] = "concluida"
        elif r["_espaco"]["taxa_reserva"] > 0 and p.agora - r["criado_em"] < timedelta(hours=36):
            r["status"] = "pendente"   # aguardando pagamento da taxa
    for le in lista:
        if le["status"] != "aguardando":
            continue
        if rng.random() < 0.12:
            le["status"] = "cancelada"
            if momento_fim_lista(le) >= p.agora:
                le["status"] = "aguardando"
        if le["status"] == "aguardando" and inicio_dt(le["data"], le["inicio"]) <= p.agora:
            le["status"] = "expirada"

    reservas.sort(key=lambda r: r["criado_em"])
    seq_ano: dict[int, int] = {}
    for i, r in enumerate(reservas, start=1):
        n = seq_ano.get(r["criado_em"].year, 0) + 1
        seq_ano[r["criado_em"].year] = n
        r["id"] = i
        r["protocolo"] = f"RS-{r['criado_em'].year}-{n:06d}"
    lista.sort(key=lambda x: x["criado_em"])
    for i, le in enumerate(lista, start=1):
        le["id"] = i
        le["reserva_id"] = le["_reserva"]["id"] if le["_reserva"] else None
    m.ca["reservas"] = reservas
    m.ca["lista_espera"] = lista
