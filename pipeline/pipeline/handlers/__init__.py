"""Handlers por `type` do CloudEvent. Cada handler recebe um cursor dentro da transação
do consumer e o Evento já validado; não faz COMMIT. Tipos sem handler são só
registrados em eventos_recebidos (ex.: morador.atualizado)."""
from __future__ import annotations

from typing import Callable

from ..envelope import Evento
from . import boletos, chamados, interacoes, reservas

Handler = Callable[[object, Evento], None]

HANDLERS: dict[str, Handler] = {
    "chamado.criado": chamados.aplicar,
    "chamado.status_alterado": chamados.aplicar,
    "boleto.segunda_via_emitida": boletos.aplicar,
    "reserva.criada": reservas.aplicar_reserva,
    "reserva.status_alterado": reservas.aplicar_reserva,
    "interacao.registrada": interacoes.aplicar,
}


def handler_para(tipo: str) -> Handler | None:
    h = HANDLERS.get(tipo)
    if h is None and tipo.startswith("reserva.lista_espera_"):
        return reservas.aplicar_lista_espera
    return h
