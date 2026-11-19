"""Chamados de manutenção com histórico que percorre apenas transições válidas."""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta

from .cadastro import PRESTADOR_DA_CATEGORIA, quem_mora
from .modelo import EXIGE_COMENTARIO, Mundo, Subcategoria
from .util import Calendario, Escolha, proximo_expediente

TOTAL_CHAMADOS = 6000
VIA_CRM = 2480          # abertos durante uma interação ABRIR_CHAMADO do CRM

PESO_CATEGORIA = {"Hidráulica": 22, "Elétrica": 18, "Elevadores": 9, "Portaria e acesso": 11,
                  "Limpeza e conservação": 8, "Áreas comuns": 8, "Segurança": 4, "Jardinagem": 4,
                  "Infiltração e estrutura": 8, "Barulho e convivência": 8}
# sazonalidade: chuvas (dez–mar) e verão
SAZONAL = {"Infiltração e estrutura": {12: 1.9, 1: 2.1, 2: 1.8, 3: 1.4},
           "Hidráulica": {12: 1.15, 1: 1.2, 2: 1.15},
           "Elétrica": {12: 1.2, 1: 1.3, 2: 1.2},
           "Jardinagem": {10: 1.4, 11: 1.4, 12: 1.3},
           "Barulho e convivência": {12: 1.4, 1: 1.3, 7: 1.2}}
SIGMA = {"urgente": 0.55, "alta": 0.7, "media": 0.8, "baixa": 0.9}
Z_SLA = 2.5             # mediana = SLA * exp(-Z*sigma); com esperas e encalhes, ~12% dos resolvidos estouram
P_CANCELA = 0.072
# Encalhados (orçamento, peça, aprovação do síndico/assembleia) dependem da prioridade:
# um elevador parado pode esperar semanas por uma peça, mas não meses; uma poda ou uma
# infiltração na fachada pode esperar aprovação em assembleia por um semestre.
# Calibrado (seed 42): 75% fechados, 7,5% resolvidos, ~10% em andamento, 7,5% cancelados;
# resolução média urgente ≈ 13 h (mediana 1 h), baixa ≈ 37 dias (mediana 1 dia).
P_ENCALHE = {"urgente": 0.03, "alta": 0.10, "media": 0.30, "baixa": 0.40}
ENCALHE_MEDIANA_DIAS = {"urgente": 10, "alta": 40, "media": 240, "baixa": 360}
P_NUNCA_FECHADO = 0.09
NIVEIS = ["baixa", "media", "alta", "urgente"]

COMENTARIOS = {
    ("aberto", "cancelado"): ["Chamado duplicado; já existe outro aberto para o mesmo problema.",
                              "Morador informou que o problema foi resolvido por conta própria.",
                              "Aberto por engano.", "Solicitação não é de responsabilidade do condomínio."],
    ("em_triagem", "aguardando_morador"): ["Solicitadas fotos do local para avaliação.",
                                          "Aguardando o morador informar horário para acesso à unidade.",
                                          "Pedido de mais detalhes sobre o problema relatado.",
                                          "Aguardando autorização do proprietário."],
    ("em_triagem", "cancelado"): ["Problema na parte privativa: responsabilidade do morador.",
                                  "Já coberto por chamado anterior.", "Síndico não aprovou o orçamento.",
                                  "Garantia da construtora: encaminhado diretamente."],
    ("atribuido", "em_triagem"): ["Fora do escopo do contrato; favor redirecionar.",
                                  "Sem agenda na semana; sugerimos outro fornecedor.",
                                  "Necessita de especialista que não temos na equipe."],
    ("em_execucao", "aguardando_morador"): ["Morador ausente no horário combinado.",
                                           "Sem acesso à unidade; reagendar com o morador.",
                                           "Aguardando morador liberar a área para o serviço."],
    ("em_execucao", "resolvido"): ["Serviço concluído e testado.", "Peça substituída; funcionamento normalizado.",
                                   "Reparo executado; local limpo e liberado.",
                                   "Ajuste realizado; acompanhamos por 30 minutos sem recorrência.",
                                   "Serviço concluído com fotos anexadas ao relatório."],
    ("aguardando_morador", "cancelado"): ["Sem retorno do morador após três tentativas.",
                                         "Morador desistiu da solicitação."],
    ("resolvido", "em_execucao"): ["Morador relatou que o problema voltou a ocorrer.",
                                   "Vistoria do zelador encontrou o serviço incompleto."],
}
COMENTARIO_OPCIONAL = {
    ("em_triagem", "atribuido"): ["Encaminhado ao fornecedor do contrato.", "Prioridade confirmada com o síndico."],
    ("resolvido", "fechado"): ["Morador confirmou a solução.", "Encerrado após confirmação do zelador.",
                               "Encerrado automaticamente após 7 dias sem contestação."],
    ("atribuido", "em_execucao"): ["Técnico a caminho.", "Equipe no local."],
}

