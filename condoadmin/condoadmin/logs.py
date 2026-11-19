"""Logs estruturados: todo registro carrega o usuário logado e, quando houver, a ação.

O middleware de autenticação preenche `usuario_atual`; os serviços logam com
`extra={"acao": "...", ...}`. No console sai uma linha JSON; via OTLP, os mesmos
campos viram atributos do log (o LoggingHandler do OTel copia os `extra`).
"""

import contextvars
import json
import logging

usuario_atual: contextvars.ContextVar[str] = contextvars.ContextVar("usuario_atual", default="-")

_PADRAO = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class ContextoFilter(logging.Filter):
    def filter(self, record):
        if not hasattr(record, "usuario"):
            record.usuario = usuario_atual.get()
        if not hasattr(record, "acao"):
            record.acao = None
        return True


class SanearAtributosFilter(logging.Filter):
    """Para o handler OTLP: atributos de log só aceitam tipos primitivos. O Django
    anexa `request` (WSGIRequest) aos erros de django.request; vira texto."""

    def filter(self, record):
        for chave, valor in list(vars(record).items()):
            if chave in _PADRAO or chave.startswith("_") or valor is None:
                continue
            if not isinstance(valor, (str, int, float, bool, bytes)):
                setattr(record, chave, str(valor))
        return True


class FormatadorEstruturado(logging.Formatter):
    def format(self, record):
        dados = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "nivel": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for chave, valor in vars(record).items():
            if chave not in _PADRAO and not chave.startswith("_") and valor is not None:
                dados[chave] = valor if isinstance(valor, (str, int, float, bool)) else str(valor)
        if record.exc_info:
            dados["exc"] = self.formatException(record.exc_info)
        return json.dumps(dados, ensure_ascii=False)


def log_acao(logger, acao, msg, **campos):
    """Atalho: logger.info com acao e campos extras estruturados."""
    logger.info(msg, extra={"acao": acao, **campos})
