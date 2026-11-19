"""Cadastro: condomínios, blocos, unidades, moradores, vínculos, prestadores, usuários e espaços."""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from . import br, geografia, nomes
from .febraban import modulo10, modulo11_conta_bradesco
from .modelo import Mundo
from .util import TZ, dinheiro

TOTAL_UNIDADES = 3000


def _data_aleatoria(rng, a: date, b: date) -> date:
    return a + timedelta(days=rng.randint(0, max(0, (b - a).days)))


def _ts(rng, d: date, h0: int = 8, h1: int = 18) -> datetime:
    return datetime.combine(d, time(rng.randint(h0, h1 - 1), rng.randint(0, 59), rng.randint(0, 59)), TZ)


# --------------------------------------------------------------------------- condomínios
def gerar_condominios(m: Mundo) -> None:
    rng = m.p.rng("condominios")
    cidades = list(geografia.DISTRIBUICAO)
    rng.shuffle(cidades)
    nomes_c = list(geografia.NOMES_CONDOMINIO)
    rng.shuffle(nomes_c)
    ruas_usadas: dict[str, int] = {}
    inicio_hist = m.p.inicio.date()
    datas = sorted(_data_aleatoria(rng, date(2014, 3, 1), inicio_hist - timedelta(days=90)) for _ in cidades)
    cnpjs: set[str] = set()

    # tamanhos: log-normal em torno de 65 unidades, ajustados para somar ~3.000 (24–200)
    tamanhos = [rng.lognormvariate(math.log(65), 0.6) for _ in cidades]
    for _ in range(8):
        f = TOTAL_UNIDADES / sum(tamanhos)
        tamanhos = [min(200.0, max(24.0, t * f)) for t in tamanhos]

    for i, cidade in enumerate(cidades, start=1):
        uf, ddd, ruas = geografia.CIDADES[cidade]
        k = ruas_usadas.get(cidade, 0)
        ruas_usadas[cidade] = k + 1
        logradouro, bairro, cep = ruas[(k + rng.randrange(len(ruas))) % len(ruas)] if k >= len(ruas) else ruas[k]
        while True:
            cnpj = br.gerar_cnpj(rng)
            if cnpj not in cnpjs:
                cnpjs.add(cnpj)
                break
        casa = bairro in ("Nova Campinas", "Alphaville Industrial")
        padrao = rng.choices(["compacto", "medio", "alto"], weights=[30, 50, 20])[0]
        if bairro in ("Jardim Paulista", "Itaim Bibi", "Moema", "Ipanema", "Lourdes", "Cambuí", "Morumbi"):
            padrao = rng.choice(["medio", "alto", "alto"])
        banco = rng.choices(["341", "237"], weights=[65, 35])[0]
        agencia = f"{rng.randint(100, 9899):04d}"
        if banco == "341":
            conta5 = f"{rng.randint(10000, 99999)}"
            conta = f"{conta5}-{modulo10(agencia + conta5)}"
            carteira = "109"
        else:
            conta7 = f"{rng.randint(100000, 9999999):07d}"
            conta = f"{conta7}-{modulo11_conta_bradesco(conta7)}"
            carteira = "09"
        sindico, _ = nomes.nome_completo(rng, rng.random() < 0.45)
        n_unid = int(round(tamanhos[i - 1]))
        if casa:
            n_unid = min(n_unid, 60)
        row = {
            "id": i, "codigo": f"CF{i:03d}", "nome": nomes_c[i - 1], "cnpj": cnpj,
            "logradouro": logradouro, "numero": str(rng.randint(40, 2400)), "bairro": bairro,
            "cidade": cidade, "uf": uf, "cep": cep, "sindico_nome": sindico,
            "dia_vencimento": rng.choices([5, 10, 15, 20, 25], weights=[20, 45, 15, 12, 8])[0],
            "multa_pct": Decimal("2.00"), "juros_mes_pct": Decimal("1.00"),
            "banco_codigo": banco, "agencia": agencia, "conta": conta, "carteira": carteira,
            "ativo": True, "criado_em": _ts(rng, datas[i - 1]),
            # atributos de geração
            "_ddd": ddd, "_casa": casa, "_padrao": padrao, "_n_unid": n_unid,
            "_valor_m2": Decimal(str(round(rng.uniform(9.0, 10.4), 2))),
            "_reajuste_mes": rng.choice([1, 3, 4, 6, 8, 10]),
            "_reajuste_pct": Decimal(str(round(rng.uniform(0.03, 0.06), 4))),
            "_agua": rng.random() < 0.4,
            "_tarifa_agua": Decimal(str(round(rng.uniform(11.5, 16.0), 2))),
            "_rateio": None,
        }
        if rng.random() < 0.2:
            row["_rateio"] = (rng.randrange(0, 7), rng.choice([4, 5, 6]),
                              rng.choice(["impermeabilização da laje", "pintura da fachada",
                                          "modernização dos elevadores", "troca do portão da garagem",
                                          "reforma do salão de festas"]),
                              Decimal(rng.randrange(40, 180) * 1000))
        m.ca["condominios"].append(row)
        m.condo[i] = row


