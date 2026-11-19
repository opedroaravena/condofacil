"""python -m seed [--seed 42] [--data-referencia AAAA-MM-DD] [--reset]"""
from __future__ import annotations

import argparse
import logging
import time
from datetime import date, datetime

from . import carga, db
from .gerar import gerar_mundo
from .senhas import Senhas
from .util import TZ, Params

log = logging.getLogger("seed")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m seed", description="Carga de dados sintéticos do CondoFácil")
    ap.add_argument("--seed", type=int, default=42, help="semente (padrão 42)")
    ap.add_argument("--data-referencia", type=date.fromisoformat, default=datetime.now(TZ).date(),
                    help="fim da janela de 12 meses (AAAA-MM-DD, padrão: hoje)")
    ap.add_argument("--reset", action="store_true",
                    help="TRUNCATE ... RESTART IDENTITY CASCADE nas tabelas de dados antes de carregar")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    t0 = time.perf_counter()
    params = Params(args.seed, args.data_referencia)
    log.info("seed=%s data_referencia=%s janela=[%s, %s)", params.seed, params.data_ref,
             params.inicio.date(), params.agora.date())
    ca = db.conectar("CONDOADMIN_URL")
    crm = db.conectar("CRM_URL")
    try:
        subs, trans, motivos = carga.ler_referencia(ca, crm)
        if args.reset:
            carga.reset(ca, crm)
        m = gerar_mundo(params, subs, trans, motivos)
        carga.verificar_compatibilidade(ca, crm, m)
        senhas = Senhas()
        t = time.perf_counter()
        atualizar = carga.preparar_senhas(ca, crm, m, senhas)
        log.info("hashes de senha: %.1fs", time.perf_counter() - t)
        t = time.perf_counter()
        carga.carregar_condoadmin(ca, m, atualizar)
        log.info("carga condoadmin: %.1fs", time.perf_counter() - t)
        t = time.perf_counter()
        carga.carregar_crm(crm, m, atualizar)
        log.info("carga crm: %.1fs", time.perf_counter() - t)
        perfis = {u["login"]: f"{u['perfil']} · CondoAdmin" + (" + CRM" if u["perfil"] == "atendente" else "")
                  for u in m.ca["usuarios"]}
        perfis["supervisor1"] = "supervisor · CRM"
        senhas.publicar(perfis)
        for conn in (ca, crm):
            presas = db.triggers_desligadas_no_banco(conn)
            if presas:
                raise SystemExit(f"triggers ainda desligadas: {presas}")
        print(carga.resumo(ca, crm, params.data_ref))
        print(f"\nTempo total: {time.perf_counter() - t0:.1f}s")
    finally:
        ca.close()
        crm.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
