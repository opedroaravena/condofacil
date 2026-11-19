from datetime import timedelta
from decimal import Decimal

from django.db import connection

from tests import fabrica as f


def test_relatorio_mensal_html_e_pdf(client):
    c = f.condominio()
    u1, u2 = f.unidade(c, "1"), f.unidade(c, "2")
    hoje = f.hoje()
    comp = (hoje.replace(day=1) - timedelta(days=1)).replace(day=1)   # mês passado
    venc = comp.replace(day=10)
    f.boleto(u1, comp, venc, "600.00", status="pago", pago_em=venc, valor_pago=Decimal("600.00"))
    f.boleto(u2, comp, venc, "400.00")                                 # vencido
    e = f.espaco(c)
    uid = f.usuario("atendente1")
    with connection.cursor() as cur:
        cur.execute("SELECT id FROM subcategorias_chamado WHERE nome = 'Elevador parado'")
        sid = cur.fetchone()[0]
        criado = f"{comp.isoformat()} 10:00-03"
        cur.execute("INSERT INTO chamados (condominio_id, subcategoria_id, descricao, prioridade, canal_origem, "
                    "aberto_por, criado_em, protocolo, prazo_sla) VALUES (%s,%s,%s,'urgente','telefone',%s,%s,NULL,NULL)",
                    [c, sid, "Elevador social parado no 3º andar desde cedo.", uid, criado])
        m = f.morador("Fulana de Tal Reserva")
        f.vinculo(m, u1)
        cur.execute("INSERT INTO reservas (espaco_id, unidade_id, morador_id, data, inicio, fim, criado_por, protocolo) "
                    "VALUES (%s,%s,%s,%s,'10:00','14:00',%s,NULL)", [e, u1, m, comp.replace(day=15), uid])
    # atendente não acessa; gestor fora da carteira não vê o condomínio
    f.logar(client, uid)
    assert client.get("/relatorios/mensal").status_code == 403
    from django.test import Client
    g = f.logar(Client(), f.usuario("gestor1", "gestor", condominios=[c]))
    r = g.get("/relatorios/mensal", {"condominio": c, "mes": f"{comp:%Y-%m}"})
    html = r.content.decode()
    assert r.status_code == 200
    assert "R$ 1.000,00" in html and "R$ 600,00" in html and "R$ 400,00" in html and "40,0%" in html
    assert "Elevadores" in html and "Salão de festas" in html
    r = g.get("/relatorios/mensal", {"condominio": c, "mes": f"{comp:%Y-%m}", "formato": "pdf"})
    assert r["Content-Type"] == "application/pdf" and r.content.startswith(b"%PDF")
    outro = f.condominio()
    assert g.get("/relatorios/mensal", {"condominio": outro, "mes": f"{comp:%Y-%m}"}).status_code == 400
