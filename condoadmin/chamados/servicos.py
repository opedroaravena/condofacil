"""Chamados: abertura, transições (validadas pela trigger) e histórico."""

import logging

from django.db import DatabaseError, connection, transaction

from condoadmin.db import (CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE, definir_contexto,
                           diagnostico, sqlstate)
from condoadmin.logs import log_acao
from contas.auditoria import auditar

logger = logging.getLogger("condoadmin.chamados")


class TransicaoRecusada(Exception):
    pass


def transicoes_disponiveis(status, perfil):
    """Botões da tela: as transições a partir de `status` permitidas ao perfil."""
    with connection.cursor() as cur:
        cur.execute("SELECT para, exige_comentario FROM chamado_transicoes "
                    "WHERE de = %s AND %s = ANY (perfis) ORDER BY para", [status, perfil])
        return [{"para": p, "exige_comentario": e} for p, e in cur.fetchall()]


def transicao(de, para):
    with connection.cursor() as cur:
        cur.execute("SELECT perfis, exige_comentario FROM chamado_transicoes "
                    "WHERE de = %s AND para = %s", [de, para])
        linha = cur.fetchone()
    return {"perfis": linha[0], "exige_comentario": linha[1]} if linha else None


def criar_chamado(request, d):
    """Insere o chamado; a trigger gera protocolo CH- e prazo_sla, e a outbox o evento."""
    usuario = request.usuario
    with transaction.atomic():
        definir_contexto(usuario)
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO chamados (condominio_id, unidade_id, morador_id, subcategoria_id, "
                "local_descricao, descricao, prioridade, canal_origem, aberto_por, protocolo, prazo_sla) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL) RETURNING id, protocolo",
                [d["condominio"].id, d["unidade"].id if d.get("unidade") else None,
                 d["morador"].id if d.get("morador") else None, d["subcategoria"].id,
                 d.get("local_descricao") or None, d["descricao"].strip(), d["prioridade"],
                 d["canal_origem"], usuario.id])
            chamado_id, protocolo = cur.fetchone()
            cur.execute("INSERT INTO chamado_historico (chamado_id, status_anterior, status_novo, "
                        "usuario_id, comentario) VALUES (%s, NULL, 'aberto', %s, %s)",
                        [chamado_id, usuario.id, "Chamado aberto"])
        auditar(request, "abrir_chamado", "chamado", chamado_id, {"protocolo": protocolo})
    log_acao(logger, "abrir_chamado", "chamado aberto", protocolo=protocolo, chamado_id=chamado_id)
    return chamado_id, protocolo


def mudar_status(request, chamado_id, status_esperado, para, comentario="", prestador_id=None):
    """Muda o status. A validade da transição e do perfil é da TRIGGER (não duplicamos a
    regra aqui de propósito: um POST forjado cai nela). A app só garante o que a trigger
    não vê: comentário obrigatório, prestador na atribuição e visibilidade do prestador."""
    usuario = request.usuario
    comentario = (comentario or "").strip()
    t = transicao(status_esperado, para)
    if t and t["exige_comentario"] and not comentario:
        raise TransicaoRecusada("Esta ação exige um comentário.")
    if para == "atribuido" and not prestador_id:
        raise TransicaoRecusada("Selecione o prestador.")
    try:
        with transaction.atomic():
            definir_contexto(usuario)
            with connection.cursor() as cur:
                cur.execute("SELECT status, prestador_id FROM chamados WHERE id = %s FOR UPDATE",
                            [chamado_id])
                linha = cur.fetchone()
                if linha is None:
                    raise TransicaoRecusada("Chamado não encontrado.")
                atual, prestador_atual = linha
                if atual != status_esperado:
                    raise TransicaoRecusada("O chamado foi alterado por outra pessoa. Confira o "
                                            "status atual e tente de novo.")
                if usuario.perfil == "prestador" and prestador_atual != usuario.prestador_id:
                    raise TransicaoRecusada("Chamado não atribuído à sua empresa.")
                novo_prestador = prestador_atual
                if para == "atribuido":
                    cur.execute("SELECT 1 FROM prestadores WHERE id = %s AND ativo", [prestador_id])
                    if not cur.fetchone():
                        raise TransicaoRecusada("Prestador inválido.")
                    novo_prestador = int(prestador_id)
                elif atual == "atribuido" and para == "em_triagem":
                    novo_prestador = None  # recusa/reatribuição: volta para a fila da triagem
                cur.execute("UPDATE chamados SET status = %s, prestador_id = %s WHERE id = %s",
                            [para, novo_prestador, chamado_id])
                cur.execute("INSERT INTO chamado_historico (chamado_id, status_anterior, status_novo, "
                            "usuario_id, comentario) VALUES (%s, %s, %s, %s, %s)",
                            [chamado_id, atual, para, usuario.id, comentario or None])
            auditar(request, "mudar_status_chamado", "chamado", chamado_id,
                    {"de": atual, "para": para, "prestador_id": novo_prestador})
    except DatabaseError as e:
        estado = sqlstate(e)
        diag = diagnostico(e)
        logger.warning("transição recusada pelo banco", extra={
            "acao": "mudar_status_chamado", "chamado_id": chamado_id, "para": para,
            "sqlstate": estado, "detalhe": getattr(diag, "message_primary", None)})
        if estado == INSUFFICIENT_PRIVILEGE:
            raise TransicaoRecusada("Seu perfil não pode realizar esta mudança de status.") from e
        if estado == CHECK_VIOLATION:
            raise TransicaoRecusada("Mudança de status não permitida para este chamado.") from e
        raise
    log_acao(logger, "mudar_status_chamado", "status do chamado alterado",
             chamado_id=chamado_id, de=status_esperado, para=para)


def comentar(request, chamado_id, comentario):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SELECT status FROM chamados WHERE id = %s FOR UPDATE", [chamado_id])
        (status,) = cur.fetchone()
        cur.execute("INSERT INTO chamado_historico (chamado_id, status_anterior, status_novo, "
                    "usuario_id, comentario) VALUES (%s, %s, %s, %s, %s)",
                    [chamado_id, status, status, request.usuario.id, comentario.strip()])
