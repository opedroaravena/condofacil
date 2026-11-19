"""CRM: atendentes, cópia de moradores (com divergências), canais e ~20 mil interações.

As interações "dirigidas" nascem das ações do CondoAdmin (2ª via, chamado, reserva) e
apontam para o protocolo real (SV-/CH-/RS-) do mesmo morador, no mesmo instante. O
restante é preenchido até bater a distribuição de motivos do seed/README.md.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from . import br, nomes
from .cadastro import descricao_unidade, quem_mora
from .modelo import Mundo
from .util import (TZ, Calendario, Escolha, instante_no_dia, maiores_restos, uuid5, uuid_rng)

TOTAL_INTERACOES = 20000
P_NAO_IDENTIFICADO = 0.03
INICIO_CRM = datetime(2022, 3, 14, 9, 0, tzinfo=TZ)

PCT_MOTIVOS = {"SEGUNDA_VIA_BOLETO": 32, "STATUS_CHAMADO": 15, "ABRIR_CHAMADO": 13, "DUVIDA_COBRANCA": 10,
               "RESERVA_ESPACO": 9, "ATUALIZAR_CADASTRO": 6, "CANCELAR_RESERVA": 4,
               "ACORDO_INADIMPLENCIA": 4, "INFORMACOES_GERAIS": 5, "OUTROS": 2}
# como os não identificados (3%) se distribuem entre os motivos
NAO_IDENT_MOTIVOS = {"INFORMACOES_GERAIS": 34, "SEGUNDA_VIA_BOLETO": 24, "OUTROS": 14, "DUVIDA_COBRANCA": 10,
                     "RESERVA_ESPACO": 9, "ABRIR_CHAMADO": 6, "ATUALIZAR_CADASTRO": 3}
CANAIS = (["whatsapp", "telefone", "email"], [62, 33, 5])
PESO_ATENDENTE = [1.2, 1.15, 1.05, 1.0, 1.0, 0.9, 0.85, 0.7]


def _mes_ano(d: date) -> str:
    return f"{d.month:02d}/{d.year}"


class Atendimento:
    def __init__(self, m: Mundo, cal: Calendario, motivos: dict[str, tuple[int, str]]):
        self.m, self.cal, self.motivos = m, cal, motivos
        self.p = m.p
        self.rng = m.p.rng("atendimento")
        self.at_login = [f"atendente{k}" for k in range(1, 9)]
        self.esc_atendente = Escolha(self.at_login, PESO_ATENDENTE)
        self.brutas: list[dict] = []
        self.crm_morador_id: dict[int, str] = {}
        self.fones_crm_extra: dict[int, tuple[str, datetime]] = {}   # morador -> número só no CRM
        self.conhecidos: set[str] = {t["numero"] for t in m.ca["morador_telefones"]}
        self.moradores_ativos = [mid for mid in m.morador if m.unidades_do_morador.get(mid)]
        self.email_crm: dict[int, tuple[str, datetime]] = {}

    # ------------------------------------------------------------------ atendentes
    def atendentes(self) -> None:
        m, rng = self.m, self.p.rng("crm_atendentes")
        criado = self.p.inicio - timedelta(days=150)
        for login in self.at_login:
            u = m.usuario_por_login[login]
            m.crm["atendentes"].append({"id": uuid5(f"crm.atendente:{login}"), "login": login, "nome": u["nome"],
                                        "email": u["email"], "senha_hash": None, "papel": "atendente",
                                        "ativo": True, "tentativas_falhas": 0, "bloqueado_ate": None,
                                        "criado_em": criado})
        nome, _ = nomes.nome_completo(rng, True)
        m.crm["atendentes"].append({"id": uuid5("crm.atendente:supervisor1"), "login": "supervisor1", "nome": nome,
                                    "email": br.email_corporativo(nome, "condofacil.com.br",
                                                                  {u["email"] for u in m.ca["usuarios"]}),
                                    "senha_hash": None, "papel": "supervisor", "ativo": True,
                                    "tentativas_falhas": 0, "bloqueado_ate": None, "criado_em": criado})
        self.atendente_id = {a["login"]: a["id"] for a in m.crm["atendentes"]}
        self.atendente_nome = {a["login"]: a["nome"] for a in m.crm["atendentes"]}

    # ------------------------------------------------------------------ contato
    def _canal(self, morador_id: int | None, canal: str | None, quando: datetime) -> tuple[str, str]:
        rng, m = self.rng, self.m
        canal = canal or rng.choices(*CANAIS)[0]
        if morador_id is None:
            if canal == "email":
                return canal, f"{rng.choice(['contato', 'financeiro', 'familia', 'adm'])}{rng.randint(1, 999)}@{rng.choice(['gmail.com', 'hotmail.com', 'outlook.com'])}"
            while True:
                t = br.gerar_celular(rng, rng.choice(["11", "11", "11", "13", "19", "21", "31"]))
                if t not in self.conhecidos:
                    return canal, t
        mo = m.morador[morador_id]
        fones = m.telefones[morador_id]
        extra = self.fones_crm_extra.get(morador_id)
        if canal == "email":
            novo = self.email_crm.get(morador_id)
            email = novo[0] if novo and novo[1] <= quando else mo["email"]
            if email:
                return canal, email.lower()
            canal = "whatsapp"
        if extra and extra[1] <= quando and rng.random() < 0.75:
            return ("whatsapp" if canal == "whatsapp" else "telefone"), extra[0]
        if canal == "whatsapp":
            wa = [f["numero"] for f in fones if f["whatsapp"]]
            if wa:
                return canal, wa[0] if rng.random() < 0.85 else rng.choice(wa)
            canal = "telefone"
        if fones:
            return "telefone", fones[0]["numero"] if rng.random() < 0.8 else rng.choice(fones)["numero"]
        if mo["email"]:
            return "email", mo["email"]
        return "telefone", br.gerar_celular(rng, mo["_ddd"])   # contato por um número não cadastrado

    def _duracao(self, canal: str, resultado: str) -> float:
        rng = self.rng
        if resultado == "abandonado":
            return rng.uniform(15, 120) if canal == "telefone" else rng.uniform(60, 1800)
        if resultado == "sem_retorno":
            return rng.uniform(20, 70)
        med, sig = {"telefone": (260, 0.55), "whatsapp": (600, 0.85), "email": (900, 0.7)}[canal]
        return min(4 * 3600, max(40, rng.lognormvariate(math.log(med), sig)))

    def _nova(self, motivo: str, inicio: datetime, morador_id: int | None, *, atendente: str | None = None,
              resultado: str = "resolvido", ref: str | None = None, canal: str | None = None,
              direcao: str = "entrada", resumo: str = "", acao: datetime | None = None,
              contato: str | None = None) -> dict:
        rng = self.rng
        if contato is None:
            canal, contato = self._canal(morador_id, canal, acao or inicio)
        dur = self._duracao(canal, resultado)
        if acao is not None:
            # a ação no CondoAdmin acontece dentro da janela da interação
            antes = dur * rng.uniform(0.35, 0.8)
            inicio = acao - timedelta(seconds=antes)
        fim = inicio + timedelta(seconds=dur)
        if fim >= self.p.agora:
            fim = max(acao or inicio, self.p.agora - timedelta(seconds=rng.randint(60, 3600)))
            inicio = min(inicio, fim - timedelta(seconds=30))
        if atendente is None:
            atendente = "supervisor1" if rng.random() < 0.025 else self.esc_atendente(rng)
        if resultado == "encaminhado":
            assert ref is not None
        origem = "web"
        if canal == "whatsapp" and rng.random() < 0.13:
            origem = "api"
        elif inicio - self.p.inicio < timedelta(days=10) and rng.random() < 0.4:
            origem = "importacao"
        it = {"motivo": motivo, "morador_ref": morador_id, "canal": canal, "contato_valor": contato,
              "direcao": direcao, "resumo": resumo, "atendente": atendente, "resultado": resultado,
              "referencia_externa": ref, "iniciado_em": inicio.replace(microsecond=0),
              "finalizado_em": fim.replace(microsecond=0), "origem": origem}
        self.brutas.append(it)
        return it

    # ------------------------------------------------------------------ divergências
    def divergencias(self) -> None:
        """~3% dos moradores com cadastro diferente entre CRM e CondoAdmin."""
        m, rng = self.m, self.p.rng("divergencias")
        self.defasados: dict[int, datetime] = {}
        candidatos = [mo["id"] for mo in m.ca["moradores"] if m.unidades_do_morador.get(mo["id"])]
        escolhidos = sorted(rng.sample(candidatos, round(len(m.ca["moradores"]) * 0.03)))
        emails_usados = {mo["email"] for mo in m.ca["moradores"] if mo["email"]}
        self.atualizacoes: list[dict] = []
        for mid in escolhidos:
            mo = m.morador[mid]
            tipo = rng.choices(["fone_crm", "email_crm", "defasado"], weights=[60, 25, 15])[0]
            t = self.cal.instante(rng)
            if tipo == "fone_crm":
                while True:
                    novo = br.gerar_celular(rng, mo["_ddd"])
                    if novo not in self.conhecidos:
                        break
                self.conhecidos.add(novo)
                self.fones_crm_extra[mid] = (novo, t)
                self.atualizacoes.append({"mid": mid, "t": t, "tipo": tipo, "valor": novo})
            elif tipo == "email_crm":
                novo = br.email_de_nome(rng, mo["nome"], None, emails_usados)
                self.email_crm[mid] = (novo, t)
                self.atualizacoes.append({"mid": mid, "t": t, "tipo": tipo, "valor": novo})
            else:
                # CondoAdmin recebeu telefone novo e o CRM ainda não sincronizou
                while True:
                    novo = br.gerar_celular(rng, mo["_ddd"])
                    if novo not in self.conhecidos:
                        break
                self.conhecidos.add(novo)
                tel = {"id": len(m.ca["morador_telefones"]) + 1, "morador_id": mid, "numero": novo,
                       "tipo": "celular", "whatsapp": True, "principal": False}
                m.ca["morador_telefones"].append(tel)
                m.telefones[mid].append(tel)
                quando = self.p.agora - timedelta(days=rng.randint(1, 20), hours=rng.randint(0, 10))
                mo["atualizado_em"] = quando
                self.defasados[mid] = quando

    # ------------------------------------------------------------------ interações dirigidas
    def via_chamados(self) -> None:
        for ch in self.m.ca["chamados"]:
            if not ch["_via_crm"]:
                continue
            login = self.m.ca["usuarios"][ch["aberto_por"] - 1]["login"]
            sub = ch["_sub"]
            self._nova("ABRIR_CHAMADO", ch["criado_em"], ch["morador_id"], atendente=login, resultado="encaminhado",
                       ref=ch["protocolo"], canal=ch["canal_origem"], acao=ch["criado_em"],
                       resumo=f"Morador relatou: {sub.nome.lower()}. Aberto chamado {ch['protocolo']} "
                              f"({ch['prioridade']}) e encaminhado à manutenção.")

    def via_segunda_via(self, alvo: int) -> None:
        m, rng = self.m, self.rng
        pedidos = list(m.pedidos_2via)
        # se houver mais pedidos do que a cota do motivo comporta, descarta alguns (nunca os de atraso pago)
        limite = alvo - 300
        if len(pedidos) > limite:
            descartaveis = [i for i, pd in enumerate(pedidos) if pd["tipo"] in ("em_dia", "antecipada")]
            fora = set(rng.sample(descartaveis, min(len(descartaveis), len(pedidos) - limite)))
            pedidos = [pd for i, pd in enumerate(pedidos) if i not in fora]
        emissoes = []
        for pd in pedidos:
            b = pd["boleto"]
            u = b["_unidade"]
            mid = m.resp_fin[u["id"]] if rng.random() < 0.85 else quem_mora(m, rng, u["id"])
            presencial = rng.random() < 0.03
            ini = instante_no_dia(rng, pd["dia"])
            emitido = ini + timedelta(seconds=rng.randint(50, 240))
            if presencial:
                login, canal = rng.choice(self.at_login), "presencial"
            else:
                login = self.esc_atendente(rng)
                canal = None
            emissoes.append({"pedido": pd, "emitido_em": emitido, "login": login, "canal": canal,
                             "morador": mid, "presencial": presencial})
        emissoes.sort(key=lambda e: e["emitido_em"])
        seq: dict[int, int] = {}
        for i, e in enumerate(emissoes, start=1):
            pd, b = e["pedido"], e["pedido"]["boleto"]
            ano = e["emitido_em"].year
            seq[ano] = seq.get(ano, 0) + 1
            protocolo = f"SV-{ano}-{seq[ano]:06d}"
            if e["presencial"]:
                canal = "presencial"
            else:
                it = self._nova("SEGUNDA_VIA_BOLETO", e["emitido_em"], e["morador"], atendente=e["login"],
                                resultado="resolvido", ref=protocolo, acao=e["emitido_em"],
                                resumo=self._resumo_2via(pd, protocolo))
                canal = it["canal"]
            venc_novo = pd["vencimento_novo"]
            expira = max(e["emitido_em"] + timedelta(days=7),
                         datetime.combine(venc_novo + timedelta(days=1), time(23, 59, 59), TZ))
            if expira < self.p.agora:
                downloads = rng.choices([0, 1, 2, 3], weights=[8, 62, 22, 8])[0]
            else:
                downloads = rng.choices([0, 1, 2], weights=[35, 50, 15])[0]
            m.ca["boleto_emissoes"].append({
                "id": i, "protocolo": protocolo, "boleto_id": b["id"],
                "usuario_id": m.usuario_por_login[e["login"]]["id"], "canal": canal,
                "vencimento_novo": venc_novo, "valor_atualizado": pd["valor_atualizado"], "multa": pd["multa"],
                "juros": pd["juros"], "dias_atraso": pd["dias_atraso"], "token_link": uuid_rng(rng),
                "link_expira_em": expira, "downloads": downloads, "emitido_em": e["emitido_em"]})

    def _resumo_2via(self, pd: dict, protocolo: str) -> str:
        b = pd["boleto"]
        comp = _mes_ano(b["competencia"])
        if pd["dias_atraso"]:
            return (f"2ª via do boleto de {comp} com vencimento em {pd['vencimento_novo']:%d/%m/%Y}, "
                    f"{pd['dias_atraso']} dias de atraso (multa e juros). Link enviado ({protocolo}).")
        return f"Morador não recebeu o boleto de {comp}. Enviada 2ª via sem encargos ({protocolo})."

    def via_reservas(self) -> None:
        for ir in self.m.interacoes_reserva:
            r = ir.get("reserva")
            ctx = ir["contexto"]
            data = f"{ir['data']:%d/%m}"
            if ctx in ("reservada", "outro_horario", "promovida"):
                resumo = {"reservada": f"Reserva de {ir['espaco'].lower()} para {data} confirmada ({r['protocolo']}).",
                          "outro_horario": f"Horário pedido ocupado; reservado {ir['espaco'].lower()} em {data} "
                                           f"das {r['inicio']:%H:%M} às {r['fim']:%H:%M} ({r['protocolo']}).",
                          "promovida": f"Contato com morador da lista de espera: vaga liberada em {data}, "
                                       f"reserva feita ({r['protocolo']})."}[ctx]
                self._nova("RESERVA_ESPACO", r["criado_em"], ir["morador_id"], atendente=ir["atendente"],
                           ref=r["protocolo"], acao=r["criado_em"], direcao=ir.get("direcao", "entrada"),
                           resumo=resumo)
            elif ctx == "cancelada":
                self._nova("CANCELAR_RESERVA", r["cancelado_em"], ir["morador_id"], atendente=ir["atendente"],
                           ref=r["protocolo"], acao=r["cancelado_em"],
                           resumo=f"Cancelada a reserva {r['protocolo']} de {data}. Motivo: {r['motivo_cancelamento']}")
            else:
                resumo = {"lista_espera": f"{ir['espaco']} já reservado em {data}; morador incluído na lista de espera.",
                          "indisponivel": f"{ir['espaco']} indisponível em {data}; morador vai escolher outra data.",
                          "inadimplente": "Reserva não permitida: unidade com débitos em aberto. Orientado sobre acordo.",
                          "limite": f"Unidade já atingiu o limite mensal de reservas de {ir['espaco'].lower()}."}[ctx]
                self._nova("RESERVA_ESPACO", ir["ts"], ir["morador_id"], atendente=ir["atendente"],
                           resultado=ir["resultado"], acao=ir["ts"], resumo=resumo)

    def via_cadastro(self) -> None:
        for a in self.atualizacoes:
            if a["tipo"] == "fone_crm":
                txt = "Morador informou novo celular/WhatsApp; atualizado no CRM."
                contato = a["valor"]
                canal = "whatsapp"
            else:
                txt = "Morador informou novo e-mail para contato; atualizado no CRM."
                canal, contato = None, None
            it = self._nova("ATUALIZAR_CADASTRO", a["t"], a["mid"], resumo=txt, canal=canal, contato=contato)
            a["interacao"] = it

    # ------------------------------------------------------------------ preenchimento
    def preencher(self, alvos: dict[str, int]) -> None:
        m, rng, cal = self.m, self.rng, self.cal
        feitas = defaultdict(int)
        for it in self.brutas:
            feitas[it["motivo"]] += 1
        faltam = {k: alvos[k] - feitas[k] for k in alvos}
        for k, v in faltam.items():
            if v < 0:
                raise RuntimeError(f"motivo {k}: {feitas[k]} interações dirigidas excedem a cota {alvos[k]}")
        # não identificados
        n_ni = round(TOTAL_INTERACOES * P_NAO_IDENTIFICADO)
        cota_ni = maiores_restos(n_ni, NAO_IDENT_MOTIVOS)
        for mot, n in cota_ni.items():
            n = min(n, faltam[mot])
            faltam[mot] -= n
            for _ in range(n):
                self._nao_identificado(mot)

        resp = [(uid, mid) for uid, mid in m.resp_fin.items()]
        chamados_com_morador = [c for c in m.ca["chamados"] if c["morador_id"]]
        pesos_ch = [1 + math.log1p(((c["fechado_em"] or c["cancelado_em"] or self.p.agora) - c["criado_em"]).total_seconds() / 86400)
                    for c in chamados_com_morador]
        esc_chamado = Escolha(chamados_com_morador, pesos_ch)
        reservas_ativas = [r for r in m.ca["reservas"]]
        moradores_ativos = self.moradores_ativos
        cronicas = sorted(m.cronicas)

        for mot, n in faltam.items():
            for _ in range(n):
                getattr(self, f"_g_{mot.lower()}")(rng, cal, resp, esc_chamado, reservas_ativas,
                                                    moradores_ativos, cronicas)

    def _nao_identificado(self, mot: str) -> None:
        rng = self.rng
        res = rng.choices(["resolvido", "pendente", "abandonado"], weights=[55, 30, 15])[0]
        txt = {"INFORMACOES_GERAIS": "Contato de número não cadastrado pedindo informações sobre a administradora.",
               "SEGUNDA_VIA_BOLETO": "Pediu 2ª via, mas o número não está cadastrado; solicitado CPF do titular.",
               "OUTROS": "Contato não identificado (corretor/fornecedor); orientado a usar o canal correto.",
               "DUVIDA_COBRANCA": "Dúvida sobre cobrança de número não cadastrado; pedido para confirmar a unidade.",
               "RESERVA_ESPACO": "Pergunta sobre reserva do salão de número não cadastrado; sem identificação.",
               "ABRIR_CHAMADO": "Relato de problema sem identificação do morador; pedido para confirmar a unidade.",
               "ATUALIZAR_CADASTRO": "Pessoa diz ser nova moradora; orientada a enviar documentos ao síndico."}[mot]
        if res == "pendente":
            txt += " Aguardando retorno."
        self._nova(mot, self.cal.instante(rng), None, resultado=res, resumo=txt)

    def _resultado_generico(self, rng, canal_hint=None) -> str:
        return rng.choices(["resolvido", "pendente", "abandonado"], weights=[86, 9, 5])[0]

    def _g_segunda_via_boleto(self, rng, cal, resp, *a) -> None:
        uid, mid = rng.choice(resp)
        b = rng.choice(self.m.boletos_por_unidade[uid])
        t = cal.instante_perto(rng, b["vencimento"], 3, -1) or cal.instante(rng)
        res = rng.choices(["abandonado", "pendente", "sem_retorno"], weights=[55, 35, 10])[0]
        txt = {"abandonado": "Morador pediu 2ª via e saiu da conversa antes de confirmar os dados.",
               "pendente": f"2ª via de {_mes_ano(b['competencia'])}: aguardando confirmação do e-mail do titular.",
               "sem_retorno": "Retorno ao morador para envio da 2ª via; ligação não atendida."}[res]
        self._nova("SEGUNDA_VIA_BOLETO", t, mid, resultado=res, resumo=txt,
                   direcao="saida" if res == "sem_retorno" else "entrada")

    def _g_status_chamado(self, rng, cal, resp, esc_chamado, *a) -> None:
        for _ in range(40):
            c = esc_chamado(rng)
            fim = min(self.p.agora - timedelta(hours=1),
                      (c["fechado_em"] or c["cancelado_em"] or self.p.agora) + timedelta(days=2))
            ini = c["criado_em"] + timedelta(hours=4)
            if fim > ini:
                break
        else:
            return self._g_informacoes_gerais(rng, cal)
        t = cal.instante_entre(rng, ini, fim)
        if t is None:
            return self._g_informacoes_gerais(rng, cal)
        status = _status_em(c, t)
        saida = rng.random() < 0.15
        res = rng.choices(["resolvido", "encaminhado", "pendente"], weights=[82, 12, 6])[0]
        txt = (f"{'Retorno ao morador' if saida else 'Morador consultou'} sobre o chamado {c['protocolo']}: "
               f"status {status.replace('_', ' ')}.")
        if res == "encaminhado":
            txt += " Cobrança de prazo encaminhada ao gestor."
        mid = c["morador_id"]
        if rng.random() < 0.15 and c["unidade_id"] and len(self.m.residentes[c["unidade_id"]]) > 1:
            mid = rng.choice(self.m.residentes[c["unidade_id"]])[0]
        self._nova("STATUS_CHAMADO", t, mid, resultado=res, ref=c["protocolo"], resumo=txt,
                   direcao="saida" if saida else "entrada")

    def _g_abrir_chamado(self, rng, cal, resp, *a) -> None:
        uid, mid = rng.choice(resp)
        res = rng.choices(["pendente", "abandonado", "resolvido"], weights=[45, 30, 25])[0]
        txt = {"pendente": "Morador vai enviar fotos do problema antes da abertura do chamado.",
               "abandonado": "Morador começou a relatar um problema e não respondeu mais.",
               "resolvido": "Problema na parte privativa da unidade; orientado a contratar profissional."}[res]
        self._nova("ABRIR_CHAMADO", cal.instante(rng), mid, resultado=res, resumo=txt)

    def _g_duvida_cobranca(self, rng, cal, resp, *a) -> None:
        uid, mid = rng.choice(resp)
        b = rng.choice(self.m.boletos_por_unidade[uid])
        t = cal.instante_perto(rng, b["vencimento"], 4, -1) or cal.instante(rng)
        assunto = rng.choice(["valor do rateio extra", "consumo de água", "fundo de reserva",
                              "diferença de valor em relação ao mês anterior", "multa e juros do mês passado",
                              "data de vencimento", "pagamento em duplicidade"])
        res = self._resultado_generico(rng)
        self._nova("DUVIDA_COBRANCA", t, mid, resultado=res,
                   resumo=f"Dúvida sobre {assunto} no boleto de {_mes_ano(b['competencia'])}. "
                          + ("Explicado ao morador." if res == "resolvido" else "Em análise pelo financeiro."))

    def _g_acordo_inadimplencia(self, rng, cal, resp, esc, reservas, moradores, cronicas) -> None:
        m = self.m
        if cronicas and rng.random() < 0.72:
            uid = rng.choice(cronicas)
            mid = m.resp_fin[uid]
            acordo = m.acordos.get(uid)
            saida = rng.random() < 0.4
            if acordo and rng.random() < 0.35 and acordo < self.p.data_ref:
                t = instante_no_dia(rng, acordo)
                res, txt, saida = "resolvido", "Acordo formalizado para os boletos em atraso; parcelamento enviado.", False
            elif saida:
                t = cal.instante(rng)
                res = rng.choices(["sem_retorno", "pendente", "resolvido"], weights=[55, 30, 15])[0]
                txt = {"sem_retorno": "Contato de cobrança: morador não atendeu.",
                       "pendente": "Contato de cobrança: morador pediu proposta de parcelamento.",
                       "resolvido": "Contato de cobrança: morador prometeu pagamento até o fim do mês."}[res]
            else:
                t = cal.instante(rng)
                res = rng.choices(["pendente", "resolvido"], weights=[60, 40])[0]
                txt = "Morador pediu simulação de acordo dos débitos em aberto." if res == "pendente" else \
                      "Explicadas as condições de parcelamento da convenção."
            self._nova("ACORDO_INADIMPLENCIA", t, mid, resultado=res, resumo=txt, direcao="saida" if saida else "entrada",
                       atendente="supervisor1" if rng.random() < 0.15 else None)
        else:
            uid, mid = rng.choice(resp)
            b = rng.choice(m.boletos_por_unidade[uid])
            t = cal.instante_perto(rng, b["vencimento"], 10, 12) or cal.instante(rng)
            self._nova("ACORDO_INADIMPLENCIA", t, mid, resultado=rng.choice(["resolvido", "pendente"]),
                       resumo=f"Morador perguntou sobre parcelar o boleto de {_mes_ano(b['competencia'])} em atraso.")

    def _g_reserva_espaco(self, rng, cal, resp, esc, reservas, moradores, *a) -> None:
        mid = rng.choice(moradores)
        txt = rng.choice(["Dúvida sobre regras do salão de festas (horário e limpeza).",
                          "Consultou disponibilidade da churrasqueira para o próximo mês.",
                          "Perguntou o valor da taxa de reserva e a forma de pagamento.",
                          "Dúvida sobre número máximo de convidados e lista na portaria."])
        self._nova("RESERVA_ESPACO", cal.instante(rng), mid, resultado="resolvido", resumo=txt)

    def _g_cancelar_reserva(self, rng, cal, resp, esc, reservas, *a) -> None:
        for _ in range(10):
            r = rng.choice(reservas)
            ini = r["criado_em"] + timedelta(hours=2)
            fim = min(self.p.agora - timedelta(hours=1), datetime.combine(r["data"], r["inicio"], TZ),
                      r["cancelado_em"] or self.p.agora)
            if fim > ini:
                break
        else:
            return self._g_informacoes_gerais(rng, cal)
        t = cal.instante_entre(rng, ini, fim)
        if t is None:
            return self._g_informacoes_gerais(rng, cal)
        txt = rng.choice([f"Pedido de troca de horário da reserva {r['protocolo']}; horário mantido por falta de vaga.",
                          f"Alteração da lista de convidados da reserva {r['protocolo']}.",
                          f"Pedido de cancelamento da reserva {r['protocolo']} fora do prazo; orientado sobre a regra.",
                          f"Morador confirmou que mantém a reserva {r['protocolo']}."])
        self._nova("CANCELAR_RESERVA", t, r["morador_id"], resultado="resolvido", ref=r["protocolo"], resumo=txt)

    def _g_atualizar_cadastro(self, rng, cal, resp, esc, reservas, moradores, *a) -> None:
        txt = rng.choice(["Atualização de e-mail solicitada; encaminhada ao CondoAdmin pelo gestor.",
                          "Inclusão de dependente no cadastro; documentos enviados ao síndico.",
                          "Morador conferiu os dados cadastrais; nada a alterar.",
                          "Troca de responsável financeiro: orientado sobre o envio do contrato."])
        self._nova("ATUALIZAR_CADASTRO", cal.instante(rng), rng.choice(moradores),
                   resultado=rng.choices(["resolvido", "pendente"], weights=[80, 20])[0], resumo=txt)

    def _g_informacoes_gerais(self, rng, cal, *a) -> None:
        moradores = self.moradores_ativos
        txt = rng.choice(["Horário de funcionamento da administração.", "Regras de mudança (dias e horários).",
                          "Data da próxima assembleia e pauta.", "Como cadastrar visitante recorrente na portaria.",
                          "Regulamento de obras na unidade.", "Uso da academia e horários."])
        self._nova("INFORMACOES_GERAIS", cal.instante(rng), rng.choice(moradores), resumo=f"Informação: {txt}")

    def _g_outros(self, rng, cal, resp, esc, reservas, moradores, *a) -> None:
        txt = rng.choice(["Elogio ao porteiro do turno da noite.", "Achados e perdidos: chave encontrada no hall.",
                          "Reclamação sobre entrega de encomendas.", "Sugestão para a próxima assembleia."])
        self._nova("OUTROS", cal.instante(rng), rng.choice(moradores),
                   resultado=rng.choices(["resolvido", "pendente"], weights=[85, 15])[0], resumo=txt)

    # ------------------------------------------------------------------ CRM: moradores e canais
    def moradores_crm(self) -> None:
        m, rng = self.m, self.p.rng("crm_moradores")
        vinc_ativos = defaultdict(list)
        for v in m.ca["vinculos"]:
            if v["fim"] is None:
                vinc_ativos[v["morador_id"]].append(v)
        for mo in m.ca["moradores"]:
            mid = mo["id"]
            cid = uuid5(f"crm.morador:{mo['cpf']}")
            self.crm_morador_id[mid] = cid
            resumo = []
            for v in vinc_ativos[mid]:
                u = m.unidade[v["unidade_id"]]
                resumo.append({"unidade_id": u["id"], "condominio_codigo": u["_condo"]["codigo"],
                               "descricao": descricao_unidade(m, u), "vinculo": v["tipo"]})
            criado = max(INICIO_CRM, mo["criado_em"]) + timedelta(seconds=rng.randint(2, 50))
            sinc = mo["atualizado_em"] + timedelta(seconds=rng.randint(1, 20))
            if mid in self.defasados:
                sinc = self.defasados[mid] - timedelta(days=rng.randint(3, 40))
            sinc = max(sinc, criado)
            email = self.email_crm[mid][0] if mid in self.email_crm else mo["email"]
            m.crm["moradores"].append({"id": cid, "ref_condoadmin": mid, "nome": mo["nome"], "cpf": mo["cpf"],
                                       "email": email, "unidades_resumo": resumo, "sincronizado_em": sinc,
                                       "criado_em": criado, "atualizado_em": max(sinc, criado), "_mo": mo})
            for t in m.telefones[mid]:
                if mid in self.defasados and t["numero"] == m.telefones[mid][-1]["numero"]:
                    continue  # ainda não chegou no CRM
                tipo = "whatsapp" if t["whatsapp"] else "telefone"
                m.crm["canais_contato"].append({"id": uuid5(f"crm.canal:{cid}:{tipo}:{t['numero']}"), "morador_id": cid,
                                                "tipo": tipo, "valor": t["numero"], "principal": t["principal"],
                                                "verificado": False, "origem": "condoadmin", "criado_em": criado})
            if mo["email"]:
                m.crm["canais_contato"].append({"id": uuid5(f"crm.canal:{cid}:email:{mo['email'].lower()}"),
                                                "morador_id": cid, "tipo": "email", "valor": mo["email"].lower(),
                                                "principal": False, "verificado": False, "origem": "condoadmin",
                                                "criado_em": criado})
        for a in self.atualizacoes:
            cid = self.crm_morador_id[a["mid"]]
            quando = a["interacao"]["finalizado_em"]
            tipo = "whatsapp" if a["tipo"] == "fone_crm" else "email"
            m.crm["canais_contato"].append({"id": uuid5(f"crm.canal:{cid}:{tipo}:{a['valor']}"), "morador_id": cid,
                                            "tipo": tipo, "valor": a["valor"].lower(), "principal": False,
                                            "verificado": True, "origem": "atendimento", "criado_em": quando})
            crm_mo = m.crm["moradores"][a["mid"] - 1]
            crm_mo["atualizado_em"] = max(crm_mo["atualizado_em"], quando)

    # ------------------------------------------------------------------ finalização
    def finalizar(self) -> None:
        m = self.m
        self.brutas.sort(key=lambda it: (it["iniciado_em"], it["contato_valor"]))
        seq: dict[int, int] = {}
        for it in self.brutas:
            ano = it["iniciado_em"].year
            seq[ano] = seq.get(ano, 0) + 1
            protocolo = f"AT-{ano}-{seq[ano]:07d}"
            motivo_id, _grupo = self.motivos[it["motivo"]]
            mid = it["morador_ref"]
            m.crm["interacoes"].append({
                "id": uuid5(f"crm.interacao:{protocolo}:{it['iniciado_em'].isoformat()}"), "protocolo": protocolo,
                "morador_id": self.crm_morador_id[mid] if mid else None, "canal": it["canal"],
                "contato_valor": it["contato_valor"], "direcao": it["direcao"], "motivo_id": motivo_id,
                "resumo": it["resumo"], "atendente_id": self.atendente_id[it["atendente"]],
                "resultado": it["resultado"], "referencia_externa": it["referencia_externa"],
                "iniciado_em": it["iniciado_em"], "finalizado_em": it["finalizado_em"], "origem": it["origem"],
                "criado_em": it["finalizado_em"] + timedelta(seconds=1), "_motivo": it["motivo"]})


def _status_em(c: dict, t: datetime) -> str:
    s = "aberto"
    for h in c["_hist"]:
        if h["ts"] <= t:
            s = h["para"]
    return s


def gerar_atendimento(m: Mundo, cal: Calendario, motivos: dict[str, tuple[int, str]]) -> None:
    a = Atendimento(m, cal, motivos)
    a.atendentes()
    a.divergencias()
    alvos = maiores_restos(TOTAL_INTERACOES, PCT_MOTIVOS)
    a.via_chamados()
    a.via_segunda_via(alvos["SEGUNDA_VIA_BOLETO"])
    a.via_reservas()
    a.via_cadastro()
    a.preencher(alvos)
    a.moradores_crm()
    a.finalizar()