# --------------------------------------------------------------------------- blocos e unidades
_AREAS = {"compacto": [45, 52, 58, 64, 70], "medio": [62, 70, 78, 85, 95, 110],
          "alto": [110, 125, 140, 150, 165]}
_POR_ANDAR = {"compacto": [6, 8], "medio": [4, 4, 6], "alto": [2, 2, 4]}


def gerar_unidades(m: Mundo) -> None:
    rng = m.p.rng("unidades")
    for c in m.ca["condominios"]:
        n = c["_n_unid"]
        unidades: list[dict] = []
        if c["_casa"]:
            for k in range(1, n + 1):
                area = Decimal(rng.choice([95, 110, 120, 135, 150, 165, 180]))
                unidades.append({"bloco_id": None, "numero": f"{k:02d}", "tipo": "casa", "area_m2": area,
                                 "vagas": 2 if area < 150 else 3})
        else:
            nb = 1 if n <= 48 else 2 if n <= 96 else 3 if n <= 150 else 4
            areas = _AREAS[c["_padrao"]]
            upf = rng.choice(_POR_ANDAR[c["_padrao"]])
            finais = [rng.choice(areas) for _ in range(upf)]
            restantes = n
            for b in range(nb):
                bloco_id = m.proximo_id("blocos")
                m.ca["blocos"].append({"id": bloco_id, "condominio_id": c["id"], "nome": f"Bloco {'ABCD'[b]}"})
                qtd = restantes // (nb - b)
                restantes -= qtd
                andares = math.ceil(qtd / upf)
                k = 0
                for andar in range(1, andares + 1):
                    for f in range(1, upf + 1):
                        if k >= qtd:
                            break
                        k += 1
                        area = Decimal(finais[f - 1])
                        if andar == andares and upf <= 4 and rng.random() < 0.5:
                            area = min(Decimal(180), (area * Decimal("1.6")).quantize(Decimal(1)))  # cobertura
                        area += Decimal(rng.choice([0, 0, Decimal("0.35"), Decimal("0.72")]))
                        vagas = 1 if area < 70 else 2 if area < 140 else 3
                        if area < 52 and rng.random() < 0.3:
                            vagas = 0
                        unidades.append({"bloco_id": bloco_id, "numero": f"{andar}{f:02d}",
                                         "tipo": "apartamento", "area_m2": area, "vagas": vagas})
        total = sum(u["area_m2"] for u in unidades)
        fr = [(u["area_m2"] / total).quantize(Decimal("0.000001")) for u in unidades]
        # ajusta o maior para a soma das frações dar exatamente 1
        imax = max(range(len(fr)), key=lambda j: fr[j])
        fr[imax] += Decimal(1) - sum(fr)
        for u, f in zip(unidades, fr):
            uid = m.proximo_id("unidades")
            row = {"id": uid, "condominio_id": c["id"], **u, "fracao_ideal": f, "ativo": True,
                   "_condo": c}
            m.ca["unidades"].append(row)
            m.unidade[uid] = row
            m.unidades_por_condo[c["id"]].append(row)
        c["_area_total"] = total