DESCRICOES = {
    "Vazamento em área comum": "Vazamento de água {onde}, com poça se formando no piso.",
    "Vazamento vindo de outra unidade": "Mancha de umidade e gotejamento no teto do banheiro, vindo da unidade de cima.",
    "Falta de água": "Sem água nas torneiras desde cedo {onde}; outros moradores relatam o mesmo.",
    "Entupimento de coluna": "Ralo da cozinha voltando água; suspeita de entupimento na coluna.",
    "Bomba d'água com defeito": "Bomba de recalque fazendo barulho e a caixa d'água não enche.",
    "Lâmpada queimada em área comum": "Lâmpadas queimadas {onde}, local fica escuro à noite.",
    "Queda de energia parcial": "Queda de energia parcial {onde}; algumas tomadas e luzes sem funcionar.",
    "Quadro de medição / disjuntor geral": "Disjuntor da unidade desarma no quadro de medição do andar.",
    "Interfone sem funcionar": "Interfone da unidade não toca e a portaria não consegue avisar entregas.",
    "Elevador parado": "Elevador parado {onde}, com a porta não abrindo no térreo.",
    "Ruído ou trepidação": "Elevador trepidando e com ruído forte ao passar pelos andares.",
    "Pessoa presa no elevador": "Pessoa presa no elevador {onde}; portaria acionada.",
    "Portão da garagem com defeito": "Portão da garagem não fecha totalmente e fica voltando.",
    "Cadastro de tag / controle": "Solicita cadastro de nova tag de acesso para veículo da unidade.",
    "Câmera / CFTV sem imagem": "Câmera {onde} sem imagem no monitor da portaria.",
    "Limpeza fora do padrão": "Limpeza {onde} não está sendo feita no padrão combinado.",
    "Coleta de lixo / entulho": "Entulho acumulado {onde} há vários dias.",
    "Dedetização": "Aparecimento de baratas {onde}; solicita dedetização.",
    "Equipamento da academia quebrado": "Esteira da academia parou de funcionar e está com aviso de defeito.",
    "Piscina (limpeza / tratamento)": "Água da piscina turva e com folhas; precisa de tratamento.",
    "Mobiliário danificado": "Cadeiras e mesa {onde} quebradas.",
    "Ocorrência de segurança": "Portão de pedestres encontrado aberto de madrugada; verificar câmeras.",
    "Extintor vencido / sinalização": "Extintores {onde} com carga vencida e placas de sinalização soltas.",
    "Poda de árvore": "Árvore {onde} com galhos encostando na fiação; solicita poda.",
    "Irrigação com defeito": "Sistema de irrigação do jardim vazando e molhando a calçada.",
    "Infiltração em fachada": "Infiltração na parede externa da sala, com bolhas na pintura após a chuva.",
    "Rachadura / trinca": "Trinca aparecendo na parede {onde}, aumentando nas últimas semanas.",
    "Infiltração na garagem": "Infiltração no teto da garagem pingando sobre as vagas.",
    "Barulho fora de horário": "Barulho de festa e música alta após as 22h vindo da unidade.",
    "Animal de estimação": "Cachorro latindo por horas quando os tutores saem; pedem orientação.",
    "Uso indevido de vaga": "Veículo de outra unidade estacionado na vaga da unidade.",
}
LOCAIS = {
    "Hidráulica": ["no hall do {bloco}", "na garagem G1", "na casa de bombas", "no térreo do {bloco}"],
    "Elétrica": ["no hall do {bloco}", "na garagem G2", "na escada do {bloco}", "no corredor do 3º andar do {bloco}"],
    "Elevadores": ["do {bloco} (social)", "do {bloco} (serviço)"],
    "Portaria e acesso": ["da portaria", "da garagem G1", "do portão de pedestres"],
    "Limpeza e conservação": ["na garagem", "no hall do {bloco}", "na lixeira do térreo"],
    "Áreas comuns": ["no salão de festas", "na churrasqueira", "na academia"],
    "Segurança": ["na portaria", "na garagem G2", "no hall do {bloco}"],
    "Jardinagem": ["do jardim frontal", "do jardim dos fundos"],
    "Infiltração e estrutura": ["da garagem", "do hall do {bloco}", "da fachada"],
    "Barulho e convivência": ["no salão de festas"],
}


