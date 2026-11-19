from datetime import datetime, timedelta, timezone

import pytest

from conftest import auth, uuid4

AGORA = datetime.now(timezone.utc).replace(microsecond=0)


def corpo(**kw):
    c = {
        "canal": "whatsapp",
        "contato_valor": "+55 (11) 98765-4321",
        "motivo_codigo": "SEGUNDA_VIA_BOLETO",
        "resultado": "resolvido",
        "resumo": "Morador pediu a segunda via do boleto de novembro.",
        "referencia_externa": "SV-2026-000123",
        "iniciado_em": (AGORA - timedelta(minutes=5, seconds=12)).isoformat(),
        "finalizado_em": AGORA.isoformat(),
    }
    c.update(kw)
    return c


# --------------------------------------------------------------------------- autenticação
def test_sem_token_401_problem_json(client):
    r = client.get("/api/v1/motivos")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.headers["www-authenticate"].startswith("Bearer")
    p = r.json()
    assert p["status"] == 401 and p["type"].endswith("/nao-autenticado") and p["title"]


def test_token_valido_e_ultimo_uso(client, criar_token, sql):
    t = criar_token()
    r = client.get("/api/v1/motivos", headers=auth(t))
    assert r.status_code == 200
    codigos = [m["codigo"] for m in r.json()["itens"]]
    assert codigos[0] == "SEGUNDA_VIA_BOLETO" and "OUTROS" in codigos
    assert r.headers["ratelimit-limit"] == "60"
    uso = sql.execute("SELECT ultimo_uso_em FROM api_tokens WHERE prefixo = %s", (t[4:12],)).fetchone()
    assert uso["ultimo_uso_em"] is not None


@pytest.mark.parametrize("token", [
    "cfk_abc_123", "Bearer", "cfk_ABCDEFGH_" + "a" * 32, "xyz_abcdefgh_" + "a" * 32,
])
def test_token_formato_invalido(client, token):
    r = client.get("/api/v1/motivos", headers=auth(token))
    assert r.status_code == 401


def test_token_segredo_errado(client, criar_token):
    t = criar_token()
    errado = t[:-1] + ("A" if t[-1] != "A" else "B")
    r = client.get("/api/v1/motivos", headers=auth(errado))
    assert r.status_code == 401 and r.json()["detail"] == "token inválido"


def test_token_revogado(client, criar_token):
    t = criar_token(revogado=True)
    r = client.get("/api/v1/motivos", headers=auth(t))
    assert r.status_code == 401 and r.json()["detail"] == "token revogado"


def test_token_expirado(client, criar_token):
    t = criar_token(expira_sql="now() - interval '1 minute'")
    r = client.get("/api/v1/motivos", headers=auth(t))
    assert r.status_code == 401 and r.json()["detail"] == "token expirado"


def test_token_com_expiracao_futura_funciona(client, criar_token):
    t = criar_token(expira_sql="now() + interval '1 day'")
    assert client.get("/api/v1/motivos", headers=auth(t)).status_code == 200


def test_escopo_errado_403(client, criar_token):
    t = criar_token(escopos=("motivos:ler",))
    r = client.get("/api/v1/moradores", params={"telefone": "11987654321"}, headers=auth(t))
    assert r.status_code == 403
    assert r.json()["type"].endswith("/escopo-insuficiente")
    assert 'insufficient_scope' in r.headers["www-authenticate"]
    r = client.post("/api/v1/interacoes", json=corpo(), headers=auth(t))
    assert r.status_code == 403


# --------------------------------------------------------------------------- rate limit
def test_rate_limit_60_por_minuto(client, criar_token):
    t = criar_token()
    outro = criar_token(nome="outro")
    for i in range(60):
        r = client.get("/api/v1/motivos", headers=auth(t))
        assert r.status_code == 200, (i, r.text)
    r = client.get("/api/v1/motivos", headers=auth(t))
    assert r.status_code == 429
    assert r.headers["content-type"].startswith("application/problem+json")
    assert int(r.headers["retry-after"]) >= 1
    # o limite é por token: outro token segue livre
    assert client.get("/api/v1/motivos", headers=auth(outro)).status_code == 200


def test_token_bucket_reabastece():
    from app.seguranca import LimitadorTaxa

    agora = [1000.0]
    lim = LimitadorTaxa(60, relogio=lambda: agora[0])
    for _ in range(60):
        assert lim.consumir("t")[0]
    ok, _, espera = lim.consumir("t")
    assert not ok and espera == 1
    agora[0] += 1.0
    assert lim.consumir("t")[0]
    assert not lim.consumir("t")[0]
    agora[0] += 30
    assert sum(lim.consumir("t")[0] for _ in range(40)) == 30


