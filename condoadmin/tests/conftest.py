"""Infra de teste: banco próprio (test_ca_*) criado a partir de sql/*.sql.

A app roda com o papel condoadmin_app (sem DDL), provando que as permissões
do schema bastam. O superusuário só cria/derruba o banco e limpa as tabelas
entre os testes.
"""

import os
import subprocess
from pathlib import Path

import psycopg
import pytest

RAIZ = Path(__file__).resolve().parent.parent
PG_BIN = os.environ.get("PG_BIN", "/opt/homebrew/opt/postgresql@16/bin")
PGPORT = os.environ.get("PGPORT", "54329")
BANCO = os.environ.get("TEST_DB", f"test_ca_pytest_{os.getpid()}")
SUPER_DSN = f"host=localhost port={PGPORT} user=postgres dbname={BANCO}"

TABELAS_DADOS = [
    "outbox", "auditoria", "django_session", "lista_espera", "reservas", "espacos_comuns",
    "chamado_historico", "chamados", "boleto_emissoes", "boleto_itens", "boletos",
    "usuario_condominios", "usuarios", "prestadores", "vinculos", "morador_telefones", "moradores",
    "unidades", "blocos", "condominios", "protocolo_sequencias",
]


def _criar_banco():
    env = {**os.environ, "PATH": f"{PG_BIN}:{os.environ.get('PATH', '')}", "PGPORT": PGPORT}
    subprocess.run([str(RAIZ / "scripts" / "criar_banco_teste.sh"), BANCO], check=True, env=env,
                   capture_output=True)


_criar_banco()
(RAIZ / "staticfiles").mkdir(exist_ok=True)
os.environ.update({
    "DATABASE_URL": f"postgres://condoadmin_app:dev@localhost:{PGPORT}/{BANCO}",
    "SECRET_KEY": "teste-nao-usar-em-producao",
    "TOTP_ENCRYPTION_KEY": "nY0jvCkzCkqS3qrb4GnN5Wq0lZQ3Qe5r3Yk3m3C3a1o=",
    "ALLOWED_HOSTS": "testserver,localhost",
    "OTEL_SDK_DISABLED": "true",
    "COOKIES_SEGUROS": "false",
    "DJANGO_SETTINGS_MODULE": "condoadmin.settings",
    "LOG_LEVEL": "WARNING",
})
import django  # noqa: E402

django.setup()
from django.test.utils import setup_test_environment  # noqa: E402

setup_test_environment()  # habilita response.context no Client


def pytest_sessionfinish(session, exitstatus):
    from django.db import connections

    connections.close_all()
    if os.environ.get("MANTER_BANCO_TESTE") != "1":
        with psycopg.connect(f"host=localhost port={PGPORT} user=postgres dbname=postgres",
                             autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {BANCO} WITH (FORCE)")


@pytest.fixture(autouse=True)
def limpar_banco():
    yield
    from django.db import connections

    connections.close_all()
    with psycopg.connect(SUPER_DSN, autocommit=True) as c:
        c.execute("TRUNCATE " + ", ".join(TABELAS_DADOS) + " RESTART IDENTITY CASCADE")


@pytest.fixture
def superdb():
    """Conexão do superusuário para inspecionar (ou forjar) estado no banco."""
    with psycopg.connect(SUPER_DSN, autocommit=True) as c:
        yield c


@pytest.fixture
def client():
    from django.test import Client

    return Client()
