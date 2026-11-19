import pytest
from django.db import connection

from cadastro.normalizacao import cpf_valido, normalizar_cpf, normalizar_telefone
from tests import fabrica as f


@pytest.mark.parametrize("entrada", [
    "(11) 98765-4321", "11987654321", "+55 11 98765-4321", "+5511987654321", "5511987654321",
    "011 98765-4321", "0xx11 98765-4321", "00 55 11 98765-4321", " 11 9 8765 4321 ",
])
def test_telefone_varios_formatos(entrada):
    assert normalizar_telefone(entrada) == "5511987654321"


@pytest.mark.parametrize("entrada,esperado", [
    ("(21) 3222-1234", "552132221234"),
    ("55 99123-4567", "5555991234567"),      # DDD 55 (RS)
    ("+55 (55) 3222-1234", "555532221234"),
    ("98765-4321", None),                     # sem DDD
    ("(11) 1234-5678", None),                 # fixo não começa com 1
    ("(01) 98765-4321", None),                # DDD inválido
    ("", None), ("abc", None),
])
def test_telefone_casos(entrada, esperado):
    assert normalizar_telefone(entrada) == esperado


def test_cpf():
    assert cpf_valido("52998224725")
    assert not cpf_valido("52998224724")
    assert not cpf_valido("11111111111")
    assert normalizar_cpf("529.982.247-25") == "52998224725"
    assert normalizar_cpf("529982247-25") == "52998224725"
    assert normalizar_cpf("529.982.247-26") is None


def test_cpf_python_igual_ao_dominio_do_banco():
    with connection.cursor() as cur:
        for i in range(200):
            c = f.cpf(i)
            cur.execute("SELECT cpf_valido(%s)", [c])
            assert cur.fetchone()[0] is True and cpf_valido(c)
            errado = c[:10] + str((int(c[10]) + 1) % 10)
            cur.execute("SELECT cpf_valido(%s)", [errado])
            assert cur.fetchone()[0] is cpf_valido(errado) is False


@pytest.fixture
def cenario(client):
    c = f.condominio()
    b = f.bloco(c, "B")
    u = f.unidade(c, "302", b)
    m = f.morador("Joana Pereira Lima", cpf_="52998224725", telefones=["5511987654321"])
    f.vinculo(m, u)
    f.logar(client, f.usuario("atendente1"))
    return {"c": c, "b": b, "u": u, "m": m}


@pytest.mark.parametrize("tel", ["(11) 98765-4321", "11987654321", "+55 11 98765-4321"])
def test_busca_por_telefone_tres_formatos_mesmo_morador(client, cenario, tel):
    r = client.get("/moradores/buscar", {"tipo": "telefone", "telefone": tel})
    html = r.content.decode()
    assert r.status_code == 200
    assert f'/moradores/{cenario["m"]}' in html and "1 registro" in html


def test_busca_cpf_com_e_sem_mascara_e_dv_invalido(client, cenario):
    for v in ("529.982.247-25", "52998224725"):
        assert "Joana Pereira Lima" in client.get("/moradores/buscar", {"tipo": "cpf", "cpf": v}).content.decode()
    r = client.get("/moradores/buscar", {"tipo": "cpf", "cpf": "529.982.247-24"})
    html = r.content.decode()
    assert r.status_code == 400
    assert "Verifique os campos destacados" in html and 'aria-invalid="true"' in html and "campo-erro" in html


def test_busca_por_unidade(client, cenario):
    r = client.get("/moradores/buscar", {"tipo": "unidade", "condominio": cenario["c"], "bloco": "b", "numero": "302"})
    assert "Joana Pereira Lima" in r.content.decode()
    r = client.get("/moradores/buscar", {"tipo": "unidade", "condominio": cenario["c"], "bloco": "A", "numero": "302"})
    assert "Joana Pereira Lima" not in r.content.decode()
    r = client.get("/moradores/buscar", {"tipo": "unidade", "condominio": "", "numero": ""})
    assert r.status_code == 400


def test_paginacao_de_20(client):
    c = f.condominio()
    u = f.unidade(c)
    for i in range(45):
        f.vinculo(f.morador(f"Silva Morador {i:02d}"), u, "dependente", resp=False)
    f.logar(client, f.usuario("atendente1"))
    r1 = client.get("/moradores/buscar", {"tipo": "nome", "nome": "silva"}).content.decode()
    assert r1.count("/moradores/") - r1.count("/moradores/buscar") == 20
    assert "Página 1 de 3 (45 registros)" in r1
    r3 = client.get("/moradores/buscar", {"tipo": "nome", "nome": "silva", "pagina": 3}).content.decode()
    assert r3.count("Silva Morador") == 5


def test_ficha_audita_visualizacao(client, cenario):
    r = client.get(f"/moradores/{cenario['m']}")
    assert r.status_code == 200
    html = r.content.decode()
    assert "529.982.247-25" in html and "+55 (11) 98765-4321" in html and "Bloco B · 302" in html
    with connection.cursor() as cur:
        cur.execute("SELECT entidade, entidade_id FROM auditoria WHERE acao = 'ver_morador'")
        assert cur.fetchall() == [("morador", cenario["m"])]
