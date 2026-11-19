import json

import pytest
from django.db import connection

from tests import fabrica as f


def _sub(nome):
    with connection.cursor() as cur:
        cur.execute("SELECT s.id, s.categoria_id FROM subcategorias_chamado s WHERE s.nome = %s", [nome])
        return cur.fetchone()


def _status(chamado_id):
    with connection.cursor() as cur:
        cur.execute("SELECT status, prestador_id FROM chamados WHERE id = %s", [chamado_id])
        return cur.fetchone()


@pytest.fixture
def base():
    c = f.condominio()
    u = f.unidade(c, "51")
    m = f.morador("Roberto Vizinho de Baixo")
    f.vinculo(m, u)
    p = f.prestador()
    return {
        "c": c, "u": u, "m": m, "p": p,
        "atendente": f.usuario("atendente1"),
        "gestor": f.usuario("gestor1", "gestor", condominios=[c]),
        "prestador": f.usuario("prestador1", "prestador", prestador_id=p),
        "outro_prestador": f.usuario("prestador2", "prestador", prestador_id=f.prestador("Outra Ltda")),
    }


def _dados(base, sub="Vazamento vindo de outra unidade", unidade=True, **extra):
    sid, cid = _sub(sub)
    d = {"condominio": base["c"], "unidade": base["u"] if unidade else "", "morador": base["m"] if unidade else "",
         "categoria": cid, "subcategoria": sid, "local_descricao": "Banheiro social",
         "descricao": "Mancha de água no teto do banheiro, vindo do apartamento de cima.",
         "prioridade": "alta", "canal_origem": "telefone", "sub_anterior": sid}
    d.update(extra)
    return d


def _abrir(client, base, **kw):
    d = _dados(base, **kw)
    r = client.post("/chamados/novo", {**d, "acao": "revisar"})
    assert r.status_code == 200, r.content.decode()[:500]
    nonce = r.context["nonce"]
    r = client.post("/chamados/novo", {**d, "acao": "confirmar", "nonce": nonce})
    assert r.status_code == 302
    return int(r["Location"].split("/")[2]), nonce, d


def test_formulario_dependente_recarrega(client, base):
    f.logar(client, base["atendente"])
    sid, cid = _sub("Vazamento vindo de outra unidade")
    r = client.post("/chamados/novo", {"acao": "recarregar", "condominio": base["c"], "categoria": cid})
    html = r.content.decode()
    assert r.status_code == 200 and "Vazamento vindo de outra unidade" in html
    assert "Elevador parado" not in html                     # subcategoria de outra categoria
    assert 'data-autosubmit="1"' in html and "<noscript>" in html
    r = client.post("/chamados/novo", {"acao": "recarregar", "condominio": base["c"], "categoria": cid,
                                       "subcategoria": sid, "sub_anterior": ""})
    html = r.content.decode()
    assert "exige a unidade" in html and "Prioridade sugerida: <b>alta" in html
    assert '<option value="alta" selected>' in html


def test_unidade_obrigatoria_mensagem_generica(client, base):
    f.logar(client, base["atendente"])
    d = _dados(base, unidade=False)
    r = client.post("/chamados/novo", {**d, "acao": "revisar"})
    html = r.content.decode()
    assert r.status_code == 400 and "Verifique os campos destacados" in html
    assert 'id="id_unidade"' in html and "campo-erro" in html and "Esta subcategoria exige a unidade" in html
    # área comum: unidade não é obrigatória
    d = _dados(base, sub="Lâmpada queimada em área comum", unidade=False)
    assert client.post("/chamados/novo", {**d, "acao": "revisar"}).status_code == 200


def test_descricao_minima(client, base):
    f.logar(client, base["atendente"])
    r = client.post("/chamados/novo", {**_dados(base, descricao="curta demais"), "acao": "revisar"})
    assert r.status_code == 400 and "Verifique os campos destacados" in r.content.decode()


