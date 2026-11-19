import re

import pytest

from conftest import auth

SENHA = "senha-forte-123"


def _campo(html: str, nome: str) -> str:
    m = re.search(rf'name="{nome}" value="([^"]*)"', html)
    assert m, f"campo {nome} não encontrado"
    return m.group(1)


def login(client, usuario="ana.souza", senha=SENHA):
    pg = client.get("/login")
    assert pg.status_code == 200
    return client.post("/login", data={"login": usuario, "senha": senha, "csrf_login": _campo(pg.text, "csrf_login")},
                       follow_redirects=False)


def csrf(client) -> str:
    html = client.get("/").text
    return re.search(r'"X-CSRF-Token": "([^"]+)"', html).group(1)


HX = {"HX-Request": "true"}


# --------------------------------------------------------------------------- login
def test_sem_sessao_redireciona(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = client.get("/buscar?telefone=1", headers=HX, follow_redirects=False)
    assert r.status_code == 401 and r.headers["hx-redirect"] == "/login"


def test_login_ok_cookie_seguro_e_sessao_no_banco(client, criar_atendente, sql, cfg):
    aid = criar_atendente()
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith(cfg.cookie_nome)][0]
    low = cookie.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low and "path=/" in low
    assert "max-age=28800" in low
    token = cookie.split(";")[0].split("=", 1)[1]
    s = sql.execute("SELECT token_hash, csrf_token, expira_em - criado_em AS dur FROM sessoes_web").fetchone()
    import hashlib

    assert s["token_hash"] == hashlib.sha256(token.encode()).hexdigest()  # só o hash no banco
    assert token not in s["token_hash"] and len(s["csrf_token"]) == 43
    assert s["dur"].total_seconds() == 8 * 3600
    home = client.get("/")
    assert home.status_code == 200 and "Ana Souza" in home.text
    assert sql.execute("SELECT tentativas_falhas FROM atendentes WHERE id = %s", (aid,)).fetchone()[
        "tentativas_falhas"] == 0


def test_login_sem_csrf_de_login_recusado(client, criar_atendente):
    criar_atendente()
    r = client.post("/login", data={"login": "ana.souza", "senha": SENHA, "csrf_login": "forjado.abc"})
    assert r.status_code == 403


def test_senha_errada_e_bloqueio_apos_5_falhas(client, criar_atendente, sql):
    aid = criar_atendente()
    for i in range(4):
        r = login(client, senha="errada")
        assert r.status_code == 401 and "Login ou senha inválidos" in r.text
    r = login(client, senha="errada")
    assert r.status_code == 401 and "bloqueada" in r.text
    a = sql.execute("SELECT bloqueado_ate > now() AS bloq FROM atendentes WHERE id = %s", (aid,)).fetchone()
    assert a["bloq"]
    # mesmo com a senha certa, continua bloqueado
    r = login(client)
    assert r.status_code == 401 and "bloqueada" in r.text
    # passado o bloqueio, entra e zera o contador
    sql.execute("UPDATE atendentes SET bloqueado_ate = now() - interval '1 second' WHERE id = %s", (aid,))
    assert login(client).status_code == 303


def test_login_inexistente_mensagem_generica(client):
    r = login(client, usuario="ninguem")
    assert r.status_code == 401 and "Login ou senha inválidos" in r.text


def test_sessao_expirada_ou_revogada(client, criar_atendente, sql):
    criar_atendente()
    login(client)
    assert client.get("/", follow_redirects=False).status_code == 200
    sql.execute("UPDATE sessoes_web SET expira_em = now() - interval '1 second'")
    assert client.get("/", follow_redirects=False).status_code == 303


def test_logout_revoga_sessao(client, criar_atendente, sql):
    criar_atendente()
    login(client)
    r = client.post("/logout", data={"csrf_token": csrf(client)}, follow_redirects=False)
    assert r.status_code == 303
    assert sql.execute("SELECT revogada_em IS NOT NULL AS rev FROM sessoes_web").fetchone()["rev"]
    assert client.get("/", follow_redirects=False).status_code == 303


