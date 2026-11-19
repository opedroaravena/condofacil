"""Conexões e utilitários de banco: COPY em lote, triggers, sequências, protocolos."""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

log = logging.getLogger("seed")

PADRAO = {"CONDOADMIN_URL": "postgresql://postgres@localhost:54329/condoadmin",
          "CRM_URL": "postgresql://postgres@localhost:54329/crm"}


def conectar(var: str) -> psycopg.Connection:
    url = os.environ.get(var)
    if not url:
        url = PADRAO[var]
        log.info("%s não definida; usando o padrão de dev %s", var, url)
    conn = psycopg.connect(url, autocommit=False, application_name="condofacil-seed")
    with conn.cursor() as cur:
        cur.execute("SET TimeZone = 'America/Sao_Paulo'")
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        if not cur.fetchone()[0]:
            raise SystemExit(f"{var}: o seed precisa de superusuário (ALTER TABLE ... DISABLE TRIGGER)")
    conn.commit()
    return conn


def carregar(cur: psycopg.Cursor, tabela: str, colunas: list[str], linhas: list[dict],
             jsonb: tuple[str, ...] = ()) -> tuple[int, int]:
    """COPY para uma tabela temporária e INSERT ... ON CONFLICT DO NOTHING. Retorna (inseridas, total)."""
    if not linhas:
        return 0, 0
    stg = f"_stg_{tabela}"
    cols = sql.SQL(", ").join(map(sql.Identifier, colunas))
    cur.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {} INCLUDING DEFAULTS) ON COMMIT DROP").format(
        sql.Identifier(stg), sql.Identifier(tabela)))
    with cur.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(stg), cols)) as cp:
        for r in linhas:
            cp.write_row(tuple(Jsonb(r[c]) if c in jsonb else r[c] for c in colunas))
    ordem = sql.SQL("ORDER BY id") if "id" in colunas else sql.SQL("")
    cur.execute(sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} {} ON CONFLICT DO NOTHING").format(
        sql.Identifier(tabela), cols, cols, sql.Identifier(stg), ordem))
    inseridas = cur.rowcount
    cur.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(stg)))
    return inseridas, len(linhas)


def ajustar_sequencia(cur: psycopg.Cursor, tabela: str, coluna: str = "id") -> None:
    cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (tabela, coluna))
    seq = cur.fetchone()[0]
    if seq:
        cur.execute(sql.SQL("SELECT setval(%s, GREATEST((SELECT max({}) FROM {}), 1), "
                            "(SELECT max({}) FROM {}) IS NOT NULL)").format(
            sql.Identifier(coluna), sql.Identifier(tabela), sql.Identifier(coluna), sql.Identifier(tabela)), (seq,))


def atualizar_protocolos(cur: psycopg.Cursor, fontes: list[tuple[str, str]]) -> None:
    """protocolo_sequencias.ultimo = maior número existente, por prefixo e ano (nunca diminui)."""
    uniao = sql.SQL(" UNION ALL ").join(
        sql.SQL("SELECT {} AS p FROM {}").format(sql.Identifier(col), sql.Identifier(tab)) for tab, col in fontes)
    cur.execute(sql.SQL("""
        INSERT INTO protocolo_sequencias (prefixo, ano, ultimo)
        SELECT split_part(p, '-', 1), split_part(p, '-', 2)::smallint, max(split_part(p, '-', 3)::int)
        FROM ({}) x GROUP BY 1, 2
        ON CONFLICT (prefixo, ano) DO UPDATE
            SET ultimo = GREATEST(protocolo_sequencias.ultimo, EXCLUDED.ultimo)""").format(uniao))


@contextmanager
def triggers_desligadas(conn: psycopg.Connection, tabelas: list[str]):
    """DISABLE TRIGGER USER durante a carga (FKs continuam valendo).

    O ALTER TABLE é transacional: se a carga falhar, o ROLLBACK desfaz o DISABLE. No caminho
    feliz, religamos antes do COMMIT. Uma checagem final em outra conexão (`garantir_triggers`)
    cobre qualquer caso residual.
    """
    with conn.cursor() as cur:
        for t in tabelas:
            cur.execute(sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(t)))
    try:
        yield
    except BaseException:
        if conn.info.transaction_status != TransactionStatus.IDLE:
            conn.rollback()
        raise
    else:
        with conn.cursor() as cur:
            for t in tabelas:
                cur.execute(sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(t)))
    finally:
        garantir_triggers(conn, tabelas)


def garantir_triggers(conn: psycopg.Connection, tabelas: list[str]) -> None:
    """Religa (em transação própria) qualquer trigger de usuário que tenha ficado desligada."""
    if conn.info.transaction_status == TransactionStatus.INERROR:
        conn.rollback()
    if conn.info.transaction_status != TransactionStatus.IDLE:
        return   # dentro da transação de carga: o ENABLE acima já está nela
    with conn.cursor() as cur:
        cur.execute("""SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                       WHERE NOT t.tgisinternal AND t.tgenabled = 'D' AND c.relname = ANY(%s)""", (tabelas,))
        presas = [r[0] for r in cur.fetchall()]
        for t in presas:
            log.warning("religando triggers de %s", t)
            cur.execute(sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(t)))
    conn.commit()


def triggers_desligadas_no_banco(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("""SELECT c.relname || '.' || t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE NOT t.tgisinternal AND t.tgenabled = 'D' AND n.nspname = 'public'""")
        r = [x[0] for x in cur.fetchall()]
    conn.commit()
    return r
