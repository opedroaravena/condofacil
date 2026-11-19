"""Pool de conexões psycopg 3 (pequeno: o papel crm_app tem CONNECTION LIMIT 10)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None


def _configurar_conexao(conn: psycopg.Connection) -> None:
    conn.execute("SET TIME ZONE 'America/Sao_Paulo'")
    conn.execute("SET application_name = 'crm'")
    conn.commit()


def abrir(dsn: str, minimo: int = 1, maximo: int = 5) -> ConnectionPool:
    global _pool
    _pool = ConnectionPool(
        dsn,
        min_size=minimo,
        max_size=maximo,
        kwargs={"row_factory": dict_row, "autocommit": False},
        configure=_configurar_conexao,
        timeout=10,
        max_idle=300,
        name="crm",
        open=True,
    )
    return _pool


def fechar() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def pool() -> ConnectionPool:
    if _pool is None:
        raise RuntimeError("pool de conexões não inicializado")
    return _pool


@contextmanager
def transacao() -> Iterator[psycopg.Connection]:
    """Uma conexão do pool dentro de uma transação: COMMIT no fim, ROLLBACK em exceção."""
    with pool().connection() as conn:
        with conn.transaction():
            yield conn