# --------------------------------------------------------------------------- busca e registro
def test_busca_cartao_e_linha_do_tempo(client, criar_atendente, criar_morador):
    criar_atendente()
    mid = criar_morador(ref=55)
    login(client)
    r = client.get("/buscar", params={"telefone": "(11) 98765-4321"}, headers=HX)
    assert r.status_code == 200
    assert "Maria Oliveira" in r.text and "CF012" in r.text and "Bloco B 304" in r.text
    assert f"/moradores/{mid}/linha-do-tempo" in r.text
    assert r.headers["hx-push-url"] == "/?telefone=5511987654321"
    lt = client.get(f"/moradores/{mid}/linha-do-tempo?pagina=1", headers=HX)
    assert "Nenhuma interação" in lt.text
    # sem HTMX, a página completa também funciona
    assert "Maria Oliveira" in client.get("/?telefone=11987654321").text


def _abrir_form(client, **params):
    r = client.get("/interacoes/nova", params=params, headers=HX)
    assert r.status_code == 200
    return _campo(r.text, "abertura")


def _form(abertura, token, **kw):
    d = {"abertura": abertura, "csrf_token": token, "canal": "telefone", "contato_valor": "11987654321",
         "direcao": "entrada", "motivo_codigo": "ABRIR_CHAMADO", "resultado": "encaminhado",
         "resumo": "Vazamento no teto do banheiro; chamado aberto.", "referencia_externa": "CH-2026-004812"}
    d.update(kw)
    return d


def test_registrar_interacao_pela_ui(client, criar_atendente, criar_morador, sql):
    aid = criar_atendente()
    mid = criar_morador(ref=9)
    login(client)
    token = csrf(client)
    ab = _abrir_form(client, morador_id=str(mid), contato="5511987654321")
    r = client.post("/interacoes", data=_form(ab, token), headers=HX)
    assert r.status_code == 200, r.text
    assert "Interação registrada" in r.text and r.headers["hx-trigger"] == "interacao-registrada"
    i = sql.execute("SELECT * FROM interacoes").fetchone()
    assert i["morador_id"] == mid and i["atendente_id"] == aid and i["origem"] == "web"
    assert i["finalizado_em"] >= i["iniciado_em"] and i["referencia_externa"] == "CH-2026-004812"
    ev = sql.execute("SELECT payload FROM outbox").fetchone()["payload"]
    assert ev["origem"] == "web" and ev["morador_ref_condoadmin"] == 9 and ev["atendente_nome"] == "Ana Souza"
    lt = client.get(f"/moradores/{mid}/linha-do-tempo?pagina=1", headers=HX)
    assert i["protocolo"] in lt.text and "Vazamento" in lt.text


def test_registro_sem_csrf_recusado(client, criar_atendente, sql):
    criar_atendente()
    login(client)
    ab = _abrir_form(client, contato="5511987654321")
    r = client.post("/interacoes", data=_form(ab, "token-errado"), headers=HX)
    assert r.status_code == 403
    r = client.post("/interacoes", data=_form(ab, ""), headers=HX)
    assert r.status_code == 403
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 0


def test_csrf_de_outra_sessao_recusado(app, client, criar_atendente, sql):
    from fastapi.testclient import TestClient

    criar_atendente()
    criar_atendente(login="bia.lima", nome="Bia Lima")
    login(client)
    outro = TestClient(app, base_url="https://testserver")  # sem "with": reusa o lifespan/pool já aberto
    login(outro, usuario="bia.lima")
    token_bia = csrf(outro)
    ab = _abrir_form(client, contato="5511987654321")
    assert client.post("/interacoes", data=_form(ab, token_bia), headers=HX).status_code == 403


def test_abertura_adulterada_recusada(client, criar_atendente, sql):
    criar_atendente()
    login(client)
    token = csrf(client)
    ab = _abrir_form(client, contato="5511987654321")
    carga, mac = ab.split(".")
    r = client.post("/interacoes", data=_form(carga + "x." + mac, token), headers=HX)
    assert r.status_code == 400
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 0


