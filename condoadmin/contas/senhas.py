"""Hash de senha: Argon2CondoFacilHasher (contas/hashers.py), topo de PASSWORD_HASHERS."""

from django.contrib.auth.hashers import check_password, make_password

_hash_falso = None


def gerar_hash(senha: str) -> str:
    return make_password(senha)


def verificar(senha: str, senha_hash: str | None, ao_atualizar=None) -> bool:
    """Verifica a senha. Com hash ausente, gasta o mesmo tempo (evita enumerar logins).

    `ao_atualizar(novo_hash)` é chamado quando o hash usa parâmetros antigos
    (must_update do Django): a senha é refeita com os parâmetros do contrato.
    """
    global _hash_falso
    if not senha_hash:
        if _hash_falso is None:
            _hash_falso = make_password("senha-inexistente")
        check_password(senha, _hash_falso)
        return False
    setter = (lambda s: ao_atualizar(make_password(s))) if ao_atualizar else None
    return check_password(senha, senha_hash, setter=setter)
