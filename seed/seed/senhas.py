"""Senhas dos usuários de teste: SEED_SENHA_PADRAO (dev) ou aleatórias, mostradas uma única vez."""
from __future__ import annotations

import logging
import os
import secrets
import string
from datetime import datetime
from pathlib import Path

import argon2

log = logging.getLogger("seed")

# docs/contratos.md ("Hash de senha"): argon2id, m=19456 KiB, t=2, p=1 nos dois sistemas
PARAMS = {"time_cost": 2, "memory_cost": 19456, "parallelism": 1}
_DJANGO = argon2.PasswordHasher(**PARAMS)
_CRM = argon2.PasswordHasher(**PARAMS)

def _arquivo_padrao() -> Path:
    # checkout do repo: seed/.credenciais; pacote instalado (Docker): diretório de trabalho
    raiz = Path(__file__).resolve().parent.parent
    return (raiz if (raiz / "pyproject.toml").exists() else Path.cwd()) / ".credenciais"


ARQUIVO = Path(os.environ.get("SEED_CREDENCIAIS") or _arquivo_padrao())


def hash_condoadmin(senha: str) -> str:
    """Formato do Argon2PasswordHasher do Django: 'argon2' + PHC."""
    return "argon2" + _DJANGO.hash(senha)


def hash_crm(senha: str) -> str:
    return _CRM.hash(senha)


def confere(hash_armazenado: str, senha: str) -> bool:
    h = hash_armazenado.removeprefix("argon2") if hash_armazenado.startswith("argon2$") else hash_armazenado
    try:
        return _CRM.verify(h, senha)
    except argon2.exceptions.VerificationError:
        return False
    except argon2.exceptions.InvalidHashError:
        return False


def precisa_refazer(hash_armazenado: str) -> bool:
    """True se o hash não usa os parâmetros do contrato (ex.: hashes antigos m=102400,p=8)."""
    h = hash_armazenado.removeprefix("argon2") if hash_armazenado.startswith("argon2$") else hash_armazenado
    try:
        return _CRM.check_needs_rehash(h)
    except argon2.exceptions.InvalidHashError:
        return True


def senha_aleatoria() -> str:
    # 16 caracteres com letras, dígitos e símbolos; nada de "123456"
    alfabeto = string.ascii_letters + string.digits + "#%+=@!"
    while True:
        s = "".join(secrets.choice(alfabeto) for _ in range(16))
        if (any(c.islower() for c in s) and any(c.isupper() for c in s) and any(c.isdigit() for c in s)
                and any(c in "#%+=@!" for c in s)):
            return s


class Senhas:
    """Decide a senha de cada login novo e calcula os hashes (uma vez só quando a senha é a mesma)."""

    def __init__(self) -> None:
        self.padrao = os.environ.get("SEED_SENHA_PADRAO") or None
        self.geradas: dict[str, str] = {}
        self._cache: dict[tuple[str, str], str] = {}

    def _hash(self, sistema: str, senha: str) -> str:
        k = (sistema, senha)
        if k not in self._cache:
            self._cache[k] = hash_condoadmin(senha) if sistema == "condoadmin" else hash_crm(senha)
        return self._cache[k]

    def senha_de(self, login: str) -> str:
        if self.padrao:
            return self.padrao
        if login not in self.geradas:
            self.geradas[login] = senha_aleatoria()
        return self.geradas[login]

    def hash_para(self, sistema: str, login: str) -> str:
        return self._hash(sistema, self.senha_de(login))

    def publicar(self, perfis: dict[str, str]) -> None:
        """Imprime as senhas geradas (uma única vez) e grava em seed/.credenciais (modo 600)."""
        if self.padrao or not self.geradas:
            return
        existentes: dict[str, str] = {}
        if ARQUIVO.exists():
            for linha in ARQUIVO.read_text().splitlines():
                if linha and not linha.startswith("#"):
                    partes = linha.split("\t")
                    if len(partes) >= 2:
                        existentes[partes[0]] = linha
        for login, senha in self.geradas.items():
            existentes[login] = f"{login}\t{senha}\t{perfis.get(login, '')}"
        conteudo = (f"# Credenciais dos usuários de teste geradas pelo seed em {datetime.now():%Y-%m-%d %H:%M}.\n"
                    "# login\tsenha\tperfil/sistemas. Guarde num cofre (SSM) e apague este arquivo.\n"
                    + "\n".join(existentes[k] for k in sorted(existentes)) + "\n")
        # Imprime antes de gravar: se o arquivo falhar, as senhas (já com hash no banco) não se perdem.
        print("\n=== Senhas geradas (exibidas só agora) ===")
        for login in sorted(self.geradas):
            print(f"  {login:<12} {self.geradas[login]}   ({perfis.get(login, '')})", flush=True)
        try:
            fd = os.open(ARQUIVO, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(conteudo)
            os.chmod(ARQUIVO, 0o600)
            print(f"cópia em {ARQUIVO} (modo 600)\n")
        except OSError as e:
            print(f"AVISO: não consegui gravar {ARQUIVO} ({e}); guarde as senhas acima.\n")
