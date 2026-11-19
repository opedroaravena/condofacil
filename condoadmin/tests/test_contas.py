import json
import time

import pyotp
from django.conf import settings
from django.db import connection

from contas import totp
from tests import fabrica as f


def _login(client, login, senha=f.SENHA):
    return client.post("/login", {"login": login, "senha": senha})


def _auditoria(acao):
    with connection.cursor() as cur:
        cur.execute("SELECT usuario_id, detalhes FROM auditoria WHERE acao = %s ORDER BY id", [acao])
        return cur.fetchall()


def test_hash_no_formato_do_contrato():
    import argon2

    from contas.senhas import gerar_hash, verificar
    h = gerar_hash("x")
    assert h.startswith("argon2$argon2id$v=19$m=19456,t=2,p=1$")
    # interoperável com o argon2-cffi puro (como o seed gera)
    externo = "argon2" + argon2.PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1).hash("y")
    assert verificar("y", externo) and not verificar("z", externo)


def test_hash_antigo_e_refeito_no_login(client):
    import argon2
    uid = f.usuario("atendente9")
    antigo = "argon2" + argon2.PasswordHasher(time_cost=2, memory_cost=102400, parallelism=8).hash(f.SENHA)
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET senha_hash = %s WHERE id = %s", [antigo, uid])
    assert _login(client, "atendente9").status_code == 302
    with connection.cursor() as cur:
        cur.execute("SELECT senha_hash FROM usuarios WHERE id = %s", [uid])
        novo = cur.fetchone()[0]
    assert novo.startswith("argon2$argon2id$v=19$m=19456,t=2,p=1$")
    assert len(_auditoria("senha_rehash")) == 1
    # e continua entrando com a mesma senha
    from django.test import Client
    assert _login(Client(), "atendente9").status_code == 302


def test_login_ok_atendente_e_auditoria(client):
    uid = f.usuario("atendente1")
    r = _login(client, "atendente1")
    assert r.status_code == 302 and r["Location"] == "/"
    assert client.get("/").status_code == 200
    assert _auditoria("login_ok")[0][0] == uid
    with connection.cursor() as cur:
        cur.execute("SELECT ultimo_login IS NOT NULL FROM usuarios WHERE id = %s", [uid])
        assert cur.fetchone()[0]


def test_login_case_insensitive(client):
    f.usuario("atendente2")
    assert _login(client, "ATENDENTE2").status_code == 302


def test_mensagem_generica_para_senha_errada_e_login_inexistente(client):
    f.usuario("atendente1")
    r1 = _login(client, "atendente1", "errada")
    r2 = _login(client, "naoexiste", "errada")
    for r in (r1, r2):
        assert r.status_code == 401
        assert "Usuário ou senha inválidos" in r.content.decode()
    falhas = _auditoria("login_falha")
    assert len(falhas) == 2
    assert falhas[1][0] is None  # login inexistente: sem usuario_id


def test_bloqueio_apos_5_falhas(client):
    uid = f.usuario("atendente1")
    for _ in range(5):
        r = _login(client, "atendente1", "errada")
        assert "Usuário ou senha inválidos" in r.content.decode()
    with connection.cursor() as cur:
        cur.execute("SELECT bloqueado_ate > now() + interval '14 minutes', bloqueado_ate < now() + interval '16 minutes' "
                    "FROM usuarios WHERE id = %s", [uid])
        assert cur.fetchone() == (True, True)
    assert len(_auditoria("login_bloqueado")) == 1
    # mesmo com a senha certa, continua bloqueado e a mensagem é a mesma
    r = _login(client, "atendente1")
    assert r.status_code == 401 and "Usuário ou senha inválidos" in r.content.decode()
    # passado o bloqueio, entra e zera o contador
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET bloqueado_ate = now() - interval '1 second' WHERE id = %s", [uid])
    assert _login(client, "atendente1").status_code == 302
    with connection.cursor() as cur:
        cur.execute("SELECT tentativas_falhas, bloqueado_ate FROM usuarios WHERE id = %s", [uid])
        assert cur.fetchone() == (0, None)