def descricao_unidade(m: Mundo, u: dict) -> str:
    """Igual ao concat_ws(' ', b.nome, u.numero) de morador_snapshot."""
    if u["bloco_id"] is None:
        return u["numero"]
    return f"{m.ca['blocos'][u['bloco_id'] - 1]['nome']} {u['numero']}"


# --------------------------------------------------------------------------- moradores
class _Pessoas:
    def __init__(self, m: Mundo):
        self.m = m
        self.rng = m.p.rng("moradores")
        self.cpfs: set[str] = set()
        self.emails: set[str] = set()
        self.fones: set[str] = set()

    def _fone(self, gerador, ddd: str) -> str:
        while True:
            t = gerador(self.rng, ddd)
            if t not in self.fones:
                self.fones.add(t)
                return t

    def nova(self, condo: dict, papel: str, criado: datetime, herdar: list[str] | None = None,
             fixo_casa: str | None = None) -> tuple[int, list[str], str | None]:
        rng, m = self.rng, self.m
        fem = rng.random() < 0.52
        nome, sob = nomes.nome_completo(rng, fem, herdar)
        while True:
            cpf = br.gerar_cpf(rng)
            if cpf not in self.cpfs:
                self.cpfs.add(cpf)
                break
        ano0, ano1 = {"proprietario": (1942, 1994), "inquilino": (1962, 2002),
                      "dependente": (1996, 2007)}[papel]
        ano = int(rng.triangular(ano0, ano1, (ano0 + ano1) / 2 + 3))
        nasc = date(ano, rng.randint(1, 12), rng.randint(1, 28)) if rng.random() > 0.05 else None
        p_email = 0.7 if papel == "dependente" else (0.8 if ano < 1955 else 0.94)
        email = br.email_de_nome(rng, nome, ano, self.emails) if rng.random() < p_email else None
        mid = m.proximo_id("moradores")
        obs = None
        r = rng.random()
        if r < 0.02:
            obs = "Prefere contato por WhatsApp."
        elif r < 0.03 and ano < 1955:
            obs = "Idoso(a): priorizar atendimento e acessibilidade."
        elif r < 0.04 and papel == "proprietario":
            obs = "Proprietário não reside no imóvel."
        row = {"id": mid, "nome": nome, "cpf": cpf, "data_nascimento": nasc, "email": email,
               "observacoes": obs, "criado_em": criado, "atualizado_em": criado, "_papel": papel,
               "_ddd": condo["_ddd"]}
        m.ca["moradores"].append(row)
        m.morador[mid] = row
        # telefones
        ddd = condo["_ddd"]
        fones: list[dict] = []
        so_fixo = papel == "proprietario" and ano < 1950 and rng.random() < 0.25
        if not so_fixo and (papel != "dependente" or rng.random() < 0.92):
            fones.append({"numero": self._fone(br.gerar_celular, ddd), "tipo": "celular",
                          "whatsapp": rng.random() < 0.97})
            if rng.random() < 0.16:
                fones.append({"numero": self._fone(br.gerar_celular, ddd), "tipo": "celular",
                              "whatsapp": rng.random() < 0.6})
        if fixo_casa and rng.random() < 0.7:
            fones.append({"numero": fixo_casa, "tipo": "fixo", "whatsapp": False})
        elif so_fixo or rng.random() < 0.14:
            fixo_casa = self._fone(br.gerar_fixo, ddd)
            fones.append({"numero": fixo_casa, "tipo": "fixo", "whatsapp": False})
        if papel == "proprietario" and rng.random() < 0.05:
            fones.append({"numero": self._fone(br.gerar_fixo, ddd), "tipo": "comercial", "whatsapp": False})
        for j, f in enumerate(fones):
            tid = m.proximo_id("morador_telefones")
            t = {"id": tid, "morador_id": mid, **f, "principal": j == 0}
            m.ca["morador_telefones"].append(t)
            m.telefones[mid].append(t)
        return mid, sob, fixo_casa


