"""Handlers: mapeamento puro (sem banco) e aplicação real no schema analítico
(pipeline/sql/*.sql aplicado em pipe_analytics; pulado se o banco não existir)."""
from datetime import timedelta
from decimal import Decimal

import pytest

from pipeline.handlers import boletos, chamados, handler_para, interacoes, reservas
from pipeline.handlers.comum import PayloadInvalido

from .conftest import T0, evento, snapshot_chamado, transicao

H = timedelta(hours=1)


# ------------------------------------------------------------------ mapeamento puro
def test_linha_fato_criado_usa_snapshot_e_ocorrido_em():
    ev = evento("chamado.criado", snapshot_chamado())
    f = chamados.linha_fato(ev)
    assert f["status_atual"] == "aberto" and f["ultimo_evento_em"] == T0 and f["vence_empate"] is False
    assert f["categoria"] == "Hidráulica" and f["prazo_sla"] == "2026-03-02T13:00:00-03:00"


def test_linha_fato_status_alterado_usa_status_novo():
    ev = transicao("aberto", "em_triagem", T0 + H)
    f = chamados.linha_fato(ev)
    assert f["status_atual"] == "em_triagem" and f["vence_empate"] is True
    t = chamados.linha_transicao(ev)
    assert (t["status_anterior"], t["status_novo"], t["ocorrido_em"]) == ("aberto", "em_triagem", T0 + H)


def test_payload_sem_campo_obrigatorio():
    with pytest.raises(PayloadInvalido):
        chamados.linha_fato(evento("chamado.criado", snapshot_chamado(categoria=None)))


def test_registro_de_handlers():
    assert handler_para("chamado.criado") is chamados.aplicar
    assert handler_para("reserva.lista_espera_promovida") is reservas.aplicar_lista_espera
    assert handler_para("interacao.registrada") is interacoes.aplicar
    assert handler_para("morador.atualizado") is None


def test_linha_interacao():
    ev = evento("interacao.registrada", {
        "interacao_id": "0b8d3c1e-2f4a-4c55-9a51-2f0f6c1b9e10", "protocolo": "AT-2026-0000001",
        "morador_id": None, "morador_ref_condoadmin": None, "condominio_codigo": None, "canal": "telefone",
        "direcao": "entrada", "motivo_codigo": "OUTROS", "motivo_grupo": "outros", "resultado": "resolvido",
        "atendente_id": "a6c0b5d4-0000-4000-8000-000000000001", "atendente_nome": "Ana Souza",
        "referencia_externa": None, "iniciado_em": "2026-03-02T09:00:00-03:00",
        "finalizado_em": "2026-03-02T09:05:12-03:00", "origem": "api"}, source="crm")
    row = interacoes.linha(ev)
    assert row["morador_identificado"] is False and row["duracao_seg"] == 312 and row["atendente"] == "Ana Souza"


def test_linha_segunda_via_decimal():
    ev = evento("boleto.segunda_via_emitida", {
        "emissao_id": 1, "protocolo": "SV-2026-000001", "boleto_id": 9, "condominio_id": 7,
        "condominio_codigo": "CF007", "condominio_nome": "Residencial Ipê", "unidade_id": 70,
        "competencia": "2026-02-01", "vencimento_original": "2026-02-10", "vencimento_novo": "2026-03-05",
        "valor_original": 850.10, "valor_atualizado": 875.33, "dias_atraso": 20, "canal": "whatsapp",
        "usuario_id": 1})
    row = boletos.linha(ev)
    assert row["valor_atualizado"] == Decimal("875.33") and row["dias_atraso"] == 20


def test_lista_espera_status():
    d = {"lista_espera_id": 1, "espaco_id": 3, "unidade_id": 70, "data": "2026-03-10", "inicio": "10:00:00",
         "fim": "14:00:00", "status": "aguardando", "reserva_id": None}
    assert reservas.linha_lista_espera(evento("reserva.lista_espera_entrada", d))["status"] == "aguardando"


# ------------------------------------------------------------------ aplicação no banco
def _fato(db, cid=101):
    cur = db.execute("SELECT status_atual, triado_em, resolvido_em, fechado_em, cancelado_em, reaberturas, "
                     "ultimo_evento_em, categoria FROM fato_chamados WHERE chamado_id = %s", (cid,))
    cols = [c.name for c in cur.description]
    row = cur.fetchone()
    return dict(zip(cols, row)) if row else None


def _aplicar(db, *evs):
    with db.cursor() as cur:
        for ev in evs:
            chamados.aplicar(cur, ev)


