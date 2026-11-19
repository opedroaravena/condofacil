"""TOTP do gestor: segredo base32 cifrado com Fernet (TOTP_ENCRYPTION_KEY)."""

import io

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet():
    return Fernet(settings.TOTP_ENCRYPTION_KEY.encode())


def novo_segredo() -> str:
    return pyotp.random_base32()  # 32 caracteres base32 = 160 bits


def cifrar(segredo: str) -> str:
    return _fernet().encrypt(segredo.encode()).decode()


def decifrar(cifrado: str) -> str | None:
    try:
        return _fernet().decrypt(cifrado.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def uri_provisionamento(segredo: str, login: str) -> str:
    return pyotp.TOTP(segredo).provisioning_uri(name=login, issuer_name=settings.TOTP_EMISSOR)


def qrcode_svg(uri: str) -> str:
    import segno

    buf = io.BytesIO()
    segno.make(uri, error="m").save(buf, kind="svg", scale=5, border=2, xmldecl=False,
                                    svgns=True, title="QR code para o aplicativo autenticador")
    return buf.getvalue().decode()


def verificar_codigo(segredo: str, codigo: str) -> bool:
    codigo = "".join(ch for ch in (codigo or "") if ch.isdigit())
    if len(codigo) != 6:
        return False
    # valid_window=1 tolera ±30 s de relógio
    return pyotp.TOTP(segredo).verify(codigo, valid_window=1)
