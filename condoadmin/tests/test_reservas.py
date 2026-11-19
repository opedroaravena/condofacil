import json
from datetime import time, timedelta

import pytest
from django.db import connection

from tests import fabrica as f


@pytest.fixture
def cen(client):
    c = f.condominio()
    u1, u2, u3 = f.unidade(c, "11"), f.unidade(c, "12"), f.unidade(c, "13")
    m1, m2, m3 = f.morador("Morador Um da Silva"), f.morador("Morador Dois Souza"), f.morador("Morador Tres Lima")
    f.vinculo(m1, u1), f.vinculo(m2, u2), f.vinculo(m3, u3)
    e = f.espaco(c)
    uid = f.usuario("atendente1")
    f.logar(client, uid)
    dia = f.hoje() + timedelta(days=7)
    return {"c": c, "u": [u1, u2, u3], "m": [m1, m2, m3], "e": e, "dia": dia, "uid": uid}


def _reservar(client, cen, i=0, inicio="14:00", fim="18:00", dia=None, acao="reservar", convidados=0):
    dia = dia or cen["dia"]
    return client.post(f"/reservas/espacos/{cen['e']}/dia/{dia.isoformat()}", {
        "vinculo": f"{cen['u'][i]}:{cen['m'][i]}", "inicio": inicio, "fim": fim,
        "convidados": convidados, "acao": acao})


def _reservas():
    with connection.cursor() as cur:
        cur.execute("SELECT id, unidade_id, status, inicio FROM reservas ORDER BY id")
        return cur.fetchall()


def test_reserva_ok_com_protocolo_e_evento(client, cen):
    r = _reservar(client, cen)
    assert r.status_code == 302
    with connection.cursor() as cur:
        cur.execute("SELECT protocolo FROM reservas")
        assert cur.fetchone()[0].startswith("RS-")
    assert len(f.outbox("reserva.criada")) == 1


@pytest.mark.parametrize("kw,msg", [
    ({"dia_offset": 1}, "antecedência mínima de 48 h"),
    ({"dia_offset": 90}, "até 60 dias"),
    ({"inicio": "07:00", "fim": "10:00"}, "Fora do horário"),
    ({"inicio": "10:00", "fim": "22:30"}, "Fora do horário"),
    ({"inicio": "10:00", "fim": "17:00"}, "Duração máxima de 6 h"),
    ({"convidados": 80}, "Capacidade máxima"),
    ({"inicio": "15:00", "fim": "14:00"}, "término deve ser depois"),
])
def test_regras(client, cen, kw, msg):
    dia = cen["dia"] if "dia_offset" not in kw else f.hoje() + timedelta(days=kw.pop("dia_offset"))
    r = _reservar(client, cen, dia=dia, **kw)
    assert r.status_code == 422 and msg in r.content.decode()
    assert _reservas() == []


def test_limite_mensal_por_unidade(client, cen):
    d = cen["dia"]
    assert _reservar(client, cen, dia=d, inicio="08:00", fim="10:00").status_code == 302
    assert _reservar(client, cen, dia=d, inicio="10:00", fim="12:00").status_code == 302
    r = _reservar(client, cen, dia=d, inicio="12:00", fim="14:00")
    assert r.status_code == 422 and "Limite de 2 reserva(s) por mês" in r.content.decode()


def test_bloqueio_de_inadimplente(client, cen):
    hoje = f.hoje()
    venc = hoje - timedelta(days=31)
    f.boleto(cen["u"][0], venc.replace(day=1), venc)
    r = _reservar(client, cen)
    assert r.status_code == 422 and "boleto vencido há mais de 30 dias" in r.content.decode()
    # vencido há 20 dias não bloqueia
    venc2 = hoje - timedelta(days=20)
    f.boleto(cen["u"][1], venc2.replace(day=1), venc2)
    assert _reservar(client, cen, i=1).status_code == 302


def test_morador_sem_vinculo_com_a_unidade(client, cen):
    # pela tela, um par unidade:morador forjado nem passa na validação do select
    r = client.post(f"/reservas/espacos/{cen['e']}/dia/{cen['dia'].isoformat()}", {
        "vinculo": f"{cen['u'][0]}:{cen['m'][1]}", "inicio": "14:00", "fim": "16:00", "convidados": 0})
    assert r.status_code == 400 and "Verifique os campos destacados" in r.content.decode()
    # e o serviço também recusa (defesa em profundidade)
    from types import SimpleNamespace

    from contas.models import Usuario
    from reservas import servicos
    req = SimpleNamespace(usuario=Usuario.objects.get(id=cen["uid"]), META={})
    with pytest.raises(servicos.ReservaRecusada) as e:
        servicos.criar_reserva(req, cen["e"], cen["u"][0], cen["m"][1], cen["dia"], time(14), time(16))
    assert any("vínculo ativo" in x for x in e.value.erros)


