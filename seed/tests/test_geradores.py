"""Testes dos geradores críticos (sem banco). Os regexes e a máquina de estados vêm dos .sql do repo."""
from __future__ import annotations

import random
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from seed import br, febraban
from seed.cadastro import gerar_cadastro
from seed.chamados import gerar_chamados
from seed.financeiro import encargos, gerar_boletos
from seed.modelo import EXIGE_COMENTARIO, TRANSICOES, Mundo, Subcategoria
from seed.reservas import gerar_reservas
from seed.senhas import hash_condoadmin, hash_crm
from seed.util import Calendario, Params

RAIZ = Path(__file__).resolve().parents[2]
SCHEMA = (RAIZ / "condoadmin/sql/001_schema.sql").read_text()
REFERENCIA = (RAIZ / "condoadmin/sql/003_dados_referencia.sql").read_text()
PARAMS = Params(42, date(2026, 11, 19))


# --------------------------------------------------------------------------- referência dos .sql
def transicoes_do_sql() -> dict[tuple[str, str], set[str]]:
    bloco = SCHEMA.split("INSERT INTO chamado_transicoes")[1].split(";")[0]
    out = {}
    for de, para, perfis, _com in re.findall(r"\('(\w+)',\s*'(\w+)',\s*'\{([\w,]+)\}',\s*(true|false)\)", bloco):
        out[(de, para)] = set(perfis.split(","))
    return out


def subcategorias_do_sql() -> list[Subcategoria]:
    linhas = re.findall(r"\('([^']+(?:''[^']*)*)',\s*'((?:[^']|'')+)',\s*(\d+),\s*'(\w+)',\s*(true|false)\)", REFERENCIA)
    return [Subcategoria(i, c, n.replace("''", "'"), int(sla), p, e == "true")
            for i, (c, n, sla, p, e) in enumerate(linhas, start=1)]


@pytest.fixture(scope="module")
def mundo() -> Mundo:
    m = Mundo(PARAMS, subcategorias_do_sql())
    gerar_cadastro(m)
    gerar_boletos(m)
    cal = Calendario(PARAMS)
    gerar_chamados(m, cal)
    gerar_reservas(m, cal)
    return m


# --------------------------------------------------------------------------- CPF / CNPJ
def test_cpf_cnpj_conhecidos():
    assert br.cpf_valido("52998224725")
    assert not br.cpf_valido("52998224724")
    assert not br.cpf_valido("11111111111")
    assert br.cnpj_valido("11222333000181")
    assert not br.cnpj_valido("11222333000180")


def test_cpf_cnpj_gerados_validos():
    rng = random.Random(1)
    for _ in range(5000):
        assert br.cpf_valido(br.gerar_cpf(rng))
        assert br.cnpj_valido(br.gerar_cnpj(rng))


def test_documentos_do_mundo(mundo):
    cpfs = [mo["cpf"] for mo in mundo.ca["moradores"]]
    assert len(cpfs) == len(set(cpfs))
    assert all(br.cpf_valido(c) for c in cpfs)
    assert all(br.cnpj_valido(c["cnpj"]) for c in mundo.ca["condominios"] + mundo.ca["prestadores"])


# --------------------------------------------------------------------------- telefone
def test_regex_telefone_igual_ao_do_dominio():
    m = re.search(r"CREATE DOMAIN telefone_br.*?CHECK \(VALUE ~ '([^']+)'\)", SCHEMA, re.S)
    assert m and m.group(1) == br.RE_TELEFONE.pattern


def test_telefones_casam_o_dominio(mundo):
    rng = random.Random(2)
    for ddd in ("11", "13", "19", "21", "31"):
        for _ in range(500):
            assert br.telefone_valido(br.gerar_celular(rng, ddd))
            assert br.telefone_valido(br.gerar_fixo(rng, ddd))
    ddd_condo = {c["id"]: c["_ddd"] for c in mundo.ca["condominios"]}
    for t in mundo.ca["morador_telefones"]:
        assert br.telefone_valido(t["numero"]), t
        if t["tipo"] == "celular":
            assert t["numero"][4] == "9"
    # celular com o DDD da cidade do condomínio do morador
    for uid, res in mundo.residentes.items():
        ddd = ddd_condo[mundo.unidade[uid]["condominio_id"]]
        for mid, _tipo, _resp in res:
            if len(mundo.unidades_do_morador[mid]) == 1:
                assert all(t["numero"][2:4] == ddd for t in mundo.telefones[mid])


def test_emails_validos(mundo):
    for mo in mundo.ca["moradores"]:
        if mo["email"]:
            assert br.RE_EMAIL.match(mo["email"]) and mo["email"].isascii()


# --------------------------------------------------------------------------- FEBRABAN
def _mod10_ref(s: str) -> int:
    total = 0
    for i, d in enumerate(reversed(s)):
        p = int(d) * (2 if i % 2 == 0 else 1)
        total += sum(map(int, str(p)))
    return (10 - total % 10) % 10


