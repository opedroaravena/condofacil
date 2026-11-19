import json
import random
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection

from financeiro import calculo, febraban
from financeiro.codigo_barras_svg import _larguras, decodificar, svg
from tests import fabrica as f


# --- FEBRABAN -------------------------------------------------------------------
def test_boleto_itau_de_referencia():
    """Caso de teste do pyboleto (implementação independente, Itaú carteira 109)."""
    b = febraban.gerar("341", "109", "0293", "01328", "157", date(2009, 10, 19), Decimal("29.80"))
    assert b.codigo_barras == "34199439500000029801090000015710293013280000"
    assert b.linha_digitavel == "34191.09008 00015.710296 30132.800001 9 43950000002980"


def test_fator_vencimento_regra_nova():
    assert febraban.fator_vencimento(date(2000, 7, 3)) == "1000"
    assert febraban.fator_vencimento(date(2025, 2, 21)) == "9999"
    assert febraban.fator_vencimento(date(2025, 2, 22)) == "1000"   # recomeça
    assert febraban.fator_vencimento(date(2025, 2, 23)) == "1001"
    assert febraban.fator_vencimento(date(2026, 11, 19)) == f"{1000 + (date(2026, 11, 19) - date(2025, 2, 22)).days}"
    assert febraban.data_do_fator(1000, date(2026, 1, 1)) == date(2025, 2, 22)


def test_modulos():
    assert febraban.modulo10("341910900") == 8      # 1º campo do caso de referência
    assert febraban.modulo11_geral("3419439500000029801090000015710293013280000") == 9


def test_propriedades_dos_dvs_e_ida_e_volta():
    rnd = random.Random(42)
    for _ in range(500):
        venc = date(2025, 2, 22) + timedelta(days=rnd.randint(0, 8000))
        valor = Decimal(rnd.randint(1, 99999999)) / 100
        b = febraban.gerar("341", "109", f"{rnd.randint(1, 9999):04d}", f"{rnd.randint(1, 99999):05d}",
                           f"{rnd.randint(1, 99999999):08d}", venc, valor)
        cb = b.codigo_barras
        assert len(cb) == 44 and febraban.codigo_barras_valido(cb)
        assert cb[:4] == "3419" and cb[5:9] == febraban.fator_vencimento(venc)
        assert int(cb[9:19]) == int(valor * 100)
        assert len(b.linha_digitavel) == 54
        assert febraban.codigo_barras_da_linha(b.linha_digitavel) == cb
        # alterar um dígito invalida o DV geral, exceto quando os dois restos caem na
        # faixa que a FEBRABAN colapsa em DV 1 (restos 0, 1 e 10)
        pos = rnd.choice([i for i in range(44) if i != 4])
        trocado = cb[:pos] + str((int(cb[pos]) + rnd.randint(1, 9)) % 10) + cb[pos + 1:]
        if febraban.codigo_barras_valido(trocado):
            assert cb[4] == "1"
    with pytest.raises(ValueError):
        febraban.codigo_barras_da_linha("34191.09008 00015.710297 30132.800001 9 43950000002980")


def test_campo_livre_itau():
    livre = febraban.campo_livre_itau("109", "12345678", "0293", "01328-1")
    assert len(livre) == 25 and livre.startswith("10912345678") and livre.endswith("000")
    assert livre[12:16] == "0293" and livre[16:21] == "01328"
    assert int(livre[11]) == febraban.modulo10("0293" + "01328" + "109" + "12345678")
    assert int(livre[21]) == febraban.modulo10("029301328")


def test_itf_svg_decodifica():
    cb = "34199439500000029801090000015710293013280000"
    assert decodificar(_larguras(cb, 1, 3)) == cb
    s = svg(cb)
    assert s.startswith("<svg")
    # barras: 2 de início + 5 por dígito (cada par tem 5 barras para o 1º dígito) + 2 de fim
    assert s.count("<rect") - 1 == 2 + 5 * 22 + 2  # 22 pares → 5 barras por par


# --- cálculo da 2ª via -------------------------------------------------------------
def test_calculo_multa_e_juros_pro_rata():
    sv = calculo.calcular(Decimal("500.00"), date(2026, 10, 10), date(2026, 11, 20), Decimal("2"), Decimal("1"))
    assert sv.dias_atraso == 41
    assert sv.multa == Decimal("10.00")
    assert sv.juros == Decimal("6.83")            # 500 × 1% / 30 × 41 = 6,8333
    assert sv.valor_atualizado == Decimal("516.83")