def test_conflito_pelo_exclude_oferece_lista_de_espera_e_promove(client, cen):
    from django.test import Client
    assert _reservar(client, cen, 0, "14:00", "18:00").status_code == 302
    # segunda "aba": horário sobreposto cai no EXCLUDE
    aba2 = f.logar(Client(), cen["uid"])
    r = _reservar(aba2, cen, 1, "16:00", "20:00")
    html = r.content.decode()
    assert r.status_code == 409 and "Horário já reservado" in html and 'value="lista_espera"' in html
    assert len(_reservas()) == 1
    # entra na fila; a terceira unidade também
    r = _reservar(aba2, cen, 1, "16:00", "20:00", acao="lista_espera")
    assert r.status_code == 302
    assert _reservar(aba2, cen, 2, "15:00", "17:00", acao="lista_espera").status_code == 302
    # repetir a mesma unidade/horário na fila é recusado
    r = _reservar(aba2, cen, 1, "16:00", "20:00", acao="lista_espera")
    assert r.status_code == 422 and "já está na lista de espera" in r.content.decode()
    assert len(f.outbox("reserva.lista_espera_entrada")) == 2

    # cancelar a primeira promove o primeiro da fila (unidade 2), na mesma transação
    rid = _reservas()[0][0]
    r = client.post(f"/reservas/{rid}/cancelar", {"motivo": "Desistiu da festa"}, follow=True)
    assert "foi promovido" in r.content.decode()
    res = _reservas()
    assert res[0][2] == "cancelada"
    assert res[1][1] == cen["u"][1] and res[1][2] == "confirmada" and res[1][3] == time(16)
    with connection.cursor() as cur:
        cur.execute("SELECT unidade_id, status, reserva_id FROM lista_espera ORDER BY id")
        fila = cur.fetchall()
    assert fila[0] == (cen["u"][1], "promovida", res[1][0])
    assert fila[1] == (cen["u"][2], "aguardando", None)     # 15–17 conflita com a promovida 16–20
    tipos = [e[0] for e in f.outbox()]
    assert "reserva.status_alterado" in tipos and "reserva.lista_espera_promovida" in tipos
    st = [json.loads(e[2]) if isinstance(e[2], str) else e[2] for e in f.outbox("reserva.status_alterado")]
    assert st[0]["status_novo"] == "cancelada" and st[0]["motivo"] == "Desistiu da festa"


def test_promocao_pula_quem_nao_passa_nas_regras(client, cen):
    from django.test import Client
    _reservar(client, cen, 0, "14:00", "18:00")
    _reservar(client, cen, 1, "14:00", "18:00", acao="lista_espera")
    _reservar(client, cen, 2, "14:00", "18:00", acao="lista_espera")
    # a unidade 2 ficou inadimplente depois de entrar na fila
    venc = f.hoje() - timedelta(days=45)
    f.boleto(cen["u"][1], venc.replace(day=1), venc)
    rid = _reservas()[0][0]
    client.post(f"/reservas/{rid}/cancelar", {"motivo": "Cancelado pelo morador"})
    res = _reservas()
    assert res[1][1] == cen["u"][2] and res[1][2] == "confirmada"
    with connection.cursor() as cur:
        cur.execute("SELECT status FROM lista_espera ORDER BY id")
        assert [x[0] for x in cur.fetchall()] == ["aguardando", "promovida"]
    _ = Client


def test_cancelamento_exige_antecedencia(client, cen, superdb):
    _reservar(client, cen)
    rid = _reservas()[0][0]
    # forja uma reserva para daqui a 10 h (cancelamento mínimo 24 h)
    superdb.execute("UPDATE reservas SET data = (now() AT TIME ZONE 'America/Sao_Paulo' + interval '10 hours')::date, "
                    "inicio = '00:00', fim = '23:59' WHERE id = %s", [rid])
    superdb.execute("UPDATE espacos_comuns SET horario_abertura = '00:00', horario_fechamento = '23:59'")
    with connection.cursor() as cur:
        cur.execute("SELECT data FROM reservas WHERE id = %s", [rid])
    r = client.post(f"/reservas/{rid}/cancelar", {"motivo": "tarde demais"}, follow=True)
    html = r.content.decode()
    with connection.cursor() as cur:
        cur.execute("SELECT status FROM reservas WHERE id = %s", [rid])
        status = cur.fetchone()[0]
    # o início ficou entre 0 e 24 h no futuro OU no passado: ambos impedem o cancelamento
    assert status == "confirmada" and "Cancelamento exige antecedência mínima de 24 h" in html


def test_calendario_livre_parcial_lotado(client, cen):
    d = cen["dia"]
    _reservar(client, cen, 0, "08:00", "14:00", dia=d)
    _reservar(client, cen, 1, "14:00", "20:00", dia=d)
    _reservar(client, cen, 2, "10:00", "12:00", dia=d + timedelta(days=1) if (d + timedelta(days=1)).month == d.month
              else d - timedelta(days=1))
    from reservas.models import Espaco
    from reservas.servicos import ocupacao_do_mes
    oc = ocupacao_do_mes(Espaco.objects.get(id=cen["e"]), d.year, d.month)
    assert oc[d]["situacao"] == "parcial"           # sobra 20h–22h (2 h)
    _reservar(client, cen, 2, "20:00", "22:00", dia=d) if False else None
    with connection.cursor() as cur:
        cur.execute("UPDATE reservas SET fim = '22:00' WHERE inicio = '14:00'")
    oc = ocupacao_do_mes(Espaco.objects.get(id=cen["e"]), d.year, d.month)
    assert oc[d]["situacao"] == "lotado"
    html = client.get(f"/reservas/espacos/{cen['e']}?mes={d:%Y-%m}").content.decode()
    assert "lotado" in html and "parcial" in html and "livre" in html
