"""Fixtures criadas via SQL com o papel da app (condoadmin_app)."""

import itertools
import time
from decimal import Decimal

from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection

from contas import senhas
from financeiro import febraban

_seq = itertools.count(1)
_hashes = {}
SENHA = "Senha-forte-123"


def _dv_cpf(base):
    for n in (9, 10):
        soma = sum(int(base[i]) * (n + 1 - i) for i in range(n))
        base += str((soma * 10) % 11 % 10)
    return base


def cpf(n=None):
    n = n if n is not None else next(_seq)
    return _dv_cpf(f"{100000000 + n * 7919:09d}"[-9:])


def cnpj(n=None):
    n = n if n is not None else next(_seq)
    base = f"{10000000 + n * 104729:08d}"[-8:] + "0001"
    for pesos in ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]):
        r = sum(int(d) * p for d, p in zip(base, pesos)) % 11
        base += str(0 if r < 2 else 11 - r)
    return base


def _ins(sql, params):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def condominio(codigo=None, nome=None, multa="2.00", juros="1.00"):
    n = next(_seq)
    codigo = codigo or f"CF{n:03d}"
    return _ins("INSERT INTO condominios (codigo, nome, cnpj, logradouro, numero, bairro, cidade, uf, cep, "
                "agencia, conta, multa_pct, juros_mes_pct) VALUES (%s,%s,%s,'Rua das Flores','100','Centro',"
                "'São Paulo','SP','01310100','0293','01328-1',%s,%s) RETURNING id",
                [codigo, nome or f"Condomínio Teste {n}", cnpj(n), multa, juros])


def bloco(condominio_id, nome="A"):
    return _ins("INSERT INTO blocos (condominio_id, nome) VALUES (%s,%s) RETURNING id", [condominio_id, nome])


def unidade(condominio_id, numero="101", bloco_id=None):
    return _ins("INSERT INTO unidades (condominio_id, bloco_id, numero, area_m2, fracao_ideal) "
                "VALUES (%s,%s,%s,80,0.01) RETURNING id", [condominio_id, bloco_id, numero])


def morador(nome="Maria da Silva Souza", cpf_=None, telefones=()):
    mid = _ins("INSERT INTO moradores (nome, cpf) VALUES (%s,%s) RETURNING id", [nome, cpf_ or cpf()])
    for i, t in enumerate(telefones):
        _ins("INSERT INTO morador_telefones (morador_id, numero, tipo, whatsapp, principal) "
             "VALUES (%s,%s,'celular',true,%s) RETURNING id", [mid, t, i == 0])
    return mid


def vinculo(morador_id, unidade_id, tipo="proprietario", resp=True):
    return _ins("INSERT INTO vinculos (morador_id, unidade_id, tipo, responsavel_financeiro, inicio) "
                "VALUES (%s,%s,%s,%s,'2020-01-01') RETURNING id", [morador_id, unidade_id, tipo, resp])


def prestador(nome="Hidro Serviços Ltda"):
    n = next(_seq)
    return _ins("INSERT INTO prestadores (razao_social, cnpj, telefone) VALUES (%s,%s,'5511988887777') "
                "RETURNING id", [nome, cnpj(n + 500)])


def usuario(login, perfil="atendente", senha=SENHA, prestador_id=None, condominios=()):
    if senha not in _hashes:
        _hashes[senha] = senhas.gerar_hash(senha)
    uid = _ins("INSERT INTO usuarios (login, nome, email, senha_hash, perfil, prestador_id) "
               "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
               [login, f"Usuário {login}", f"{login}@condofacil.test", _hashes[senha], perfil, prestador_id])
    for c in condominios:
        with connection.cursor() as cur:
            cur.execute("INSERT INTO usuario_condominios VALUES (%s,%s)", [uid, c])
    return uid


def boleto(unidade_id, competencia, vencimento, valor="500.00", status="aberto", itens=None,
           pago_em=None, valor_pago=None):
    n = next(_seq)
    nn = f"{n:08d}"
    b = febraban.gerar("341", "109", "0293", "01328-1", nn, vencimento, Decimal(valor))
    bid = _ins("INSERT INTO boletos (unidade_id, competencia, vencimento, valor_original, nosso_numero, "
               "linha_digitavel, codigo_barras, status, pago_em, valor_pago) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
               "RETURNING id", [unidade_id, competencia, vencimento, valor, nn, b.linha_digitavel,
                                b.codigo_barras, status, pago_em, valor_pago])
    for desc, v in (itens or [("Taxa ordinária", Decimal(valor) - Decimal("50.00")),
                              ("Fundo de reserva", Decimal("50.00"))]):
        _ins("INSERT INTO boleto_itens (boleto_id, descricao, valor) VALUES (%s,%s,%s) RETURNING id",
             [bid, desc, v])
    return bid


def espaco(condominio_id, nome="Salão de festas", **campos):
    padrao = {"capacidade": 50, "antecedencia_min_horas": 48, "antecedencia_max_dias": 60,
              "limite_mensal_por_unidade": 2, "horario_abertura": "08:00", "horario_fechamento": "22:00",
              "duracao_max_horas": 6, "cancelamento_min_horas": 24, "bloqueia_inadimplente": True}
    padrao.update(campos)
    cols = ", ".join(padrao)
    ph = ", ".join(["%s"] * len(padrao))
    return _ins(f"INSERT INTO espacos_comuns (condominio_id, nome, {cols}) VALUES (%s, %s, {ph}) RETURNING id",
                [condominio_id, nome, *padrao.values()])


def logar(client, usuario_id):
    """Cria uma sessão autenticada direto no banco (atalho: o login real tem testes próprios)."""
    s = SessionStore()
    s["uid"] = usuario_id
    s["ultimo_acesso"] = int(time.time())
    s.create()
    client.cookies[settings.SESSION_COOKIE_NAME] = s.session_key
    return client


def outbox(event_type=None):
    with connection.cursor() as cur:
        if event_type:
            cur.execute("SELECT event_type, aggregate_id, payload FROM outbox WHERE event_type = %s ORDER BY id",
                        [event_type])
        else:
            cur.execute("SELECT event_type, aggregate_id, payload FROM outbox ORDER BY id")
        return cur.fetchall()


def hoje():
    from django.utils import timezone

    return timezone.localdate()