# --------------------------------------------------------------------------- moradores
def test_busca_por_telefone_normaliza(client, criar_token, criar_morador):
    t = criar_token()
    mid = criar_morador(ref=77, cpf="12345678909")
    criar_morador(nome="Outra Pessoa", telefones=("551134567890",))
    for formato in ("+55 (11) 98765-4321", "011987654321", "11 8765-4321", "5511987654321"):
        r = client.get("/api/v1/moradores", params={"telefone": formato}, headers=auth(t))
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["telefone"] == "5511987654321"
        assert [m["id"] for m in d["itens"]] == [str(mid)]
    m = d["itens"][0]
    assert m["ref_condoadmin"] == 77 and m["cpf_mascarado"] == "***.456.789-**"
    assert m["unidades"][0]["condominio_codigo"] == "CF012"
    assert m["canais"][0]["valor"] == "5511987654321"


def test_busca_numero_desconhecido_lista_vazia(client, criar_token):
    r = client.get("/api/v1/moradores", params={"telefone": "11 99999-0000"}, headers=auth(criar_token()))
    assert r.status_code == 200 and r.json() == {"telefone": "5511999990000", "itens": []}


def test_busca_telefone_invalido_422(client, criar_token):
    r = client.get("/api/v1/moradores", params={"telefone": "12345678"}, headers=auth(criar_token()))
    assert r.status_code == 422 and r.json()["type"].endswith("/telefone-invalido")


# --------------------------------------------------------------------------- interações
def test_post_interacao_grava_outbox_com_payload_do_contrato(client, criar_token, criar_morador, sql):
    t = criar_token()
    mid = criar_morador(ref=123)
    r = client.post("/api/v1/interacoes", json=corpo(morador_id=str(mid)), headers=auth(t))
    assert r.status_code == 201, r.text
    i = r.json()
    assert i["protocolo"].startswith(f"AT-{datetime.now().year}-") and len(i["protocolo"]) == 15
    assert i["contato_valor"] == "5511987654321"
    assert i["duracao_seg"] == 312 and i["origem"] == "api"
    assert r.headers["location"] == f"/api/v1/interacoes/{i['id']}"

    ev = sql.execute("SELECT * FROM outbox").fetchall()
    assert len(ev) == 1
    ev = ev[0]
    assert (ev["topic"], ev["aggregate_type"], ev["aggregate_id"], ev["event_type"]) == \
        ("crm.interacoes", "interacao", i["id"], "interacao.registrada")
    p = ev["payload"]
    assert set(p) == {"interacao_id", "protocolo", "morador_id", "morador_ref_condoadmin", "condominio_codigo",
                      "canal", "direcao", "motivo_codigo", "motivo_grupo", "resultado", "atendente_id",
                      "atendente_nome", "referencia_externa", "iniciado_em", "finalizado_em", "duracao_seg",
                      "origem"}
    assert "contato_valor" not in p
    assert p["interacao_id"] == i["id"] and p["protocolo"] == i["protocolo"]
    assert p["morador_id"] == str(mid) and p["morador_ref_condoadmin"] == 123
    assert p["condominio_codigo"] == "CF012" and p["motivo_grupo"] == "financeiro"
    assert p["atendente_nome"] == "Bot API" and p["duracao_seg"] == 312 and p["origem"] == "api"
    assert p["referencia_externa"] == "SV-2026-000123"
    assert datetime.fromisoformat(p["iniciado_em"]).utcoffset() is not None

    # GET do recurso e linha do tempo
    assert client.get(r.headers["location"], headers=auth(t)).json()["protocolo"] == i["protocolo"]
    lt = client.get(f"/api/v1/moradores/{mid}/interacoes", headers=auth(t)).json()
    assert lt["total"] == 1 and lt["itens"][0]["id"] == i["id"]


def test_post_contato_nao_identificado(client, criar_token, sql):
    r = client.post("/api/v1/interacoes", headers=auth(criar_token()),
                    json=corpo(canal="telefone", contato_valor="(21) 2345-6789", referencia_externa=None))
    assert r.status_code == 201, r.text
    p = sql.execute("SELECT payload FROM outbox").fetchone()["payload"]
    assert p["morador_id"] is None and p["morador_ref_condoadmin"] is None and p["condominio_codigo"] is None


