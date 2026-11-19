"""Fixtures: banco próprio test_crm_<aleatório> criado a partir de crm/sql/*.sql.

Os SQLs são aplicados com o superusuário (como scripts/migrate.sh); a app roda com o
papel crm_app (senha dev), como em produção. Os bancos de dev nunca são tocados.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("SECRET_KEY", "teste-" + "x" * 40)

PG_BIN = Path(os.environ.get("PG_BIN", "/opt/homebrew/opt/postgresql@16/bin"))
PG_HOST = os.environ.get("PG_HOST", "localhost")
PG_PORT = os.environ.get("PG_PORT", "54329")
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
BASE_DIR = Path(__file__).resolve().parent.parent

TABELAS = ("idempotencia", "outbox", "interacoes", "api_tokens", "sessoes_web", "canais_contato",
           "moradores", "atendentes", "protocolo_sequencias")


def _psql(db: str, *args: str, entrada: str | None = None) -> None:
    subprocess.run([str(PG_BIN / "psql"), "-h", PG_HOST, "-p", PG_PORT, "-U", "postgres", "-d", db,
                    "-v", "ON_ERROR_STOP=1", "-q", *args], check=True, input=entrada, text=True,
                   capture_output=True)


def criar_banco(nome: str) -> None:
    _psql("postgres", "-c", f'CREATE DATABASE "{nome}"')
    _psql("postgres", "-c", f'GRANT CONNECT ON DATABASE "{nome}" TO crm_app')
    for f in sorted(SQL_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        _psql(nome, "-1", "-f", str(f))
    _psql(nome, "-c", """
        GRANT USAGE ON SCHEMA public TO crm_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO crm_app;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_app;
        GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO crm_app;""")


def apagar_banco(nome: str) -> None:
    _psql("postgres", "-c", f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')


@pytest.fixture(scope="session")
def banco():
    nome = f"test_crm_{secrets.token_hex(4)}"
    criar_banco(nome)
    yield {
        "nome": nome,
        "dsn_super": f"postgresql://postgres@{PG_HOST}:{PG_PORT}/{nome}",
        "dsn_app": f"postgresql://crm_app:dev@{PG_HOST}:{PG_PORT}/{nome}",
    }
    apagar_banco(nome)


@pytest.fixture
def sql(banco):
    """Conexão de superusuário para preparar e inspecionar dados (autocommit)."""
    with psycopg.connect(banco["dsn_super"], autocommit=True, row_factory=dict_row) as conn:
        conn.execute("SET TIME ZONE 'America/Sao_Paulo'")
        yield conn


@pytest.fixture(autouse=True)
def _limpar(banco):
    yield
    with psycopg.connect(banco["dsn_super"], autocommit=True) as conn:
        conn.execute("TRUNCATE " + ", ".join(TABELAS) + " CASCADE")
        conn.execute("UPDATE motivos_contato SET ativo = true")


@pytest.fixture
def cfg(banco):
    from app import config

    os.environ["DATABASE_URL"] = banco["dsn_app"]
    os.environ["CRM_SYNC_ENABLED"] = "false"
    os.environ["CRM_BASE_DIR"] = str(BASE_DIR)
    return config.carregar()


@pytest.fixture
def app(cfg):
    from app.main import criar_app

    return criar_app(cfg)


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    # https: o cookie de sessão é Secure e o httpx só o devolve em https
    with TestClient(app, base_url="https://testserver") as c:
        yield c


# --------------------------------------------------------------------------- dados
@pytest.fixture
def criar_atendente(sql):
    from app.seguranca import hash_senha

    def _criar(login="ana.souza", nome="Ana Souza", senha="senha-forte-123", papel="atendente", ativo=True):
        return sql.execute(
            """INSERT INTO atendentes (login, nome, email, senha_hash, papel, ativo)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (login, nome, f"{login}@condofacil.test", hash_senha(senha), papel, ativo),
        ).fetchone()["id"]

    return _criar


@pytest.fixture
def criar_token(sql, criar_atendente):
    from app.seguranca import gerar_token_api

    def _criar(escopos=("moradores:ler", "interacoes:ler", "interacoes:escrever", "motivos:ler"),
               atendente_id="auto", expira_sql=None, revogado=False, nome="teste"):
        if atendente_id == "auto":
            atendente_id = sql.execute("SELECT id FROM atendentes WHERE login = 'bot.api'").fetchone()
            atendente_id = atendente_id["id"] if atendente_id else criar_atendente(login="bot.api", nome="Bot API")
        token, prefixo, th = gerar_token_api()
        sql.execute(
            f"""INSERT INTO api_tokens (nome, prefixo, token_hash, escopos, atendente_id, expira_em, revogado_em)
                VALUES (%s, %s, %s, %s, %s, {expira_sql or 'NULL'}, {'now()' if revogado else 'NULL'})""",
            (nome, prefixo, th, list(escopos), atendente_id),
        )
        return token

    return _criar


@pytest.fixture
def criar_morador(sql):
    def _criar(nome="Maria Oliveira", ref=None, telefones=("5511987654321",), unidades=None, cpf=None):
        unidades = unidades if unidades is not None else [
            {"condominio_codigo": "CF012", "descricao": "Bloco B 304", "vinculo": "proprietario", "unidade_id": 1}]
        mid = sql.execute(
            "INSERT INTO moradores (ref_condoadmin, nome, cpf, unidades_resumo) VALUES (%s, %s, %s, %s) RETURNING id",
            (ref, nome, cpf, psycopg.types.json.Jsonb(unidades)),
        ).fetchone()["id"]
        for i, t in enumerate(telefones):
            sql.execute("INSERT INTO canais_contato (morador_id, tipo, valor, principal) VALUES (%s,'telefone',%s,%s)",
                        (mid, t, i == 0))
        return mid

    return _criar


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def uuid4() -> str:
    return str(uuid.uuid4())