def _subcats_por_mes(subs: list[Subcategoria]):
    por_cat: dict[str, list[Subcategoria]] = {}
    for s in subs:
        por_cat.setdefault(s.categoria, []).append(s)
    escolhas = {}
    for mes in range(1, 13):
        itens, pesos = [], []
        for cat, lst in por_cat.items():
            w = PESO_CATEGORIA.get(cat, 3) * SAZONAL.get(cat, {}).get(mes, 1.0)
            for s in lst:
                itens.append(s)
                pesos.append(w / len(lst) * (0.6 if s.prioridade == "urgente" and s.sla_horas <= 1 else 1.0))
        escolhas[mes] = Escolha(itens, pesos)
    return escolhas


class Simulador:
    """Percorre a máquina de estados a partir de `aberto`, sempre com transições da tabela."""

    def __init__(self, m: Mundo, rng: random.Random):
        self.m, self.rng = m, rng
        self.atendentes = [u["id"] for u in m.ca["usuarios"] if u["perfil"] == "atendente"]

    def _usuario(self, perfil: str, condo_id: int, prestador: int | None) -> int:
        if perfil == "prestador":
            return self.m.prestador_usuario[prestador]
        if perfil == "gestor":
            return self.m.gestor_do_condo[condo_id]
        return self.rng.choice(self.atendentes)

    def simular(self, sub: Subcategoria, prioridade: str, condo_id: int, t0: datetime,
                aberto_por: int) -> list[dict]:
        rng, m = self.rng, self.m
        T = sub.sla_horas * math.exp(-Z_SLA * SIGMA[prioridade]) * math.exp(rng.gauss(0, SIGMA[prioridade]))
        if rng.random() < P_ENCALHE[prioridade]:
            T = max(T, 24 * min(330.0, rng.lognormvariate(math.log(ENCALHE_MEDIANA_DIAS[prioridade]), 0.9)))
        expediente = prioridade == "baixa"   # o resto tem plantão da administradora/fornecedor
        principal, alternativo = PRESTADOR_DA_CATEGORIA[sub.categoria]
        hist = [{"de": None, "para": "aberto", "usuario_id": aberto_por, "ts": t0, "comentario": None,
                 "prestador": None}]
        estado = {"t": t0, "s": "aberto", "prest": None}

        def passo(para: str, horas: float, perfil: str | None = None, prestador: int | None = None) -> None:
            de = estado["s"]
            perfis = m.transicoes[(de, para)]
            if perfil is None:
                perfil = "gestor" if ("gestor" in perfis and (rng.random() < 0.3 or "atendente" not in perfis)) else perfis[0]
            assert perfil in perfis, (de, para, perfil)
            if prestador is not None:
                estado["prest"] = prestador
            elif (de, para) == ("atribuido", "em_triagem"):
                pass
            t = estado["t"] + timedelta(hours=max(horas, 0.0))
            if expediente:
                if perfil == "prestador":
                    t = proximo_expediente(rng, t, sabado=True, ini=7, fim=19)
                else:
                    t = proximo_expediente(rng, t)
            t = max(t, estado["t"] + timedelta(minutes=rng.randint(1, 4), seconds=rng.randint(0, 59)))
            usuario = self._usuario(perfil, condo_id, estado["prest"])
            if (de, para) in EXIGE_COMENTARIO:
                com = rng.choice(COMENTARIOS[(de, para)])
            elif (de, para) in COMENTARIO_OPCIONAL and rng.random() < 0.25:
                com = rng.choice(COMENTARIO_OPCIONAL[(de, para)])
            else:
                com = None
            if (de, para) == ("atribuido", "em_triagem"):
                estado["prest"] = None      # recusa: a app libera o prestador para reatribuição
            hist.append({"de": de, "para": para, "usuario_id": usuario, "ts": t, "comentario": com,
                         "prestador": estado["prest"]})
            estado["t"], estado["s"] = t, para

        cancela = rng.random() < P_CANCELA
        etapa_cancel = rng.choices(["aberto", "em_triagem", "aguardando_morador"], weights=[35, 35, 30])[0] if cancela else None
        convivio = sub.categoria == "Barulho e convivência"

        if etapa_cancel == "aberto":
            passo("cancelado", rng.uniform(0.2, 20))
            return hist
        passo("em_triagem", T * rng.uniform(0.03, 0.09))
        if etapa_cancel == "em_triagem":
            passo("cancelado", rng.uniform(0.5, 48))
            return hist
        if etapa_cancel == "aguardando_morador" or rng.random() < (0.3 if convivio else 0.05):
            passo("aguardando_morador", T * rng.uniform(0.02, 0.06))
            if etapa_cancel:
                passo("cancelado", rng.uniform(120, 360))
                return hist
            passo("em_triagem", T * rng.uniform(0.05, 0.15))
        passo("atribuido", T * rng.uniform(0.04, 0.12), prestador=principal)
        if rng.random() < 0.05:   # recusa do prestador e reatribuição
            passo("em_triagem", T * rng.uniform(0.02, 0.08), perfil="prestador")
            passo("atribuido", rng.uniform(1, 30), prestador=alternativo)
        passo("em_execucao", T * rng.uniform(0.1, 0.3), perfil="prestador")
        if rng.random() < 0.07:
            passo("aguardando_morador", T * rng.uniform(0.05, 0.15), perfil="prestador")
            passo("em_execucao", T * rng.uniform(0.05, 0.2), perfil="prestador")
        passo("resolvido", T * rng.uniform(0.25, 0.6), perfil="prestador")
        if rng.random() < 0.04:   # reabertura
            passo("em_execucao", rng.lognormvariate(math.log(48), 0.8))
            passo("resolvido", T * rng.uniform(0.2, 0.6), perfil="prestador")
        if rng.random() < P_NUNCA_FECHADO:
            return hist           # ninguém fechou (morador não confirmou)
        passo("fechado", rng.lognormvariate(math.log(30), 1.0))
        return hist