@pytest.mark.parametrize("mudanca,campo", [
    ({"resumo": "   curto   "}, "resumo"),
    ({"referencia_externa": "CH-26-1"}, "referencia_externa"),
    ({"referencia_externa": "XX-2026-000001"}, "referencia_externa"),
    ({"resultado": "encaminhado", "referencia_externa": None}, None),
    ({"canal": "telefone", "contato_valor": "123"}, None),
    ({"canal": "email", "contato_valor": "nao-e-email"}, None),
    ({"canal": "fax"}, "canal"),
    ({"finalizado_em": (AGORA - timedelta(hours=1)).isoformat()}, None),
    ({"iniciado_em": "2026-11-19T10:00:00"}, "iniciado_em"),  # sem fuso
    ({"extra": 1}, "extra"),
])
def test_validacoes_422(client, criar_token, mudanca, campo):
    r = client.post("/api/v1/interacoes", json=corpo(**mudanca), headers=auth(criar_token()))
    assert r.status_code == 422, r.text
    p = r.json()
    assert r.headers["content-type"].startswith("application/problem+json")
    assert p["status"] == 422 and p["erros"]
    if campo:
        assert any(campo in e["campo"] for e in p["erros"]), p


def test_mensagens_de_validacao_em_portugues(client, criar_token):
    r = client.post("/api/v1/interacoes", json={"canal": "whatsapp"}, headers=auth(criar_token()))
    msgs = {e["campo"]: e["mensagem"] for e in r.json()["erros"]}
    assert msgs["body.contato_valor"] == "campo obrigatório"
    r = client.post("/api/v1/interacoes", json=corpo(contato_valor="x"), headers=auth(criar_token(nome="b")))
    assert r.json()["erros"][0]["mensagem"] == "deve ter pelo menos 3 caracteres"


def test_motivo_inativo_ou_inexistente(client, criar_token, sql):
    t = criar_token()
    sql.execute("UPDATE motivos_contato SET ativo = false WHERE codigo = 'OUTROS'")
    for codigo in ("OUTROS", "NAO_EXISTE"):
        r = client.post("/api/v1/interacoes", json=corpo(motivo_codigo=codigo), headers=auth(t))
        assert r.status_code == 422 and r.json()["type"].endswith("/motivo-invalido")
    assert "OUTROS" not in [m["codigo"] for m in client.get("/api/v1/motivos", headers=auth(t)).json()["itens"]]


def test_morador_inexistente(client, criar_token):
    r = client.post("/api/v1/interacoes", json=corpo(morador_id=uuid4()), headers=auth(criar_token()))
    assert r.status_code == 422 and r.json()["type"].endswith("/morador-inexistente")


def test_token_sem_atendente_nao_escreve(client, criar_token):
    r = client.post("/api/v1/interacoes", json=corpo(), headers=auth(criar_token(atendente_id=None)))
    assert r.status_code == 403 and r.json()["type"].endswith("/token-sem-atendente")


def test_paginacao(client, criar_token, criar_morador):
    t = criar_token()
    mid = criar_morador()
    for k in range(5):
        ini = AGORA - timedelta(hours=k + 1)
        r = client.post("/api/v1/interacoes", headers=auth(t), json=corpo(
            morador_id=str(mid), iniciado_em=ini.isoformat(), finalizado_em=(ini + timedelta(minutes=1)).isoformat()))
        assert r.status_code == 201
    p1 = client.get(f"/api/v1/moradores/{mid}/interacoes", params={"por_pagina": 2}, headers=auth(t)).json()
    p3 = client.get(f"/api/v1/moradores/{mid}/interacoes", params={"por_pagina": 2, "pagina": 3},
                    headers=auth(t)).json()
    assert (p1["total"], len(p1["itens"]), p1["proxima_pagina"]) == (5, 2, 2)
    assert (len(p3["itens"]), p3["proxima_pagina"]) == (1, None)
    assert p1["itens"][0]["iniciado_em"] > p1["itens"][1]["iniciado_em"]
    assert client.get(f"/api/v1/moradores/{uuid4()}/interacoes", headers=auth(t)).status_code == 404


# --------------------------------------------------------------------------- idempotência
def test_idempotencia_mesma_chave_mesmo_corpo(client, criar_token, sql):
    t = criar_token()
    h = {**auth(t), "Idempotency-Key": "ura-chamada-0001"}
    r1 = client.post("/api/v1/interacoes", json=corpo(), headers=h)
    r2 = client.post("/api/v1/interacoes", json=corpo(), headers=h)
    assert r1.status_code == r2.status_code == 201
    assert r1.json() == r2.json() and r1.content == r2.content  # mesma resposta, byte a byte
    assert r2.headers["idempotent-replayed"] == "true"
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 1
    assert sql.execute("SELECT count(*) n FROM outbox").fetchone()["n"] == 1