def test_calculo_sem_atraso_e_parametros_do_condominio():
    sv = calculo.calcular(Decimal("500.00"), date(2026, 12, 10), date(2026, 12, 10), Decimal("2"), Decimal("1"))
    assert (sv.multa, sv.juros, sv.dias_atraso) == (0, 0, 0)
    sv = calculo.calcular(Decimal("1234.56"), date(2026, 1, 10), date(2026, 1, 11), Decimal("1.5"), Decimal("0.5"))
    assert sv.multa == Decimal("18.52") and sv.juros == Decimal("0.21")


def test_vencimento_sugerido_pula_fim_de_semana():
    sab = date(2026, 11, 21)
    assert sab.weekday() == 5
    assert calculo.vencimento_sugerido(date(2026, 11, 18), date(2026, 10, 10), 3) == date(2026, 11, 23)
    assert calculo.vencimento_sugerido(date(2026, 11, 18), date(2026, 12, 10), 3) == date(2026, 12, 10)


# --- fluxo na tela --------------------------------------------------------------------
@pytest.fixture
def boleto_vencido(client):
    c = f.condominio()
    u = f.unidade(c, "12")
    m = f.morador("Carlos Devedor Santos")
    f.vinculo(m, u)
    hoje = f.hoje()
    venc = hoje - timedelta(days=40)
    bid = f.boleto(u, venc.replace(day=1), venc, "500.00")
    f.boleto(u, (hoje.replace(day=1) - timedelta(days=100)).replace(day=1), hoje - timedelta(days=100), "480.00",
             status="pago", pago_em=hoje - timedelta(days=99), valor_pago=Decimal("480.00"))
    uid = f.usuario("atendente1")
    f.logar(client, uid)
    return {"u": u, "b": bid, "uid": uid, "venc": venc}


def test_lista_boletos_com_vencido_derivado_e_composicao(client, boleto_vencido):
    html = client.get(f"/unidades/{boleto_vencido['u']}/boletos").content.decode()
    assert "vencido" in html and "(40 dias)" in html and "pago" in html
    assert "Taxa ordinária: R$ 450,00" in html and "Fundo de reserva: R$ 50,00" in html
    html = client.get(f"/unidades/{boleto_vencido['u']}/boletos?status=vencido").content.decode()
    assert "R$ 480,00" not in html


def test_emissao_segunda_via_completa(client, boleto_vencido, superdb):
    url = f"/boletos/{boleto_vencido['b']}/segunda-via"
    r = client.get(url)
    assert r.status_code == 200 and 'id="modal-2via"' in r.content.decode()
    venc_novo = f.hoje() + timedelta(days=2)
    # sem confirmado → página de confirmação (fallback sem JS); nada gravado ainda
    r = client.post(url, {"canal": "whatsapp", "vencimento_novo": venc_novo.isoformat()})
    assert r.status_code == 200 and "Confirmar emissão" in r.content.decode()
    assert f.outbox("boleto.segunda_via_emitida") == []
    r = client.post(url, {"canal": "whatsapp", "vencimento_novo": venc_novo.isoformat(), "confirmado": "True"})
    assert r.status_code == 302
    with connection.cursor() as cur:
        cur.execute("SELECT id, protocolo, multa, juros, dias_atraso, valor_atualizado, token_link, "
                    "link_expira_em - emitido_em FROM boleto_emissoes")
        eid, prot, multa, juros, dias, valor, token, validade = cur.fetchone()
    assert prot.startswith(f"SV-{f.hoje().year}-") and len(prot) == 14
    assert dias == 42 and multa == Decimal("10.00") and juros == Decimal("7.00") and valor == Decimal("517.00")
    assert validade == timedelta(hours=72)
    eventos = f.outbox("boleto.segunda_via_emitida")
    assert len(eventos) == 1
    payload = eventos[0][2] if isinstance(eventos[0][2], dict) else json.loads(eventos[0][2])
    assert eventos[0][1] == str(boleto_vencido["b"]) and payload["protocolo"] == prot
    assert payload["valor_atualizado"] == 517.0 and payload["canal"] == "whatsapp"
    # tela da emissão: linha digitável válida com o valor atualizado e o novo vencimento
    html = client.get(f"/emissoes/{eid}").content.decode()
    from financeiro.models import BoletoEmissao
    from financeiro.servicos import codigos_da_emissao
    cod = codigos_da_emissao(BoletoEmissao.objects.select_related("boleto__unidade__condominio").get(id=eid))
    assert cod.linha_digitavel in html and febraban.codigo_barras_valido(cod.codigo_barras)
    assert cod.codigo_barras[9:19] == "0000051700"
    assert cod.codigo_barras[5:9] == febraban.fator_vencimento(venc_novo)
    assert f"/boleto/{token}" in html
    # auditoria
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM auditoria WHERE acao = 'emitir_2via'")
        assert cur.fetchone()[0] == 1