def _mod11_ref(s43: str) -> int:
    pesos = [2, 3, 4, 5, 6, 7, 8, 9]
    total = sum(int(d) * pesos[i % 8] for i, d in enumerate(reversed(s43)))
    r = 11 - total % 11
    return 1 if r in (0, 10, 11) else r


def test_fator_vencimento():
    assert febraban.fator_vencimento(date(2000, 7, 3)) == "1000"
    assert febraban.fator_vencimento(date(2025, 2, 21)) == "9999"
    assert febraban.fator_vencimento(date(2025, 2, 22)) == "1000"   # regra nova: recomeça
    assert febraban.fator_vencimento(date(2025, 2, 23)) == "1001"
    assert febraban.fator_vencimento(date(2026, 11, 19)) == f"{1000 + (date(2026, 11, 19) - date(2025, 2, 22)).days}"


def test_codigo_barras_e_linha(mundo):
    vistos = set()
    for b in mundo.ca["boletos"]:
        cb, ld = b["codigo_barras"], b["linha_digitavel"]
        assert len(cb) == 44 and cb.isdigit()
        assert int(cb[4]) == _mod11_ref(cb[:4] + cb[5:])
        assert cb[5:9] == febraban.fator_vencimento(b["vencimento"])
        assert int(cb[9:19]) == int(b["valor_original"] * 100)
        assert re.fullmatch(r"\d{5}\.\d{5} \d{5}\.\d{6} \d{5}\.\d{6} \d \d{14}", ld) and len(ld) == 54
        d = re.sub(r"\D", "", ld)
        for campo in (d[0:10], d[10:21], d[21:32]):
            assert int(campo[-1]) == _mod10_ref(campo[:-1])
        assert febraban.barras_da_linha(ld) == cb
        vistos.add(b["nosso_numero"])
    assert len(vistos) == len(mundo.ca["boletos"])


def test_linha_detecta_digito_errado():
    cb = febraban.montar_codigo_barras("341", date(2026, 3, 10), Decimal("812.34"),
                                       febraban.campo_livre_itau("109", "12345678", "1234", "56789")[0])
    ld = febraban.linha_digitavel(cb)
    assert febraban.linha_valida(ld) and febraban.barras_valido(cb)
    errada = ld[:2] + str((int(ld[2]) + 1) % 10) + ld[3:]
    assert not febraban.linha_valida(errada)
    assert not febraban.barras_valido(cb[:20] + str((int(cb[20]) + 1) % 10) + cb[21:])


def test_itens_somam_valor_e_encargos(mundo):
    soma = defaultdict(Decimal)
    for i in mundo.ca["boleto_itens"]:
        soma[i["boleto_id"]] += i["valor"]
        if i["descricao"] == "Taxa ordinária":
            assert Decimal(380) <= i["valor"] <= Decimal(1900)   # seed/README.md
    for b in mundo.ca["boletos"]:
        assert soma[b["id"]] == b["valor_original"]
        if b["status"] == "pago":
            c = b["_condo"]
            multa, juros, _ = encargos(b["valor_original"], b["vencimento"], b["pago_em"], c["multa_pct"], c["juros_mes_pct"])
            assert b["valor_pago"] == b["valor_original"] + multa + juros
            assert (b["pago_em"] > b["vencimento"]) == (b["valor_pago"] > b["valor_original"])


def test_um_responsavel_financeiro_por_unidade(mundo):
    ativos = defaultdict(int)
    for v in mundo.ca["vinculos"]:
        if v["fim"] is None and v["responsavel_financeiro"]:
            ativos[v["unidade_id"]] += 1
    assert all(ativos[u["id"]] == 1 for u in mundo.ca["unidades"])


def test_fracao_ideal_soma_um(mundo):
    soma = defaultdict(Decimal)
    for u in mundo.ca["unidades"]:
        assert 0 < u["fracao_ideal"] < 1
        assert Decimal(45) <= u["area_m2"] <= Decimal("180.72")
        soma[u["condominio_id"]] += u["fracao_ideal"]
    assert all(v == 1 for v in soma.values())


# --------------------------------------------------------------------------- chamados
def test_transicoes_iguais_ao_sql():
    assert transicoes_do_sql() == {k: set(v) for k, v in TRANSICOES.items()}