def test_idempotencia_corpo_diferente_422(client, criar_token, sql):
    h = {**auth(criar_token()), "Idempotency-Key": "ura-chamada-0002"}
    assert client.post("/api/v1/interacoes", json=corpo(), headers=h).status_code == 201
    r = client.post("/api/v1/interacoes", json=corpo(resumo="Outro resumo totalmente diferente."), headers=h)
    assert r.status_code == 422 and r.json()["type"].endswith("/idempotency-key-reutilizada")
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 1


def test_idempotencia_chave_por_token(client, criar_token, sql):
    """A mesma chave em tokens diferentes são requisições diferentes."""
    c = corpo()
    for t in (criar_token(nome="a"), criar_token(nome="b")):
        assert client.post("/api/v1/interacoes", json=c, headers={**auth(t), "Idempotency-Key": "chave-igual"}
                           ).status_code == 201
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 2


def test_idempotency_key_invalida(client, criar_token):
    r = client.post("/api/v1/interacoes", json=corpo(), headers={**auth(criar_token()), "Idempotency-Key": "a b"})
    assert r.status_code == 422


def test_erro_de_validacao_nao_consome_chave(client, criar_token):
    h = {**auth(criar_token()), "Idempotency-Key": "chave-com-erro-1"}
    assert client.post("/api/v1/interacoes", json=corpo(motivo_codigo="NAO_EXISTE"), headers=h).status_code == 422
    assert client.post("/api/v1/interacoes", json=corpo(), headers=h).status_code == 201


# --------------------------------------------------------------------------- transação
def test_rollback_nao_deixa_evento_nem_interacao(app, client, criar_token, sql):
    """registrar_interacao roda na transação do chamador: se ela aborta, nada fica."""
    from app import db, repositorio
    from app.schemas import NovaInteracao

    criar_token()
    atendente = sql.execute("SELECT id FROM atendentes WHERE login = 'bot.api'").fetchone()["id"]
    with pytest.raises(RuntimeError):
        with db.transacao() as conn:
            repositorio.registrar_interacao(conn, NovaInteracao(**corpo()), atendente, "api")
            assert conn.execute("SELECT count(*) n FROM outbox").fetchone()["n"] == 1  # visível dentro
            raise RuntimeError("falha depois de gravar")
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 0
    assert sql.execute("SELECT count(*) n FROM outbox").fetchone()["n"] == 0
    assert sql.execute("SELECT count(*) n FROM protocolo_sequencias").fetchone()["n"] == 0


def test_falha_na_outbox_desfaz_interacao(app, criar_token, sql):
    """Se o INSERT na outbox falha, a interação também não é gravada (mesma transação)."""
    from fastapi.testclient import TestClient

    t = criar_token()
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        _falha_outbox(client, t, sql)


def _falha_outbox(client, t, sql):
    sql.execute("REVOKE INSERT ON outbox FROM crm_app")
    try:
        r = client.post("/api/v1/interacoes", json=corpo(), headers={**auth(t), "Idempotency-Key": "falha-outbox"})
    finally:
        sql.execute("GRANT INSERT ON outbox TO crm_app")
    assert r.status_code == 500 and r.headers["content-type"].startswith("application/problem+json")
    assert sql.execute("SELECT count(*) n FROM interacoes").fetchone()["n"] == 0
    assert sql.execute("SELECT count(*) n FROM idempotencia").fetchone()["n"] == 0
    # depois de restaurado, a mesma chave funciona normalmente
    assert client.post("/api/v1/interacoes", json=corpo(),
                       headers={**auth(t), "Idempotency-Key": "falha-outbox"}).status_code == 201


# --------------------------------------------------------------------------- openapi
def test_openapi_tem_security_scheme_e_exemplos(client):
    o = client.get("/openapi.json").json()
    assert o["components"]["securitySchemes"]["TokenCRM"]["scheme"] == "bearer"
    paths = o["paths"]
    for p in ("/api/v1/moradores", "/api/v1/moradores/{morador_id}/interacoes", "/api/v1/interacoes",
              "/api/v1/motivos"):
        assert p in paths
    post = paths["/api/v1/interacoes"]["post"]
    assert {"TokenCRM": []} in post["security"]
    assert "422" in post["responses"] and "429" in post["responses"]
    assert o["components"]["schemas"]["NovaInteracao"]["examples"]
    assert not any(p.startswith("/login") for p in paths)  # UI fora do schema
    assert client.get("/docs").status_code == 200


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}
