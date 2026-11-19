"""Primitivas de segurança: hash de senha, tokens, assinatura HMAC e rate limit."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import secrets
import string
import threading
import time
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# --------------------------------------------------------------------------- senhas
# Parâmetros OWASP (docs/contratos.md): argon2id m=19 MiB, t=2, p=1. Os padrões
# do argon2-cffi (64 MiB) estouravam o mem_limit de 128 MB. Mesmo assim, as
# verificações são serializadas para que o pico seja de no máximo 19 MiB.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_argon2_lock = threading.BoundedSemaphore(1)
# Hash constante (senha aleatória descartada) para gastar o mesmo tempo quando o
# login não existe (evita enumeração). É literal para não fazer hash no import.
_HASH_FALSO = "$argon2id$v=19$m=19456,t=2,p=1$ypIij/af0f94PrTm8BXRDA$BdVham8LI5txazDt3qC0Zvm5pM5gtkzFEsCJtcSit3A"


def hash_senha(senha: str) -> str:
    with _argon2_lock:
        return _hasher.hash(senha)


def verificar_senha(senha_hash: str | None, senha: str) -> bool:
    with _argon2_lock:
        try:
            return _hasher.verify(senha_hash or _HASH_FALSO, senha) and senha_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False


def precisa_rehash(senha_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(senha_hash)
    except InvalidHashError:
        return False


# --------------------------------------------------------------------------- tokens de API
_ALFABETO = string.ascii_lowercase + string.digits
_ALFABETO_SEGREDO = string.ascii_letters + string.digits
ESCOPOS = ("moradores:ler", "interacoes:ler", "interacoes:escrever", "motivos:ler")


def sha256_hex(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def gerar_token_api() -> tuple[str, str, str]:
    """Devolve (token completo, prefixo, sha256 do token)."""
    prefixo = "".join(secrets.choice(_ALFABETO) for _ in range(8))
    segredo = "".join(secrets.choice(_ALFABETO_SEGREDO) for _ in range(32))
    token = f"cfk_{prefixo}_{segredo}"
    return token, prefixo, sha256_hex(token)


def separar_token_api(token: str) -> str | None:
    """Valida o formato cfk_<prefixo8>_<segredo32> e devolve o prefixo."""
    if len(token) != 4 + 8 + 1 + 32 or not token.startswith("cfk_") or token[12] != "_":
        return None
    prefixo, segredo = token[4:12], token[13:]
    if not all(c in _ALFABETO for c in prefixo) or not all(c in _ALFABETO_SEGREDO for c in segredo):
        return None
    return prefixo


_HASH_TOKEN_FALSO = sha256_hex("cfk_00000000_" + "0" * 32)


def comparar_hash(esperado: str | None, token: str) -> bool:
    """Comparação em tempo constante; sem registro, compara com um hash falso."""
    calculado = sha256_hex(token)
    ok = hmac.compare_digest(calculado, esperado or _HASH_TOKEN_FALSO)
    return ok and esperado is not None


# --------------------------------------------------------------------------- sessão web
def gerar_token_sessao() -> tuple[str, str]:
    """(token opaco do cookie, sha256 hex que vai ao banco)."""
    token = secrets.token_urlsafe(32)
    return token, sha256_hex(token)


def gerar_csrf() -> str:
    t = secrets.token_urlsafe(32)  # 43 caracteres = char(43) do schema
    assert len(t) == 43
    return t


# --------------------------------------------------------------------------- assinatura
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def assinar(chave: str, proposito: str, dados: dict) -> str:
    """Serializa e assina com HMAC-SHA256 (campo oculto à prova de adulteração)."""
    carga = _b64(json.dumps(dados, separators=(",", ":"), sort_keys=True).encode())
    mac = hmac.new(chave.encode(), f"{proposito}.{carga}".encode(), hashlib.sha256).digest()
    return f"{carga}.{_b64(mac)}"


def verificar_assinatura(chave: str, proposito: str, valor: str | None) -> dict | None:
    if not valor or valor.count(".") != 1:
        return None
    carga, mac = valor.split(".")
    esperado = hmac.new(chave.encode(), f"{proposito}.{carga}".encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), esperado):
            return None
        return json.loads(_unb64(carga))
    except (ValueError, json.JSONDecodeError):
        return None


# --------------------------------------------------------------------------- rate limit
@dataclass
class _Balde:
    fichas: float
    atualizado: float


class LimitadorTaxa:
    """Token bucket em memória, por chave (id do token). Capacidade = taxa por minuto.

    Só vale com 1 worker (é o caso: uvicorn --workers 1). Com mais processos cada
    um teria seu balde e o limite efetivo seria multiplicado.
    """

    def __init__(self, por_minuto: int = 60, relogio=time.monotonic) -> None:
        self.capacidade = float(por_minuto)
        self.taxa = por_minuto / 60.0  # fichas por segundo
        self._relogio = relogio
        self._baldes: dict[str, _Balde] = {}
        self._lock = threading.Lock()

    def consumir(self, chave: str) -> tuple[bool, int, int]:
        """Devolve (permitido, fichas restantes, segundos para a próxima ficha)."""
        agora = self._relogio()
        with self._lock:
            b = self._baldes.get(chave)
            if b is None:
                if len(self._baldes) >= 10_000:  # higiene: descarta baldes já cheios (tokens ociosos)
                    self._podar(agora)
                b = self._baldes[chave] = _Balde(self.capacidade, agora)
            else:
                b.fichas = min(self.capacidade, b.fichas + (agora - b.atualizado) * self.taxa)
                b.atualizado = agora
            if b.fichas >= 1.0:
                b.fichas -= 1.0
                return True, int(b.fichas), 0
            espera = math.ceil((1.0 - b.fichas) / self.taxa)
            return False, 0, max(1, espera)

    def _podar(self, agora: float) -> None:
        for k in [k for k, v in self._baldes.items()
                  if v.fichas + (agora - v.atualizado) * self.taxa >= self.capacidade]:
            del self._baldes[k]

    def limpar(self) -> None:
        with self._lock:
            self._baldes.clear()
