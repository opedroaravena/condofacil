"""python -m seed.backfill [--desde AAAA-MM-DD] [--somente condoadmin|crm]

Grava na outbox de cada banco os eventos históricos (o seed carrega com as triggers
desligadas), com o `ocorrido_em` original e em ordem cronológica. Os payloads são montados
em SQL com as mesmas funções/expressões de condoadmin/sql/002_outbox.sql, mas com o status
*daquele momento*. `event_id` = uuid5 de uma chave natural (protocolo + instante + tipo), com
ON CONFLICT (event_id) DO NOTHING: rodar de novo não duplica. Eventos que as triggers já
gravaram ao vivo (mesmo tipo, agregado e instante) também são pulados.
Não gera `morador.atualizado` (o CRM já nasce com a cópia do cadastro).
"""
from __future__ import annotations

import argparse
import logging
import time
from datetime import date, datetime

import psycopg

from . import db
from .util import TZ, uuid5

log = logging.getLogger("seed.backfill")

TZ_SQL = "'America/Sao_Paulo'"

# Cada SELECT devolve: chave, ord_tipo, topic, aggregate_type, aggregate_id, event_type, payload, ocorrido_em
SQL_CONDOADMIN = f"""
-- chamado.criado: snapshot com o status/prestador do momento da abertura
SELECT 'chamado.criado:' || c.protocolo || ':' || c.criado_em::text, 0,
       'condoadmin.chamados', 'chamado', c.id::text, 'chamado.criado',
       chamado_snapshot(c.id) || jsonb_build_object('status', 'aberto', 'prestador_id', NULL),
       c.criado_em
FROM chamados c
UNION ALL
-- chamado.status_alterado: uma por linha do histórico (exceto a de abertura)
SELECT 'chamado.status_alterado:' || c.protocolo || ':' || h.id || ':' || h.criado_em::text, 1,
       'condoadmin.chamados', 'chamado', c.id::text, 'chamado.status_alterado',
       chamado_snapshot(c.id)
         || jsonb_build_object('status', h.status_novo, 'prestador_id', p.prestador_id)
         || jsonb_build_object('status_anterior', h.status_anterior, 'status_novo', h.status_novo,
                               'usuario_id', h.usuario_id),
       h.criado_em
FROM chamado_historico h
JOIN chamados c ON c.id = h.chamado_id
JOIN _bf_prestador p ON p.historico_id = h.id
WHERE h.status_anterior IS NOT NULL
UNION ALL
-- boleto.segunda_via_emitida: mesma expressão de trg_boleto_emissoes_outbox
SELECT 'boleto.segunda_via_emitida:' || e.protocolo, 2,
       'condoadmin.boletos', 'boleto', e.boleto_id::text, 'boleto.segunda_via_emitida',
       jsonb_build_object(
            'emissao_id', e.id, 'protocolo', e.protocolo, 'boleto_id', b.id,
            'condominio_id', co.id, 'condominio_codigo', co.codigo, 'condominio_nome', co.nome,
            'unidade_id', u.id, 'competencia', b.competencia, 'vencimento_original', b.vencimento,
            'vencimento_novo', e.vencimento_novo, 'valor_original', b.valor_original,
            'valor_atualizado', e.valor_atualizado, 'dias_atraso', e.dias_atraso,
            'canal', e.canal, 'usuario_id', e.usuario_id),
       e.emitido_em
FROM boleto_emissoes e JOIN boletos b ON b.id = e.boleto_id JOIN unidades u ON u.id = b.unidade_id
JOIN condominios co ON co.id = u.condominio_id
UNION ALL
-- reserva.criada: nasce 'pendente' (aguardando taxa) ou 'confirmada'
SELECT 'reserva.criada:' || r.protocolo, 3,
       'condoadmin.reservas', 'reserva', r.id::text, 'reserva.criada',
       reserva_snapshot(r.id) || jsonb_build_object(
           'status', CASE WHEN r.status = 'pendente' THEN 'pendente' ELSE 'confirmada' END),
       r.criado_em
FROM reservas r
UNION ALL
SELECT 'reserva.status_alterado:' || r.protocolo || ':cancelada', 4,
       'condoadmin.reservas', 'reserva', r.id::text, 'reserva.status_alterado',
       reserva_snapshot(r.id) || jsonb_build_object('status', 'cancelada')
         || jsonb_build_object('status_anterior', 'confirmada', 'status_novo', 'cancelada',
                               'motivo', r.motivo_cancelamento),
       r.cancelado_em
FROM reservas r WHERE r.status = 'cancelada'
UNION ALL
SELECT 'reserva.status_alterado:' || r.protocolo || ':concluida', 4,
       'condoadmin.reservas', 'reserva', r.id::text, 'reserva.status_alterado',
       reserva_snapshot(r.id) || jsonb_build_object('status', 'concluida')
         || jsonb_build_object('status_anterior', 'confirmada', 'status_novo', 'concluida', 'motivo', NULL),
       (r.data + r.fim) AT TIME ZONE {TZ_SQL}
FROM reservas r WHERE r.status = 'concluida'
UNION ALL
-- lista de espera: entrada (sempre 'aguardando') e a saída (promovida/expirada/cancelada)
SELECT 'reserva.lista_espera_entrada:' || le.id || ':' || le.criado_em::text, 5,
       'condoadmin.reservas', 'espaco', le.espaco_id::text, 'reserva.lista_espera_entrada',
       jsonb_build_object('lista_espera_id', le.id, 'espaco_id', le.espaco_id,
                          'unidade_id', le.unidade_id, 'data', le.data,
                          'inicio', le.inicio, 'fim', le.fim, 'status', 'aguardando',
                          'reserva_id', NULL),
       le.criado_em
FROM lista_espera le
UNION ALL
SELECT 'reserva.lista_espera_' || le.status || ':' || le.id || ':' || le.criado_em::text, 6,
       'condoadmin.reservas', 'espaco', le.espaco_id::text, 'reserva.lista_espera_' || le.status,
       jsonb_build_object('lista_espera_id', le.id, 'espaco_id', le.espaco_id,
                          'unidade_id', le.unidade_id, 'data', le.data,
                          'inicio', le.inicio, 'fim', le.fim, 'status', le.status,
                          'reserva_id', le.reserva_id),
       CASE le.status
            WHEN 'promovida' THEN (SELECT r.criado_em FROM reservas r WHERE r.id = le.reserva_id)
            WHEN 'expirada'  THEN (le.data + le.inicio) AT TIME ZONE {TZ_SQL}
            ELSE le.criado_em + (((le.data + le.inicio) AT TIME ZONE {TZ_SQL}) - le.criado_em) / 2
       END
FROM lista_espera le WHERE le.status <> 'aguardando'
"""

