"""Configuração via variáveis de ambiente (12-factor)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(nome: str, padrao: bool) -> bool:
    valor = os.environ.get(nome)
    if valor is None or valor == "":
        return padrao
    return valor.strip().lower() in {"1", "true", "yes", "sim", "on"}


@dataclass(frozen=True)
class Config:
    database_url: str
    secret_key: str
    public_url: str
    kafka_bootstrap: str
    sync_enabled: bool
    sync_topic: str
    sync_group: str
    base_dir: Path
    pool_min: int = 1
    pool_max: int = 5
    rate_limit_por_minuto: int = 60
    sessao_horas: int = 8
    max_falhas_login: int = 5
    bloqueio_minutos: int = 15
    cookie_secure: bool = True
    otel_disabled: bool = field(default=False)

    @property
    def cookie_nome(self) -> str:
        # O prefixo __Host- exige Secure; em dev HTTP (cookie_secure=False) usamos o nome simples
        return "__Host-crm_sessao" if self.cookie_secure else "crm_sessao"


def carregar() -> Config:
    secret = os.environ.get("SECRET_KEY", "")
    if len(secret) < 32:
        raise RuntimeError("SECRET_KEY ausente ou curta demais (mínimo 32 caracteres)")
    public_url = os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    return Config(
        database_url=os.environ.get("DATABASE_URL", "postgresql://crm_app:dev@localhost:54329/crm"),
        secret_key=secret,
        public_url=public_url,
        kafka_bootstrap=os.environ.get("KAFKA_BOOTSTRAP", "localhost:19092"),
        sync_enabled=_bool("CRM_SYNC_ENABLED", True),
        sync_topic=os.environ.get("CRM_SYNC_TOPIC", "condoadmin.moradores"),
        sync_group=os.environ.get("CRM_SYNC_GROUP", "crm-sync-moradores"),
        base_dir=Path(os.environ.get("CRM_BASE_DIR", Path(__file__).resolve().parent.parent)),
        pool_max=int(os.environ.get("CRM_DB_POOL_MAX", "5")),
        rate_limit_por_minuto=int(os.environ.get("CRM_RATE_LIMIT_POR_MINUTO", "60")),
        # Cookie sempre Secure (navegadores e curl aceitam Secure em http://localhost).
        # CRM_COOKIE_SECURE=false existe só como válvula para dev em outro host via http.
        cookie_secure=_bool("CRM_COOKIE_SECURE", True),
        otel_disabled=_bool("OTEL_SDK_DISABLED", False),
    )
