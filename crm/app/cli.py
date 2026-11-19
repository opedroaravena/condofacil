"""Utilitários de linha de comando.

    python -m app.cli criar-atendente --login ana.souza --nome "Ana Souza" \
        --email ana@condofacil.com.br [--papel supervisor]

A senha vem de CRM_SENHA (se definida) ou é pedida no terminal.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

import psycopg

from .seguranca import hash_senha


def criar_atendente(args) -> int:
    senha = os.environ.get("CRM_SENHA") or getpass.getpass("Senha: ")
    if len(senha) < 10:
        print("senha precisa ter pelo menos 10 caracteres", file=sys.stderr)
        return 2
    dsn = os.environ.get("DATABASE_URL", "postgresql://crm_app:dev@localhost:54329/crm")
    with psycopg.connect(dsn) as conn:
        conn.execute(
            """INSERT INTO atendentes (login, nome, email, senha_hash, papel) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (login) DO UPDATE SET nome = EXCLUDED.nome, email = EXCLUDED.email,
                   senha_hash = EXCLUDED.senha_hash, papel = EXCLUDED.papel, ativo = true,
                   tentativas_falhas = 0, bloqueado_ate = NULL""",
            (args.login.lower(), args.nome, args.email.lower(), hash_senha(senha), args.papel),
        )
    print(f"atendente {args.login} ({args.papel}) gravado")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("criar-atendente", help="cria ou redefine um atendente")
    a.add_argument("--login", required=True)
    a.add_argument("--nome", required=True)
    a.add_argument("--email", required=True)
    a.add_argument("--papel", choices=["atendente", "supervisor"], default="atendente")
    a.set_defaults(func=criar_atendente)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