SQL_CRM = """
-- interacao.registrada: payload exato de docs/contratos.md (sem contato_valor, por LGPD)
SELECT 'interacao.registrada:' || i.protocolo || ':' || i.id, 0,
       'crm.interacoes', 'interacao', i.id::text, 'interacao.registrada',
       jsonb_build_object(
           'interacao_id', i.id, 'protocolo', i.protocolo,
           'morador_id', i.morador_id, 'morador_ref_condoadmin', m.ref_condoadmin,
           'condominio_codigo', m.unidades_resumo -> 0 ->> 'condominio_codigo',
           'canal', i.canal, 'direcao', i.direcao,
           'motivo_codigo', mo.codigo, 'motivo_grupo', mo.grupo,
           'resultado', i.resultado, 'atendente_id', i.atendente_id, 'atendente_nome', a.nome,
           'referencia_externa', i.referencia_externa,
           'iniciado_em', i.iniciado_em, 'finalizado_em', i.finalizado_em, 'duracao_seg', i.duracao_seg,
           'origem', i.origem),
       i.criado_em
FROM interacoes i
JOIN motivos_contato mo ON mo.id = i.motivo_id
JOIN atendentes a ON a.id = i.atendente_id
LEFT JOIN moradores m ON m.id = i.morador_id
"""


def prestador_no_momento(cur: psycopg.Cursor) -> list[tuple[int, int | None]]:
    """Prestador do chamado logo após cada linha do histórico.

    O histórico não guarda o prestador. Regra (a mesma do gerador): ao ir para 'atribuido',
    o prestador é o da primeira ação de um usuário prestador depois dela (início da execução
    ou recusa); sem ação posterior, é o prestador atual do chamado. A recusa/reatribuição
    (atribuido -> em_triagem) libera o prestador.
    """
    cur.execute("""SELECT h.id, h.chamado_id, h.status_anterior, h.status_novo, u.prestador_id, c.prestador_id
                   FROM chamado_historico h JOIN usuarios u ON u.id = h.usuario_id
                   JOIN chamados c ON c.id = h.chamado_id
                   ORDER BY h.chamado_id, h.criado_em, h.id""")
    linhas = cur.fetchall()
    out: list[tuple[int, int | None]] = []
    i = 0
    while i < len(linhas):
        j = i
        while j < len(linhas) and linhas[j][1] == linhas[i][1]:
            j += 1
        grupo = linhas[i:j]
        atual = None
        for k, (hid, _cid, de, para, _pu, prest_final) in enumerate(grupo):
            if para == "atribuido":
                atual = next((g[4] for g in grupo[k + 1:] if g[4] is not None), prest_final)
            elif de == "atribuido" and para == "em_triagem":
                atual = None
            out.append((hid, atual))
        i = j
    return out