def truncar(hist: list[dict], agora: datetime) -> list[dict]:
    return [h for h in hist if h["ts"] < agora]


def aplicar_campos(ch: dict, hist: list[dict]) -> None:
    """Reproduz o que trg_chamados_before calcularia a cada UPDATE de status."""
    resolvido = fechado = cancelado = None
    for h in hist[1:]:
        if h["para"] == "resolvido":
            resolvido = h["ts"]
        elif h["para"] == "em_execucao" and h["de"] == "resolvido":
            resolvido = None
        if h["para"] == "fechado":
            fechado = h["ts"]
        if h["para"] == "cancelado":
            cancelado = h["ts"]
    ultimo = hist[-1]
    ch["status"] = ultimo["para"]
    ch["prestador_id"] = ultimo["prestador"]
    ch["atualizado_em"] = ultimo["ts"]
    ch["resolvido_em"] = resolvido
    ch["fechado_em"] = fechado
    ch["cancelado_em"] = cancelado


def gerar_chamados(m: Mundo, cal: Calendario) -> None:
    rng = m.p.rng("chamados")
    escolha_sub = _subcats_por_mes(m.subcategorias)
    condos = m.ca["condominios"]
    escolha_condo = Escolha(condos, [c["_n_unid"] for c in condos])
    atendentes = [u for u in m.ca["usuarios"] if u["perfil"] == "atendente"]
    sim = Simulador(m, rng)
    brutos = []
    for k in range(TOTAL_CHAMADOS):
        via_crm = k < VIA_CRM
        if via_crm:
            canal = rng.choices(["whatsapp", "telefone", "email"], weights=[62, 33, 5])[0]
        else:
            canal = rng.choices(["interno", "presencial", "email"], weights=[55, 25, 20])[0]
        t0 = cal.instante(rng)
        sub = escolha_sub[t0.month](rng)
        c = escolha_condo(rng)
        unidades = m.unidades_por_condo[c["id"]]
        u = None
        if sub.exige_unidade or (canal != "interno" and rng.random() < 0.4):
            u = rng.choice(unidades)
        morador = None
        if canal != "interno":
            morador = quem_mora(m, rng, (u or rng.choice(unidades))["id"])
        prioridade = sub.prioridade
        if rng.random() < 0.12:
            i = NIVEIS.index(prioridade) + rng.choice([-1, 1])
            prioridade = NIVEIS[min(3, max(0, i))]
        if canal == "interno" and rng.random() < 0.8:
            aberto_por = m.gestor_do_condo[c["id"]]
        else:
            aberto_por = rng.choice(atendentes)["id"]
        bloco_nome = m.ca["blocos"][u["bloco_id"] - 1]["nome"] if u and u["bloco_id"] else None
        if bloco_nome is None:
            blocos_c = [b for b in m.ca["blocos"] if b["condominio_id"] == c["id"]] if not c["_casa"] else []
            bloco_nome = rng.choice(blocos_c)["nome"] if blocos_c else "condomínio"
        onde = rng.choice(LOCAIS[sub.categoria]).format(bloco=bloco_nome)
        desc = DESCRICOES.get(sub.nome, "Solicitação de manutenção {onde}; verificar no local.").format(onde=onde)
        if u is None:
            local = onde.removeprefix("no ").removeprefix("na ").removeprefix("da ").removeprefix("do ").removeprefix("de ")
            local = local[:1].upper() + local[1:]
        else:
            local = None
        brutos.append({"_t0": t0, "_sub": sub, "_via_crm": via_crm, "condominio_id": c["id"],
                       "unidade_id": u["id"] if u else None, "morador_id": morador,
                       "subcategoria_id": sub.id, "local_descricao": local, "descricao": desc,
                       "prioridade": prioridade, "canal_origem": canal, "aberto_por": aberto_por})

    brutos.sort(key=lambda r: r["_t0"])
    seq_ano: dict[int, int] = {}
    for i, ch in enumerate(brutos, start=1):
        t0 = ch["_t0"]
        n = seq_ano.get(t0.year, 0) + 1
        seq_ano[t0.year] = n
        sub = ch["_sub"]
        hist = truncar(sim.simular(sub, ch["prioridade"], ch["condominio_id"], t0, ch["aberto_por"]), m.p.agora)
        ch.update({"id": i, "protocolo": f"CH-{t0.year}-{n:06d}", "status": "aberto", "prestador_id": None,
                   "prazo_sla": t0 + timedelta(hours=sub.sla_horas), "criado_em": t0})
        aplicar_campos(ch, hist)
        ch["_hist"] = hist
        m.ca["chamados"].append(ch)
        for h in hist:
            m.ca["chamado_historico"].append({
                "chamado_id": i, "status_anterior": h["de"], "status_novo": h["para"],
                "usuario_id": h["usuario_id"], "comentario": h["comentario"], "criado_em": h["ts"]})
    # bigserial: ids do histórico em ordem cronológica global
    m.ca["chamado_historico"].sort(key=lambda h: (h["criado_em"], h["chamado_id"]))
    for i, h in enumerate(m.ca["chamado_historico"], start=1):
        h["id"] = i
