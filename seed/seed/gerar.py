"""Monta o mundo inteiro em memória (sem tocar nos bancos)."""
from __future__ import annotations

import logging
import time

from .atendimento import gerar_atendimento
from .cadastro import gerar_cadastro
from .chamados import gerar_chamados
from .financeiro import gerar_boletos
from .modelo import Mundo, Subcategoria
from .reservas import gerar_reservas
from .util import Calendario, Params

log = logging.getLogger("seed")


def gerar_mundo(params: Params, subcategorias: list[Subcategoria],
                transicoes: dict[tuple[str, str], tuple[str, ...]],
                motivos: dict[str, tuple[int, str]]) -> Mundo:
    t0 = time.perf_counter()
    m = Mundo(params, subcategorias, transicoes)
    cal = Calendario(params)
    etapas = [("cadastro", lambda: gerar_cadastro(m)),
              ("boletos", lambda: gerar_boletos(m)),
              ("chamados", lambda: gerar_chamados(m, cal)),
              ("reservas", lambda: gerar_reservas(m, cal)),
              ("atendimento", lambda: gerar_atendimento(m, cal, motivos))]
    for nome, f in etapas:
        t = time.perf_counter()
        f()
        log.info("gerado: %-12s %.2fs", nome, time.perf_counter() - t)
    log.info("geração em memória: %.1fs", time.perf_counter() - t0)
    return m