def gerar_moradores(m: Mundo) -> None:
    pes = _Pessoas(m)
    rng = pes.rng
    inicio_hist = m.p.inicio.date()

    def vinculo(mid: int, u: dict, tipo: str, resp: bool, ini: date, fim: date | None = None) -> None:
        m.ca["vinculos"].append({"id": m.proximo_id("vinculos"), "morador_id": mid, "unidade_id": u["id"],
                                 "tipo": tipo, "responsavel_financeiro": resp, "inicio": ini, "fim": fim})
        if fim is None:
            m.residentes[u["id"]].append((mid, tipo, resp))
            m.unidades_do_morador[mid].append(u["id"])
            if resp:
                m.resp_fin[u["id"]] = mid

    for c in m.ca["condominios"]:
        cad0 = c["criado_em"].date()
        investidores: list[int] = []
        for u in m.unidades_por_condo[c["id"]]:
            alugada = rng.random() < (0.25 if c["_casa"] else 0.38)
            ini_prop = _data_aleatoria(rng, date(2000, 1, 1), inicio_hist - timedelta(days=60))
            criado = _ts(rng, max(cad0, ini_prop) + timedelta(days=rng.randint(0, 20)))
            if criado.date() >= inicio_hist:
                criado = _ts(rng, inicio_hist - timedelta(days=rng.randint(5, 40)))
            # proprietário (às vezes um investidor que já tem outra unidade no prédio)
            if alugada and investidores and rng.random() < 0.18:
                dono = rng.choice(investidores)
                sob_dono = None
                fixo = None
            else:
                dono, sob_dono, fixo = pes.nova(c, "proprietario", criado)
                if alugada:
                    investidores.append(dono)
            resp_dono = not alugada or rng.random() < 0.2
            vinculo(dono, u, "proprietario", resp_dono, ini_prop)
            # cônjuge coproprietário
            if not alugada and sob_dono and rng.random() < 0.19:
                conj, _, _ = pes.nova(c, "proprietario", criado + timedelta(minutes=rng.randint(2, 30)),
                                      herdar=sob_dono, fixo_casa=fixo)
                vinculo(conj, u, "proprietario", False, ini_prop)
            ini_inq = None
            if alugada:
                if rng.random() < 0.06 and ini_prop < inicio_hist - timedelta(days=4 * 365):
                    # inquilino anterior, contrato já encerrado antes da janela
                    ini_ant = _data_aleatoria(rng, max(ini_prop, inicio_hist - timedelta(days=6 * 365)),
                                              inicio_hist - timedelta(days=3 * 365))
                    fim_ant = min(ini_ant + timedelta(days=rng.randint(365, 900)),
                                  inicio_hist - timedelta(days=90))
                    ant, _, _ = pes.nova(c, "inquilino", _ts(rng, max(ini_ant, cad0)))
                    vinculo(ant, u, "inquilino", not resp_dono, ini_ant, fim_ant)
                    ini_inq = fim_ant + timedelta(days=rng.randint(10, 60))
                else:
                    ini_inq = _data_aleatoria(rng, max(ini_prop, inicio_hist - timedelta(days=6 * 365)),
                                              inicio_hist - timedelta(days=20))
                ini_inq = min(ini_inq, inicio_hist - timedelta(days=5))
                inq, sob_inq, fixo_inq = pes.nova(c, "inquilino", _ts(rng, max(ini_inq, cad0)))
                vinculo(inq, u, "inquilino", not resp_dono, ini_inq)
                if rng.random() < 0.1:
                    dep, _, _ = pes.nova(c, "dependente", _ts(rng, max(ini_inq, cad0)), herdar=sob_inq,
                                         fixo_casa=fixo_inq)
                    vinculo(dep, u, "dependente", False, ini_inq)
            elif sob_dono and rng.random() < 0.075:
                dep, _, _ = pes.nova(c, "dependente", criado + timedelta(days=rng.randint(0, 400)),
                                     herdar=sob_dono, fixo_casa=fixo)
                vinculo(dep, u, "dependente", False, ini_prop)
            assert u["id"] in m.resp_fin

    # criado_em do cadastro nunca depois do início do histórico (o histórico é de 12 meses)
    for mo in m.ca["moradores"]:
        if mo["criado_em"] >= m.p.inicio:
            mo["criado_em"] = mo["atualizado_em"] = m.p.inicio - timedelta(days=rng.randint(3, 30))