def test_historico_so_com_transicoes_validas(mundo):
    trans = transicoes_do_sql()
    usuarios = {u["id"]: u for u in mundo.ca["usuarios"]}
    por_chamado = defaultdict(list)
    for h in mundo.ca["chamado_historico"]:
        por_chamado[h["chamado_id"]].append(h)
    for c in mundo.ca["chamados"]:
        hist = sorted(por_chamado[c["id"]], key=lambda h: h["id"])
        assert hist[0]["status_anterior"] is None and hist[0]["status_novo"] == "aberto"
        assert hist[0]["criado_em"] == c["criado_em"]
        prestador_atual = None
        for a, b in zip(hist, hist[1:]):
            assert b["status_anterior"] == a["status_novo"]
            assert b["criado_em"] > a["criado_em"]                       # timestamps crescentes
            par = (b["status_anterior"], b["status_novo"])
            assert par in trans, par
            u = usuarios[b["usuario_id"]]
            assert u["perfil"] in trans[par], (par, u["perfil"])          # perfil correto
            if u["perfil"] == "gestor":
                assert mundo.gestor_do_condo[c["condominio_id"]] == u["id"]
            if u["perfil"] == "prestador":
                prestador_atual = u["prestador_id"]
            if par in EXIGE_COMENTARIO:
                assert b["comentario"]
        assert hist[-1]["status_novo"] == c["status"]
        assert hist[-1]["criado_em"] < PARAMS.agora
        if c["status"] in ("atribuido", "em_execucao"):
            assert c["prestador_id"] is not None
        if c["status"] in ("em_execucao", "resolvido", "fechado") and prestador_atual:
            assert c["prestador_id"] == prestador_atual
        assert (c["fechado_em"] is not None) == (c["status"] == "fechado")
        assert (c["cancelado_em"] is not None) == (c["status"] == "cancelado")
        if c["status"] in ("resolvido", "fechado"):
            assert c["resolvido_em"] is not None


def test_distribuicao_estados(mundo):
    n = len(mundo.ca["chamados"])
    cont = defaultdict(int)
    for c in mundo.ca["chamados"]:
        cont[c["status"]] += 1
    andamento = n - cont["fechado"] - cont["resolvido"] - cont["cancelado"]
    assert 0.70 < cont["fechado"] / n < 0.80
    assert 0.05 < cont["resolvido"] / n < 0.11
    assert 0.07 < andamento / n < 0.13
    assert 0.05 < cont["cancelado"] / n < 0.09


def test_protocolos_cronologicos(mundo):
    for tabela, campo in (("chamados", "criado_em"), ("reservas", "criado_em")):
        ultimo: dict[str, tuple] = {}
        for r in sorted(mundo.ca[tabela], key=lambda r: r[campo]):
            pref, ano, num = r["protocolo"].split("-")
            assert int(ano) == r[campo].year and len(num) == 6
            assert int(num) == ultimo.get(ano, 0) + 1
            ultimo[ano] = int(num)


# --------------------------------------------------------------------------- reservas
def test_reservas_sem_sobreposicao_e_no_horario(mundo):
    espacos = {e["id"]: e for e in mundo.ca["espacos_comuns"]}
    por_slot = defaultdict(list)
    for r in mundo.ca["reservas"]:
        e = espacos[r["espaco_id"]]
        assert e["horario_abertura"] <= r["inicio"] < r["fim"] <= e["horario_fechamento"]
        assert (r["fim"].hour - r["inicio"].hour) <= e["duracao_max_horas"]
        assert (r["status"] == "cancelada") == (r["cancelado_em"] is not None)
        assert r["morador_id"] in {x[0] for x in mundo.residentes[r["unidade_id"]]}
        if r["status"] != "cancelada":
            por_slot[(r["espaco_id"], r["data"])].append(r)
    for lst in por_slot.values():
        lst.sort(key=lambda r: r["inicio"])
        for a, b in zip(lst, lst[1:]):
            assert a["fim"] <= b["inicio"], (a["protocolo"], b["protocolo"])


def test_lista_espera_coerente(mundo):
    reservas = {r["id"]: r for r in mundo.ca["reservas"]}
    aguardando = set()
    for le in mundo.ca["lista_espera"]:
        assert (le["status"] == "promovida") == (le["reserva_id"] is not None)
        if le["reserva_id"]:
            r = reservas[le["reserva_id"]]
            assert (r["espaco_id"], r["data"], r["inicio"]) == (le["espaco_id"], le["data"], le["inicio"])
            assert r["criado_em"] > le["criado_em"]
        if le["status"] == "aguardando":
            k = (le["espaco_id"], le["unidade_id"], le["data"], le["inicio"])
            assert k not in aguardando
            aguardando.add(k)
    assert mundo.ca["lista_espera"]


# --------------------------------------------------------------------------- determinismo e senhas
def test_determinismo():
    def assinatura():
        m = Mundo(PARAMS, subcategorias_do_sql())
        gerar_cadastro(m)
        gerar_boletos(m)
        return ([mo["cpf"] for mo in m.ca["moradores"][:200]], [b["linha_digitavel"] for b in m.ca["boletos"][::997]])
    assert assinatura() == assinatura()


def test_formato_hash():
    h = hash_condoadmin("x" * 12)
    assert h.startswith("argon2$argon2id$v=19$m=19456,t=2,p=1$")
    assert hash_crm("x" * 12).startswith("$argon2id$v=19$m=19456,t=2,p=1$")
