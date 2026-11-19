"""Configuração do CondoAdmin.

Tudo vem de variáveis de ambiente (deploy/docker-compose.yml, serviço condoadmin).
Apps mínimas do Django: sessions, messages e staticfiles. Sem contrib.auth e sem
contenttypes: a autenticação é própria, sobre a tabela `usuarios` (contas/).
"""

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(nome, padrao=None, obrigatorio=False):
    valor = os.environ.get(nome, padrao)
    if obrigatorio and not valor:
        raise ImproperlyConfigured(f"variável de ambiente {nome} não definida")
    return valor


def _bool(nome, padrao):
    return str(os.environ.get(nome, padrao)).strip().lower() in {"1", "true", "sim", "yes", "on"}


def _lista(nome, padrao=""):
    return [x.strip() for x in os.environ.get(nome, padrao).split(",") if x.strip()]


DEBUG = _bool("DJANGO_DEBUG", False)
SECRET_KEY = _env("SECRET_KEY", obrigatorio=True)
TOTP_ENCRYPTION_KEY = _env("TOTP_ENCRYPTION_KEY", obrigatorio=True)
ALLOWED_HOSTS = _lista("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = _lista("CSRF_TRUSTED_ORIGINS")


def _database(url):
    u = urlparse(url)
    if u.scheme not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("DATABASE_URL deve ser postgres://")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(u.path.lstrip("/")),
        "USER": unquote(u.username or ""),
        "PASSWORD": unquote(u.password or ""),
        "HOST": u.hostname or "",
        "PORT": str(u.port or 5432),
        "CONN_MAX_AGE": int(_env("DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"application_name": "condoadmin"},
    }


DATABASES = {"default": _database(_env("DATABASE_URL", obrigatorio=True))}

INSTALLED_APPS = [
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "contas",
    "cadastro",
    "financeiro",
    "chamados",
    "reservas",
    "relatorios",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "contas.middleware.AutenticacaoMiddleware",
]

ROOT_URLCONF = "condoadmin.urls"
WSGI_APPLICATION = "condoadmin.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
                "contas.context_processors.usuario",
            ],
        },
    }
]

# Sessão em banco (tabela criada por sql/004_django_sessao.sql), 30 min de inatividade:
# SESSION_SAVE_EVERY_REQUEST renova a expiração a cada request.
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_AGE = 30 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_NAME = "condoadmin_sessao"
SESSION_COOKIE_SAMESITE = "Lax"
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

COOKIES_SEGUROS = _bool("COOKIES_SEGUROS", not DEBUG)
SESSION_COOKIE_SECURE = COOKIES_SEGUROS
CSRF_COOKIE_SECURE = COOKIES_SEGUROS
CSRF_COOKIE_HTTPONLY = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = False
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
CSRF_FAILURE_VIEW = "condoadmin.views.csrf_falhou"

# Contrato (docs/contratos.md): argon2id m=19456,t=2,p=1 no formato do Django.
# O hasher padrão fica logo abaixo só para reconhecer hashes antigos (mesmo prefixo
# "argon2"); o must_update os refaz no login.
PASSWORD_HASHERS = [
    "contas.hashers.Argon2CondoFacilHasher",
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
WHITENOISE_USE_FINDERS = DEBUG
WHITENOISE_MAX_AGE = 3600

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
# Models managed=False: não há migrations das apps de domínio. Silencia o aviso do
# runserver sobre migrations pendentes de django.contrib.sessions (tabela via SQL).
MIGRATION_MODULES = {"sessions": None}

# Regras de negócio configuráveis
ITENS_POR_PAGINA = 20
LOGIN_TENTATIVAS_MAX = 5
LOGIN_BLOQUEIO_MINUTOS = 15
SEGUNDA_VIA_LINK_HORAS = 72
SEGUNDA_VIA_PRAZO_DIAS = 3  # novo vencimento = hoje + N dias (próximo dia útil)
TOTP_EMISSOR = "CondoFácil CondoAdmin"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"contexto": {"()": "condoadmin.logs.ContextoFilter"}},
    "formatters": {"estruturado": {"()": "condoadmin.logs.FormatadorEstruturado"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "estruturado",
            "filters": ["contexto"],
        }
    },
    "root": {"handlers": ["console"], "level": _env("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
        "django.request": {"level": "ERROR"},
    },
}

# HSTS e o redirecionamento HTTP→HTTPS são do Caddy (deploy/caddy/Caddyfile).
SILENCED_SYSTEM_CHECKS = ["security.W004", "security.W008"]