def test_gestor_cadastra_totp_no_primeiro_login(client):
    uid = f.usuario("gestor1", "gestor")
    r = _login(client, "gestor1")
    assert r.status_code == 302 and r["Location"] == "/login/totp/cadastro"
    # ainda não autenticado
    assert client.get("/moradores/buscar").status_code == 302
    r = client.get("/login/totp/cadastro")
    html = r.content.decode()
    assert "<svg" in html and "QR code" in html
    segredo = client.session["totp_pendente"]
    segredo = totp.decifrar(segredo)
    assert len(segredo) == 32
    r = client.post("/login/totp/cadastro", {"codigo": "000000"})
    assert r.status_code == 401
    r = client.post("/login/totp/cadastro", {"codigo": pyotp.TOTP(segredo).now()})
    assert r.status_code == 302
    assert client.get("/moradores/buscar").status_code == 200
    with connection.cursor() as cur:
        cur.execute("SELECT totp_ativo, totp_secret FROM usuarios WHERE id = %s", [uid])
        ativo, cifrado = cur.fetchone()
    assert ativo and segredo not in cifrado and totp.decifrar(cifrado) == segredo
    assert len(_auditoria("totp_ativado")) == 1


def test_gestor_com_totp_ativo_precisa_do_codigo(client):
    uid = f.usuario("gestor1", "gestor")
    segredo = pyotp.random_base32()
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET totp_secret = %s, totp_ativo = true WHERE id = %s",
                    [totp.cifrar(segredo), uid])
    r = _login(client, "gestor1")
    assert r["Location"] == "/login/totp"
    assert client.post("/login/totp", {"codigo": "123456"}).status_code == 401
    r = client.post("/login/totp", {"codigo": pyotp.TOTP(segredo).now()})
    assert r.status_code == 302
    assert client.get("/").status_code == 200
    detalhes = _auditoria("login_ok")[0][1]
    detalhes = json.loads(detalhes) if isinstance(detalhes, str) else detalhes
    assert detalhes["metodo"] == "senha+totp"


def test_falhas_de_totp_tambem_bloqueiam(client):
    uid = f.usuario("gestor1", "gestor")
    with connection.cursor() as cur:
        cur.execute("UPDATE usuarios SET totp_secret = %s, totp_ativo = true WHERE id = %s",
                    [totp.cifrar(pyotp.random_base32()), uid])
    _login(client, "gestor1")
    for _ in range(5):
        client.post("/login/totp", {"codigo": "000000"})
    with connection.cursor() as cur:
        cur.execute("SELECT bloqueado_ate > now() FROM usuarios WHERE id = %s", [uid])
        assert cur.fetchone()[0]


def test_logout_invalida_sessao(client):
    f.usuario("atendente1")
    _login(client, "atendente1")
    chave = client.session.session_key
    assert client.get("/logout").status_code == 405  # só POST (CSRF)
    r = client.post("/logout")
    assert r.status_code == 302
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM django_session WHERE session_key = %s", [chave])
        assert cur.fetchone()[0] == 0
    assert client.get("/moradores/buscar").status_code == 302
    assert len(_auditoria("logout")) == 1


def test_sessao_expira_por_inatividade(client):
    uid = f.usuario("atendente1")
    f.logar(client, uid)
    assert client.get("/").status_code == 200
    s = client.session
    s["ultimo_acesso"] = int(time.time()) - settings.SESSION_COOKIE_AGE - 5
    s.save()
    r = client.get("/moradores/buscar")
    assert r.status_code == 302 and r["Location"].startswith("/login")
    assert settings.SESSION_COOKIE_AGE == 1800 and settings.SESSION_SAVE_EVERY_REQUEST


def test_sem_login_redireciona_e_healthz_publico(client):
    r = client.get("/chamados/")
    assert r.status_code == 302 and r["Location"] == "/login?next=%2Fchamados%2F"
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_prestador_nao_acessa_cadastro(client):
    p = f.prestador()
    uid = f.usuario("prestador1", "prestador", prestador_id=p)
    f.logar(client, uid)
    assert client.get("/moradores/buscar?tipo=nome&nome=Mar").status_code == 403
    assert client.get("/").status_code == 302  # vai para a lista de chamados


def test_gestor_so_ve_a_carteira(client):
    c1, c2 = f.condominio(), f.condominio()
    u1, u2 = f.unidade(c1), f.unidade(c2)
    m1 = f.morador("Ana Carteira Um")
    m2 = f.morador("Ana Fora Da Carteira")
    f.vinculo(m1, u1)
    f.vinculo(m2, u2)
    g = f.usuario("gestor1", "gestor", condominios=[c1])
    f.logar(client, g)
    r = client.get("/moradores/buscar", {"tipo": "nome", "nome": "Ana"})
    html = r.content.decode()
    assert "Ana Carteira Um" in html and "Ana Fora Da Carteira" not in html
    assert client.get(f"/moradores/{m1}").status_code == 200
    assert client.get(f"/moradores/{m2}").status_code == 404
    assert client.get(f"/unidades/{u2}/boletos").status_code == 404