def aplicar(conn: psycopg.Connection, nome: str, consulta: str, desde: datetime | None,
            preparar=None) -> dict[str, int]:
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute("SET LOCAL TimeZone = 'America/Sao_Paulo'")
        if preparar:
            preparar(cur)
        cur.execute(f"""CREATE TEMP TABLE _bf ON COMMIT DROP AS
                        SELECT row_number() OVER (ORDER BY ocorrido_em, ord_tipo, chave) AS ord, *
                        FROM (SELECT * FROM ({consulta}) x(chave, ord_tipo, topic, aggregate_type, aggregate_id,
                                                           event_type, payload, ocorrido_em)
                              WHERE %(desde)s::timestamptz IS NULL OR ocorrido_em >= %(desde)s::timestamptz) y""",
                    {"desde": desde})
        cur.execute("SELECT chave FROM _bf")
        chaves = [r[0] for r in cur.fetchall()]
        cur.execute("CREATE TEMP TABLE _bf_ids (chave text PRIMARY KEY, event_id uuid NOT NULL) ON COMMIT DROP")
        with cur.copy("COPY _bf_ids (chave, event_id) FROM STDIN") as cp:
            for ch in chaves:
                cp.write_row((ch, uuid5(f"{nome}:{ch}")))
        # o NOTIFY por linha acordaria o relay dezenas de milhares de vezes: um só no fim
        with db.triggers_desligadas(conn, ["outbox"]):
            cur.execute("""
                INSERT INTO outbox (event_id, topic, aggregate_type, aggregate_id, event_type, payload, ocorrido_em)
                SELECT i.event_id, b.topic, b.aggregate_type, b.aggregate_id, b.event_type, b.payload, b.ocorrido_em
                FROM _bf b JOIN _bf_ids i USING (chave)
                WHERE NOT EXISTS (SELECT 1 FROM outbox o
                                  WHERE o.event_type = b.event_type AND o.aggregate_id = b.aggregate_id
                                    AND o.ocorrido_em = b.ocorrido_em AND o.event_id <> i.event_id)
                ORDER BY b.ord
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_type""")
            inseridos: dict[str, int] = {}
            for (tipo,) in cur.fetchall():
                inseridos[tipo] = inseridos.get(tipo, 0) + 1
            cur.execute("SELECT event_type, count(*) FROM _bf GROUP BY 1")
            candidatos = dict(cur.fetchall())
        if inseridos:
            cur.execute("SELECT pg_notify('outbox', 'backfill')")
    conn.commit()
    log.info("%s: %d eventos candidatos, %d novos na outbox (%.1fs)", nome, sum(candidatos.values()),
             sum(inseridos.values()), time.perf_counter() - t0)
    for tipo in sorted(candidatos):
        log.info("  %-34s %6d candidatos  %6d novos", tipo, candidatos[tipo], inseridos.get(tipo, 0))
    return inseridos


def _preparar_condoadmin(cur: psycopg.Cursor) -> None:
    dados = prestador_no_momento(cur)
    cur.execute("CREATE TEMP TABLE _bf_prestador (historico_id bigint PRIMARY KEY, prestador_id int) ON COMMIT DROP")
    with cur.copy("COPY _bf_prestador (historico_id, prestador_id) FROM STDIN") as cp:
        for r in dados:
            cp.write_row(r)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m seed.backfill", description="Backfill de eventos históricos na outbox")
    ap.add_argument("--desde", type=date.fromisoformat, default=None,
                    help="só eventos com ocorrido_em >= esta data (00:00 de São Paulo)")
    ap.add_argument("--somente", choices=["condoadmin", "crm"], default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    desde = datetime.combine(args.desde, datetime.min.time(), TZ) if args.desde else None
    t0 = time.perf_counter()
    if args.somente in (None, "condoadmin"):
        conn = db.conectar("CONDOADMIN_URL")
        try:
            aplicar(conn, "condoadmin", SQL_CONDOADMIN, desde, _preparar_condoadmin)
        finally:
            conn.close()
    if args.somente in (None, "crm"):
        conn = db.conectar("CRM_URL")
        try:
            aplicar(conn, "crm", SQL_CRM, desde)
        finally:
            conn.close()
    log.info("backfill concluído em %.1fs", time.perf_counter() - t0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
