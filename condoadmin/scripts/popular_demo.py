"""Popula um banco de TESTE (test_ca_*) com um cenário pequeno para smoke tests.

Uso: DATABASE_URL=postgres://condoadmin_app:dev@localhost:54329/test_ca_smoke \\
     SECRET_KEY=x TOTP_ENCRYPTION_KEY=<fernet> OTEL_SDK_DISABLED=true \\
     python scripts/popular_demo.py
Senha de todos os usuários: Senha-forte-123
"""

import os
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "condoadmin.settings")
import django  # noqa: E402

django.setup()
from django.conf import settings  # noqa: E402

assert settings.DATABASES["default"]["NAME"].startswith("test_ca_"), "só em bancos test_ca_*"
from tests import fabrica as f  # noqa: E402

c = f.condominio("CF001", "Residencial Jardim das Acácias")
b = f.bloco(c, "A")
hoje = f.hoje()
unidades = [f.unidade(c, f"{andar}0{n}", b) for andar in range(1, 4) for n in range(1, 4)]
moradores = []
for i, u in enumerate(unidades):
    m = f.morador(f"Morador Exemplo {i + 1:02d} Silva", telefones=[f"55119{87654300 + i:08d}"])
    f.vinculo(m, u)
    moradores.append(m)
for u_i, u in enumerate(unidades):
    for k in range(6):
        comp = (hoje.replace(day=1) - timedelta(days=31 * k)).replace(day=1)
        venc = comp.replace(day=10)
        aberto = (u_i == 0 and k in (1, 2)) or venc >= hoje
        f.boleto(u, comp, venc, "650.00", status="aberto" if aberto else "pago",
                 pago_em=None if aberto else venc, valor_pago=None if aberto else Decimal("650.00"))
f.espaco(c, "Salão de festas")
f.espaco(c, "Churrasqueira 1", duracao_max_horas=4, limite_mensal_por_unidade=1)
p = f.prestador("Hidro Reparos Ltda")
f.usuario("atendente1")
f.usuario("gestor1", "gestor", condominios=[c])
f.usuario("prestador1", "prestador", prestador_id=p)
print(f"ok: condominio={c} unidades={len(unidades)} moradores={len(moradores)} inadimplente=unidade {unidades[0]}")