def test_link_publico_pdf_downloads_e_expiracao(boleto_vencido, client):
    from django.test import Client
    url = f"/boletos/{boleto_vencido['b']}/segunda-via"
    client.post(url, {"canal": "telefone", "vencimento_novo": (f.hoje() + timedelta(days=1)).isoformat(),
                      "confirmado": "True"})
    with connection.cursor() as cur:
        cur.execute("SELECT id, token_link FROM boleto_emissoes")
        eid, token = cur.fetchone()
    anonimo = Client()
    r = anonimo.get(f"/boleto/{token}")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"
    pdf = r.content
    assert pdf.startswith(b"%PDF") and len(pdf) > 5000
    anonimo.get(f"/boleto/{token}")
    with connection.cursor() as cur:
        cur.execute("SELECT downloads FROM boleto_emissoes WHERE id = %s", [eid])
        assert cur.fetchone()[0] == 2
        cur.execute("UPDATE boleto_emissoes SET link_expira_em = now() - interval '1 second' WHERE id = %s", [eid])
    r = anonimo.get(f"/boleto/{token}")
    assert r.status_code == 404 and "Link inválido ou expirado" in r.content.decode()
    assert anonimo.get("/boleto/nao-e-uuid").status_code == 404
    with connection.cursor() as cur:
        cur.execute("SELECT downloads FROM boleto_emissoes WHERE id = %s", [eid])
        assert cur.fetchone()[0] == 2
    # PDF interno (logado) continua disponível e não conta download
    assert client.get(f"/emissoes/{eid}/pdf").content.startswith(b"%PDF")


def test_segunda_via_validacoes(client, boleto_vencido):
    url = f"/boletos/{boleto_vencido['b']}/segunda-via"
    r = client.post(url, {"canal": "", "vencimento_novo": (f.hoje() - timedelta(days=1)).isoformat(),
                          "confirmado": "True"})
    assert r.status_code == 400 and "Verifique os campos destacados" in r.content.decode()
    with connection.cursor() as cur:
        cur.execute("SELECT id FROM boletos WHERE status = 'pago'")
        pago = cur.fetchone()[0]
    assert client.get(f"/boletos/{pago}/segunda-via").status_code == 409


# Regressão: boletos reais do seed (implementação independente em seed/seed/febraban.py).
# Os dois geradores precisam concordar, senão a 2ª via de um boleto do seed sai com outro código.
import pytest as _pytest  # noqa: E402
from datetime import date as _date  # noqa: E402
from decimal import Decimal as _D  # noqa: E402
from financeiro import febraban as _fb  # noqa: E402


@_pytest.mark.parametrize("banco,cart,ag,conta,nn,venc,valor,esperado", [
    ("341", "109", "8403", "70925-9", "109/10000001-9", _date(2025, 12, 10), _D("1088.08"),
     "34193129100001088081091000000198403709259000"),
    ("237", "09", "5755", "3983300-3", "09/00010000039-6", _date(2025, 12, 10), _D("643.32"),
     "23796129100000643325755090001000003939833000"),
])
def test_codigo_barras_bate_com_seed(banco, cart, ag, conta, nn, venc, valor, esperado):
    b = _fb.gerar(banco, cart, ag, conta, nn, venc, valor)
    assert b.codigo_barras == esperado
    assert _fb.codigo_barras_valido(b.codigo_barras)