def test_ciclo_completo_com_reabertura(db):
    _aplicar(db,
             evento("chamado.criado", snapshot_chamado()),
             transicao("aberto", "em_triagem", T0 + 1 * H),
             transicao("em_triagem", "atribuido", T0 + 2 * H, prestador_id=5),
             transicao("atribuido", "em_execucao", T0 + 3 * H, prestador_id=5),
             transicao("em_execucao", "resolvido", T0 + 4 * H, prestador_id=5),
             transicao("resolvido", "em_execucao", T0 + 5 * H, prestador_id=5),
             transicao("em_execucao", "resolvido", T0 + 6 * H, prestador_id=5),
             transicao("resolvido", "fechado", T0 + 7 * H, prestador_id=5))
    f = _fato(db)
    assert f["status_atual"] == "fechado" and f["reaberturas"] == 1
    assert f["triado_em"] == T0 + H and f["resolvido_em"] == T0 + 6 * H and f["fechado_em"] == T0 + 7 * H
    assert f["ultimo_evento_em"] == T0 + 7 * H
    assert db.execute("SELECT count(*) FROM fato_chamado_transicoes").fetchone()[0] == 7
    assert db.execute("SELECT codigo FROM dim_condominio WHERE condominio_id = 7").fetchone()[0] == "CF007"


def test_reabertura_zera_resolvido_em(db):
    _aplicar(db, evento("chamado.criado", snapshot_chamado()),
             transicao("em_execucao", "resolvido", T0 + 4 * H),
             transicao("resolvido", "em_execucao", T0 + 5 * H))
    f = _fato(db)
    assert f["status_atual"] == "em_execucao" and f["resolvido_em"] is None and f["reaberturas"] == 1


def test_fora_de_ordem_status_antes_do_criado(db):
    # status_alterado chega primeiro: a linha nasce do snapshot (colunas NOT NULL preenchidas)
    _aplicar(db, transicao("aberto", "em_triagem", T0 + H))
    assert _fato(db)["status_atual"] == "em_triagem"
    # o criado atrasado não pode voltar o status para 'aberto'
    _aplicar(db, evento("chamado.criado", snapshot_chamado()))
    f = _fato(db)
    assert f["status_atual"] == "em_triagem" and f["triado_em"] == T0 + H and f["ultimo_evento_em"] == T0 + H


def test_fora_de_ordem_transicoes_invertidas(db):
    _aplicar(db, evento("chamado.criado", snapshot_chamado()),
             transicao("em_execucao", "resolvido", T0 + 4 * H),
             transicao("aberto", "em_triagem", T0 + H))   # chegou depois, mas é mais antigo
    f = _fato(db)
    assert f["status_atual"] == "resolvido" and f["triado_em"] == T0 + H and f["resolvido_em"] == T0 + 4 * H


def test_empate_de_horario_status_alterado_vence(db):
    _aplicar(db, evento("chamado.criado", snapshot_chamado()), transicao("aberto", "cancelado", T0))
    f = _fato(db)
    assert f["status_atual"] == "cancelado" and f["cancelado_em"] == T0 and f["triado_em"] == T0


def test_reserva_e_lista_espera(db):
    snap = {"reserva_id": 55, "protocolo": "RS-2026-000055", "espaco_id": 3, "espaco_nome": "Salão de festas",
            "condominio_id": 7, "condominio_codigo": "CF007", "condominio_nome": "Residencial Ipê",
            "unidade_id": 70, "morador_id": 700, "data": "2026-03-10", "inicio": "10:00:00", "fim": "14:00:00",
            "convidados": 20, "status": "confirmada", "criado_em": "2026-03-01T10:00:00-03:00"}
    with db.cursor() as cur:
        reservas.aplicar_reserva(cur, evento("reserva.status_alterado",
                                             dict(snap, status="cancelada", status_anterior="confirmada",
                                                  status_novo="cancelada", motivo="viagem"), T0 + H))
        reservas.aplicar_reserva(cur, evento("reserva.criada", snap, T0))  # atrasado
        reservas.aplicar_lista_espera(cur, evento("reserva.lista_espera_entrada", {
            "lista_espera_id": 1, "espaco_id": 3, "unidade_id": 71, "data": "2026-03-10", "inicio": "10:00:00",
            "fim": "14:00:00", "status": "aguardando", "reserva_id": None}, T0))
    assert db.execute("SELECT status_atual FROM fato_reservas WHERE reserva_id = 55").fetchone()[0] == "cancelada"
    assert db.execute("SELECT status FROM fato_lista_espera").fetchone()[0] == "aguardando"