def test_confirmacao_em_duas_etapas_gera_protocolo_uma_vez(client, base):
    f.logar(client, base["atendente"])
    d = _dados(base)
    r = client.post("/chamados/novo", {**d, "acao": "revisar"})
    assert "Confirmar abertura" in r.content.decode()
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM chamados")
        assert cur.fetchone()[0] == 0              # revisão não grava
    nonce = r.context["nonce"]
    r = client.post("/chamados/novo", {**d, "acao": "confirmar", "nonce": nonce})
    cid = int(r["Location"].split("/")[2])
    html = client.get(r["Location"]).content.decode()
    with connection.cursor() as cur:
        cur.execute("SELECT protocolo, prazo_sla - criado_em FROM chamados WHERE id = %s", [cid])
        protocolo, sla = cur.fetchone()
    assert protocolo.startswith("CH-") and protocolo in html
    assert sla.total_seconds() == 48 * 3600
    # reenviar a confirmação (duplo clique) não cria outro chamado
    r = client.post("/chamados/novo", {**d, "acao": "confirmar", "nonce": nonce})
    assert r.status_code == 302 and str(cid) in r["Location"]
    # confirmar sem passar pela revisão é recusado
    r = client.post("/chamados/novo", {**d, "acao": "confirmar", "nonce": "forjado"})
    assert r.status_code == 400
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM chamados")
        assert cur.fetchone()[0] == 1
    ev = f.outbox("chamado.criado")
    assert len(ev) == 1 and ev[0][1] == str(cid)


def _mover(client, cid, de, para, comentario="", prestador_id=""):
    return client.post(f"/chamados/{cid}/transicao", {"de": de, "para": para, "comentario": comentario,
                                                     "prestador_id": prestador_id}, follow=True)


def test_fluxo_completo_de_estados(client, base):
    from django.test import Client
    atendente = f.logar(client, base["atendente"])
    cid, _, _ = _abrir(atendente, base)
    gestor = f.logar(Client(), base["gestor"])
    prestador = f.logar(Client(), base["prestador"])

    html = atendente.get(f"/chamados/{cid}").content.decode()
    assert "Em triagem" in html and "Cancelado" in html and "Em execução" not in html

    _mover(atendente, cid, "aberto", "em_triagem")
    assert _status(cid)[0] == "em_triagem"
    r = _mover(gestor, cid, "em_triagem", "atribuido")             # sem prestador
    assert "Selecione o prestador" in r.content.decode() and _status(cid)[0] == "em_triagem"
    _mover(gestor, cid, "em_triagem", "atribuido", prestador_id=base["p"])
    assert _status(cid) == ("atribuido", base["p"])

    # prestador: vê só o que é dele
    assert "Em execução" in prestador.get(f"/chamados/{cid}").content.decode()
    outro = f.logar(Client(), base["outro_prestador"])
    assert outro.get(f"/chamados/{cid}").status_code == 404
    assert f"/chamados/{cid}\"" not in outro.get("/chamados/").content.decode()
    assert f"/chamados/{cid}\"" in prestador.get("/chamados/").content.decode()

    _mover(prestador, cid, "atribuido", "em_execucao")
    r = _mover(prestador, cid, "em_execucao", "resolvido")           # exige comentário
    assert "exige um comentário" in r.content.decode() and _status(cid)[0] == "em_execucao"
    _mover(prestador, cid, "em_execucao", "resolvido", "Troca do registro do apto de cima.")
    assert _status(cid)[0] == "resolvido"
    _mover(atendente, cid, "resolvido", "fechado")
    assert _status(cid)[0] == "fechado"

    with connection.cursor() as cur:
        cur.execute("SELECT status_anterior, status_novo, comentario FROM chamado_historico "
                    "WHERE chamado_id = %s ORDER BY id", [cid])
        hist = cur.fetchall()
        cur.execute("SELECT resolvido_em IS NOT NULL, fechado_em IS NOT NULL FROM chamados WHERE id = %s", [cid])
        assert cur.fetchone() == (True, True)
    assert [h[1] for h in hist] == ["aberto", "em_triagem", "atribuido", "em_execucao", "resolvido", "fechado"]
    assert hist[4][2] == "Troca do registro do apto de cima."

    eventos = f.outbox("chamado.status_alterado")
    assert len(eventos) == 5 and {e[1] for e in eventos} == {str(cid)}
    payloads = [e[2] if isinstance(e[2], dict) else json.loads(e[2]) for e in eventos]
    assert [(p["status_anterior"], p["status_novo"]) for p in payloads] == [
        ("aberto", "em_triagem"), ("em_triagem", "atribuido"), ("atribuido", "em_execucao"),
        ("em_execucao", "resolvido"), ("resolvido", "fechado")]
    # usuario_id veio do SET LOCAL
    assert [p["usuario_id"] for p in payloads] == [base["atendente"], base["gestor"], base["prestador"],
                                                  base["prestador"], base["atendente"]]