def test_registro_numero_nao_identificado_e_validacao(client, criar_atendente, sql):
    criar_atendente()
    login(client)
    token = csrf(client)
    busca = client.get("/buscar", params={"telefone": "21 2345-6789"}, headers=HX)
    assert "Número não identificado" in busca.text
    ab = _abrir_form(client, contato="552123456789")
    # encaminhado sem referência: erro de validação, formulário reexibido com o mesmo início
    r = client.post("/interacoes", data=_form(ab, token, contato_valor="552123456789", referencia_externa=""),
                    headers=HX)
    assert r.status_code == 200 and "exige referencia_externa" in r.text
    assert _campo(r.text, "abertura") == ab
    r = client.post("/interacoes", data=_form(ab, token, contato_valor="552123456789", resultado="resolvido",
                                              referencia_externa=""), headers=HX)
    assert "Interação registrada" in r.text
    i = sql.execute("SELECT morador_id, contato_valor FROM interacoes").fetchone()
    assert i == {"morador_id": None, "contato_valor": "552123456789"}
    # o histórico do número aparece na próxima busca
    assert "Vazamento" in client.get("/buscar", params={"telefone": "21 2345-6789"}, headers=HX).text


def test_salvar_contato_cria_canal_de_atendimento(client, criar_atendente, criar_morador, sql):
    criar_atendente()
    mid = criar_morador()
    login(client)
    token = csrf(client)
    ab = _abrir_form(client, morador_id=str(mid), contato="5511912345678", canal="whatsapp")
    r = client.post("/interacoes", data=_form(ab, token, canal="whatsapp", contato_valor="5511912345678",
                                              salvar_contato="1"), headers=HX)
    assert "Interação registrada" in r.text
    c = sql.execute("SELECT tipo, origem FROM canais_contato WHERE valor = '5511912345678'").fetchone()
    assert c == {"tipo": "whatsapp", "origem": "atendimento"}


# --------------------------------------------------------------------------- supervisor
def test_atendente_nao_acessa_tokens(client, criar_atendente):
    criar_atendente()
    login(client)
    assert client.get("/supervisor/tokens").status_code == 403


def test_supervisor_cria_usa_e_revoga_token(client, criar_atendente, sql):
    aid = criar_atendente(login="sup.ana", nome="Sup Ana", papel="supervisor")
    login(client, usuario="sup.ana")
    token_csrf = csrf(client)
    pg = client.get("/supervisor/tokens")
    assert pg.status_code == 200 and "Novo token" in pg.text
    r = client.post("/supervisor/tokens", data={
        "csrf_token": token_csrf, "nome": "integração URA", "escopos": ["motivos:ler", "interacoes:escrever"],
        "atendente_id": str(aid), "validade_dias": "30"})
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    tok = re.search(r'id="token-novo">(cfk_[a-z0-9]{8}_[A-Za-z0-9]{32})<', r.text).group(1)
    row = sql.execute("SELECT token_hash, escopos, expira_em > now() + interval '29 days' AS exp FROM api_tokens"
                      ).fetchone()
    assert tok not in str(row) and row["exp"] and sorted(row["escopos"]) == ["interacoes:escrever", "motivos:ler"]
    # exibido uma única vez
    assert tok not in client.get("/supervisor/tokens").text
    assert client.get("/api/v1/motivos", headers=auth(tok)).status_code == 200
    tid = sql.execute("SELECT id FROM api_tokens").fetchone()["id"]
    r = client.post(f"/supervisor/tokens/{tid}/revogar", data={"csrf_token": token_csrf}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/api/v1/motivos", headers=auth(tok)).status_code == 401


def test_criar_token_sem_csrf_ou_invalido(client, criar_atendente, sql):
    criar_atendente(login="sup.ana", nome="Sup Ana", papel="supervisor")
    login(client, usuario="sup.ana")
    r = client.post("/supervisor/tokens", data={"nome": "x", "escopos": ["motivos:ler"]})
    assert r.status_code == 403
    r = client.post("/supervisor/tokens", data={"csrf_token": csrf(client), "nome": "escrita sem dono",
                                                 "escopos": ["interacoes:escrever"]})
    assert r.status_code == 422 and "atendente responsável" in r.text
    assert sql.execute("SELECT count(*) n FROM api_tokens").fetchone()["n"] == 0


def test_cabecalhos_de_seguranca(client):
    r = client.get("/login")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/static/htmx.min.js").status_code == 200