def residentes_ativos(m: Mundo, unidade_id: int) -> list[tuple[int, str, bool]]:
    return m.residentes[unidade_id]


def quem_mora(m: Mundo, rng, unidade_id: int) -> int:
    """Morador que costuma falar pela unidade (inquilino se alugada; senão proprietário)."""
    res = m.residentes[unidade_id]
    inq = [r for r in res if r[1] == "inquilino"]
    if inq and rng.random() < 0.85:
        return inq[0][0]
    props = [r for r in res if r[1] == "proprietario"]
    if props and (not inq or rng.random() < 0.7):
        return rng.choice(props)[0]
    return rng.choice(res)[0]


# --------------------------------------------------------------------------- prestadores e usuários
PRESTADORES = [
    ("Hidrotec Instalações Hidráulicas Ltda", "Hidrotec", ["Hidráulica"]),
    ("Voltare Serviços Elétricos Ltda", "Voltare", ["Elétrica"]),
    ("Ascensus Manutenção de Elevadores Ltda", "Ascensus Elevadores", ["Elevadores"]),
    ("Guardião Sistemas de Acesso e Segurança Ltda", "Guardião Acesso", ["Portaria e acesso", "Segurança"]),
    ("Verde Vivo Facilities e Conservação Ltda", "Verde Vivo Facilities",
     ["Limpeza e conservação", "Jardinagem", "Áreas comuns", "Barulho e convivência"]),
    ("Alicerce Engenharia e Reformas Ltda", "Alicerce Engenharia",
     ["Infiltração e estrutura", "Hidráulica", "Elétrica", "Áreas comuns"]),
]
# categoria -> (prestador principal, prestador alternativo para reatribuição)
PRESTADOR_DA_CATEGORIA = {
    "Hidráulica": (1, 6), "Elétrica": (2, 6), "Elevadores": (3, 3), "Portaria e acesso": (4, 2),
    "Segurança": (4, 4), "Limpeza e conservação": (5, 5), "Jardinagem": (5, 5),
    "Áreas comuns": (5, 6), "Infiltração e estrutura": (6, 6), "Barulho e convivência": (5, 5),
}


def gerar_prestadores_e_usuarios(m: Mundo) -> None:
    rng = m.p.rng("usuarios")
    cnpjs: set[str] = {c["cnpj"] for c in m.ca["condominios"]}
    criado = m.p.inicio - timedelta(days=200)
    for i, (razao, fantasia, esp) in enumerate(PRESTADORES, start=1):
        while True:
            cnpj = br.gerar_cnpj(rng)
            if cnpj not in cnpjs:
                cnpjs.add(cnpj)
                break
        dom = br._slug(fantasia.split()[0]) + ".com.br"
        m.ca["prestadores"].append({
            "id": i, "razao_social": razao, "nome_fantasia": fantasia, "cnpj": cnpj,
            "telefone": br.gerar_fixo(rng, "11"), "email": f"contato@{dom}", "especialidades": esp,
            "ativo": True, "criado_em": criado + timedelta(days=rng.randint(0, 100), hours=rng.randint(9, 17)),
            "_dominio": dom})

    emails: set[str] = set()

    def usuario(login: str, perfil: str, fem: bool, dominio: str, prestador_id: int | None = None) -> dict:
        nome, _ = nomes.nome_completo(rng, fem)
        uid = m.proximo_id("usuarios")
        row = {"id": uid, "login": login, "nome": nome, "email": br.email_corporativo(nome, dominio, emails),
               "senha_hash": None, "perfil": perfil, "prestador_id": prestador_id, "totp_secret": None,
               "totp_ativo": False, "tentativas_falhas": 0, "bloqueado_ate": None,
               "senha_alterada_em": criado, "ultimo_login": None, "ativo": True, "criado_em": criado}
        m.ca["usuarios"].append(row)
        m.usuario_por_login[login] = row
        return row

    for k in range(1, 9):
        usuario(f"atendente{k}", "atendente", rng.random() < 0.75, "condofacil.com.br")
    for k in range(1, 5):
        g = usuario(f"gestor{k}", "gestor", rng.random() < 0.5, "condofacil.com.br")
        for cid in range(10 * (k - 1) + 1, 10 * k + 1):
            m.ca["usuario_condominios"].append({"usuario_id": g["id"], "condominio_id": cid})
            m.gestor_do_condo[cid] = g["id"]
    for k in range(1, 7):
        pr = m.ca["prestadores"][k - 1]
        u = usuario(f"prestador{k}", "prestador", rng.random() < 0.2, pr["_dominio"], prestador_id=k)
        m.prestador_usuario[k] = u["id"]