def test_trigger_rejeita_transicao_invalida_post_forjado(client, base):
    f.logar(client, base["atendente"])
    cid, _, _ = _abrir(client, base)
    r = _mover(client, cid, "aberto", "fechado")                     # pular etapas
    assert "Mudança de status não permitida" in r.content.decode()
    assert _status(cid)[0] == "aberto"
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM chamado_historico WHERE chamado_id = %s", [cid])
        assert cur.fetchone()[0] == 1                                 # só a abertura (rollback)
    assert f.outbox("chamado.status_alterado") == []


def test_trigger_rejeita_perfil_errado(client, base):
    from django.test import Client
    f.logar(client, base["atendente"])
    cid, _, _ = _abrir(client, base)
    _mover(client, cid, "aberto", "em_triagem")
    _mover(client, cid, "em_triagem", "atribuido", prestador_id=base["p"])
    # atendente tentando a transição exclusiva do prestador
    r = _mover(client, cid, "atribuido", "em_execucao")
    assert "Seu perfil não pode realizar esta mudança" in r.content.decode()
    assert _status(cid)[0] == "atribuido"
    # prestador tentando fechar algo (perfil errado) após resolver
    prest = f.logar(Client(), base["prestador"])
    _mover(prest, cid, "atribuido", "em_execucao")
    _mover(prest, cid, "em_execucao", "resolvido", "ok, resolvido")
    r = _mover(prest, cid, "resolvido", "fechado")
    assert "Seu perfil não pode" in r.content.decode() and _status(cid)[0] == "resolvido"


def test_recusa_do_prestador_volta_para_triagem(client, base):
    from django.test import Client
    f.logar(client, base["gestor"])
    cid, _, _ = _abrir(client, base)
    _mover(client, cid, "aberto", "em_triagem")
    _mover(client, cid, "em_triagem", "atribuido", prestador_id=base["p"])
    prest = f.logar(Client(), base["prestador"])
    _mover(prest, cid, "atribuido", "em_triagem", "Não atendemos esta região.")
    assert _status(cid) == ("em_triagem", None)


def test_lista_filtros_e_carteira_do_gestor(client, base):
    f.logar(client, base["atendente"])
    c1, _, _ = _abrir(client, base)
    _abrir(client, base, sub="Lâmpada queimada em área comum", unidade=False, prioridade="baixa")
    outro_condo = f.condominio()
    base2 = {**base, "c": outro_condo, "u": f.unidade(outro_condo, "1"), "m": base["m"]}
    f.vinculo(base["m"], base2["u"], "inquilino", resp=False)
    _abrir(client, base2)
    html = client.get("/chamados/").content.decode()
    assert "3 registro(s)" in html
    html = client.get("/chamados/", {"prioridade": "baixa"}).content.decode()
    assert "1 registro(s)" in html and "Lâmpada" in html
    from django.test import Client
    g = f.logar(Client(), base["gestor"])
    assert "2 registro(s)" in g.get("/chamados/").content.decode()


def test_comentario_sem_mudar_status(client, base):
    f.logar(client, base["atendente"])
    cid, _, _ = _abrir(client, base)
    client.post(f"/chamados/{cid}/comentario", {"comentario": "Morador ligou de novo."})
    with connection.cursor() as cur:
        cur.execute("SELECT status_anterior, status_novo, comentario FROM chamado_historico WHERE chamado_id = %s "
                    "ORDER BY id DESC LIMIT 1", [cid])
        assert cur.fetchone() == ("aberto", "aberto", "Morador ligou de novo.")
