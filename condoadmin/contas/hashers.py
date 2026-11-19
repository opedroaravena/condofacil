"""Argon2 com os parâmetros do contrato (docs/contratos.md, "Hash de senha").

argon2id m=19456 KiB (19 MiB), t=2, p=1 (OWASP). O padrão do Django (100 MiB por
verificação) estoura o container de 224 MB com 2 workers. O prefixo continua
"argon2", então hashes antigos (m=102400,p=8) ainda são verificados e o
must_update do Django os refaz no próximo login.
"""

from django.contrib.auth.hashers import Argon2PasswordHasher


class Argon2CondoFacilHasher(Argon2PasswordHasher):
    time_cost = 2
    memory_cost = 19456
    parallelism = 1