# --------------------------------------------------------------------------- espaços comuns
# nome, capacidade, abertura, fechamento, duração máx, taxa (faixa), concorrido, popularidade
_ESPACOS = {
    "Salão de festas": ((50, 120), "10:00", "23:00", 6, (120, 400), True, 1.0),
    "Churrasqueira": ((20, 40), "10:00", "22:00", 5, (0, 90), True, 1.25),
    "Espaço gourmet": ((15, 30), "10:00", "23:00", 5, (90, 250), True, 0.8),
    "Quadra poliesportiva": ((10, 20), "08:00", "22:00", 2, (0, 0), False, 0.45),
    "Salão de jogos": ((15, 30), "09:00", "22:00", 3, (0, 0), False, 0.2),
    "Brinquedoteca": ((10, 15), "09:00", "20:00", 3, (0, 0), False, 0.15),
}


def gerar_espacos(m: Mundo) -> None:
    rng = m.p.rng("espacos")
    for c in m.ca["condominios"]:
        n = c["_n_unid"]
        lista = ["Salão de festas"]
        if n >= 36 or c["_casa"]:
            lista += ["Churrasqueira 1", "Churrasqueira 2"] if n >= 120 else ["Churrasqueira"]
        if c["_padrao"] == "alto" or rng.random() < 0.25:
            lista.append("Espaço gourmet")
        if n >= 70 or c["_casa"]:
            lista.append("Quadra poliesportiva")
        if rng.random() < 0.35:
            lista.append("Salão de jogos")
        if rng.random() < 0.2 and n >= 50:
            lista.append("Brinquedoteca")
        for nome in lista:
            base = nome.rstrip(" 12")
            cap, ab, fe, dur, taxa, conc, pop = _ESPACOS[base]
            t0, t1 = taxa
            valor = Decimal(rng.randrange(t0, t1 + 1, 10)) if t1 else Decimal(0)
            if c["_padrao"] == "alto":
                valor = (valor * Decimal("1.3")).quantize(Decimal(1))
            m.ca["espacos_comuns"].append({
                "id": m.proximo_id("espacos_comuns"), "condominio_id": c["id"], "nome": nome,
                "capacidade": rng.randint(*cap), "antecedencia_min_horas": 48,
                "antecedencia_max_dias": 60 if conc else 15,
                "limite_mensal_por_unidade": 1 if base == "Salão de festas" else 2,
                "horario_abertura": time.fromisoformat(ab), "horario_fechamento": time.fromisoformat(fe),
                "duracao_max_horas": dur, "cancelamento_min_horas": 48 if conc else 24,
                "taxa_reserva": dinheiro(valor), "bloqueia_inadimplente": base != "Quadra poliesportiva",
                "ativo": True, "_concorrido": conc, "_popularidade": pop, "_condo": c, "_base": base})


def gerar_cadastro(m: Mundo) -> None:
    gerar_condominios(m)
    gerar_unidades(m)
    gerar_moradores(m)
    gerar_prestadores_e_usuarios(m)
    gerar_espacos(m)
