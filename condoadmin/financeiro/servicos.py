"""Emissão da 2ª via (grava em boleto_emissoes; a trigger da outbox gera o evento)."""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from condoadmin.logs import log_acao
from contas.auditoria import auditar
from financeiro import calculo, febraban
from financeiro.models import Boleto, BoletoEmissao

logger = logging.getLogger("condoadmin.financeiro")

CANAIS = [("telefone", "Telefone"), ("whatsapp", "WhatsApp"), ("email", "E-mail"),
          ("presencial", "Presencial")]


class EmissaoRecusada(Exception):
    pass


def boleto_emitivel(boleto) -> bool:
    return boleto.status == "aberto"


def simular(boleto, vencimento_novo=None):
    condo = boleto.unidade.condominio
    hoje = timezone.localdate()
    if vencimento_novo is None:
        vencimento_novo = calculo.vencimento_sugerido(hoje, boleto.vencimento,
                                                      settings.SEGUNDA_VIA_PRAZO_DIAS)
    return calculo.calcular(boleto.valor_original, boleto.vencimento, vencimento_novo,
                            condo.multa_pct, condo.juros_mes_pct)


def codigos_da_emissao(emissao):
    """Linha digitável e código de barras da 2ª via (determinísticos: não são gravados,
    porque boleto_emissoes não tem essas colunas)."""
    b = emissao.boleto
    c = b.unidade.condominio
    return febraban.gerar(c.banco_codigo, c.carteira, c.agencia, c.conta, b.nosso_numero,
                          emissao.vencimento_novo, emissao.valor_atualizado)


def emitir_segunda_via(request, boleto_id, canal, vencimento_novo):
    with transaction.atomic():
        boleto = (Boleto.objects.select_for_update(of=("self",))
                  .select_related("unidade__condominio", "unidade__bloco").get(id=boleto_id))
        if not boleto_emitivel(boleto):
            raise EmissaoRecusada("Boleto não está em aberto.")
        hoje = timezone.localdate()
        if not (hoje <= vencimento_novo <= hoje + timedelta(days=30)):
            raise EmissaoRecusada("Novo vencimento inválido.")
        sv = simular(boleto, vencimento_novo)
        # Valida que a linha digitável é gerável antes de gravar (banco suportado etc.)
        c = boleto.unidade.condominio
        febraban.gerar(c.banco_codigo, c.carteira, c.agencia, c.conta, boleto.nosso_numero,
                       sv.vencimento_novo, sv.valor_atualizado)
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO boleto_emissoes (protocolo, boleto_id, usuario_id, canal, "
                "vencimento_novo, valor_atualizado, multa, juros, dias_atraso, link_expira_em) "
                "VALUES (gerar_protocolo('SV'), %s, %s, %s, %s, %s, %s, %s, %s, "
                "now() + make_interval(hours => %s)) RETURNING id",
                [boleto.id, request.usuario.id, canal, sv.vencimento_novo, sv.valor_atualizado,
                 sv.multa, sv.juros, sv.dias_atraso, settings.SEGUNDA_VIA_LINK_HORAS])
            (emissao_id,) = cur.fetchone()
        emissao = BoletoEmissao.objects.select_related("boleto__unidade__condominio").get(id=emissao_id)
        auditar(request, "emitir_2via", "boleto", boleto.id, {
            "protocolo": emissao.protocolo, "canal": canal,
            "valor_atualizado": str(sv.valor_atualizado), "vencimento_novo": sv.vencimento_novo})
    log_acao(logger, "emitir_2via", "2ª via emitida", protocolo=emissao.protocolo,
             boleto_id=boleto.id, valor=str(sv.valor_atualizado))
    return emissao


def registrar_download(token):
    """Incrementa downloads se o link ainda vale. Retorna a emissão ou None."""
    with connection.cursor() as cur:
        cur.execute("UPDATE boleto_emissoes SET downloads = downloads + 1 "
                    "WHERE token_link = %s AND link_expira_em > now() RETURNING id", [str(token)])
        linha = cur.fetchone()
    if not linha:
        return None
    return BoletoEmissao.objects.select_related(
        "boleto__unidade__condominio", "boleto__unidade__bloco").get(id=linha[0])


