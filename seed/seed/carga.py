"""Grava o mundo gerado no CondoAdmin e no CRM (idempotente) e imprime o resumo."""
from __future__ import annotations

import logging
import time

import psycopg

from . import db
from .modelo import TRANSICOES, Mundo, Subcategoria
from .senhas import Senhas, confere, precisa_refazer

log = logging.getLogger("seed")

# ordem de carga (respeita as FKs) e colunas gravadas
COLUNAS_CA: dict[str, list[str]] = {
    "condominios": ["id", "codigo", "nome", "cnpj", "logradouro", "numero", "bairro", "cidade", "uf", "cep",
                    "sindico_nome", "dia_vencimento", "multa_pct", "juros_mes_pct", "banco_codigo", "agencia",
                    "conta", "carteira", "ativo", "criado_em"],
    "blocos": ["id", "condominio_id", "nome"],
    "unidades": ["id", "condominio_id", "bloco_id", "numero", "tipo", "area_m2", "fracao_ideal", "vagas", "ativo"],
    "moradores": ["id", "nome", "cpf", "data_nascimento", "email", "observacoes", "criado_em", "atualizado_em"],
    "morador_telefones": ["id", "morador_id", "numero", "tipo", "whatsapp", "principal"],
    "vinculos": ["id", "morador_id", "unidade_id", "tipo", "responsavel_financeiro", "inicio", "fim"],
    "prestadores": ["id", "razao_social", "nome_fantasia", "cnpj", "telefone", "email", "especialidades",
                    "ativo", "criado_em"],
    "usuarios": ["id", "login", "nome", "email", "senha_hash", "perfil", "prestador_id", "totp_secret",
                 "totp_ativo", "tentativas_falhas", "bloqueado_ate", "senha_alterada_em", "ultimo_login",
                 "ativo", "criado_em"],
    "usuario_condominios": ["usuario_id", "condominio_id"],
    "espacos_comuns": ["id", "condominio_id", "nome", "capacidade", "antecedencia_min_horas",
                       "antecedencia_max_dias", "limite_mensal_por_unidade", "horario_abertura",
                       "horario_fechamento", "duracao_max_horas", "cancelamento_min_horas", "taxa_reserva",
                       "bloqueia_inadimplente", "ativo"],
    "boletos": ["id", "unidade_id", "competencia", "vencimento", "valor_original", "nosso_numero",
                "linha_digitavel", "codigo_barras", "status", "valor_pago", "pago_em", "criado_em"],
    "boleto_itens": ["id", "boleto_id", "descricao", "valor"],
    "boleto_emissoes": ["id", "protocolo", "boleto_id", "usuario_id", "canal", "vencimento_novo",
                        "valor_atualizado", "multa", "juros", "dias_atraso", "token_link", "link_expira_em",
                        "downloads", "emitido_em"],
    "chamados": ["id", "protocolo", "condominio_id", "unidade_id", "morador_id", "subcategoria_id",
                 "local_descricao", "descricao", "prioridade", "status", "canal_origem", "prestador_id",
                 "aberto_por", "prazo_sla", "criado_em", "atualizado_em", "resolvido_em", "fechado_em",
                 "cancelado_em"],
    "chamado_historico": ["id", "chamado_id", "status_anterior", "status_novo", "usuario_id", "comentario",
                          "criado_em"],
    "reservas": ["id", "protocolo", "espaco_id", "unidade_id", "morador_id", "data", "inicio", "fim",
                 "convidados", "status", "criado_por", "criado_em", "cancelado_em", "motivo_cancelamento"],
    "lista_espera": ["id", "espaco_id", "unidade_id", "morador_id", "data", "inicio", "fim", "status",
                     "reserva_id", "criado_por", "criado_em"],
}
COLUNAS_CRM: dict[str, list[str]] = {
    "atendentes": ["id", "login", "nome", "email", "senha_hash", "papel", "ativo", "tentativas_falhas",
                   "bloqueado_ate", "criado_em"],
    "moradores": ["id", "ref_condoadmin", "nome", "cpf", "email", "unidades_resumo", "sincronizado_em",
                  "criado_em", "atualizado_em"],
    "canais_contato": ["id", "morador_id", "tipo", "valor", "principal", "verificado", "origem", "criado_em"],
    "interacoes": ["id", "protocolo", "morador_id", "canal", "contato_valor", "direcao", "motivo_id", "resumo",
                   "atendente_id", "resultado", "referencia_externa", "iniciado_em", "finalizado_em", "origem",
                   "criado_em"],
}
# Tabelas de dados (o --reset esvazia); as de referência ficam.
DADOS_CA = ["django_session", "auditoria", "outbox", "lista_espera", "reservas", "espacos_comuns", "chamado_historico", "chamados",
            "boleto_emissoes", "boleto_itens", "boletos", "usuario_condominios", "usuarios", "prestadores",
            "vinculos", "morador_telefones", "moradores", "unidades", "blocos", "condominios",
            "protocolo_sequencias"]
REFERENCIA_CA = ["categorias_chamado", "subcategorias_chamado", "chamado_transicoes", "schema_migrations"]
DADOS_CRM = ["idempotencia", "api_tokens", "sessoes_web", "outbox", "interacoes", "canais_contato", "moradores",
             "atendentes", "protocolo_sequencias"]
REFERENCIA_CRM = ["motivos_contato", "schema_migrations"]


# --------------------------------------------------------------------------- referência
def ler_referencia(ca: psycopg.Connection, crm: psycopg.Connection):
    with ca.cursor() as cur:
        cur.execute("""SELECT s.id, c.nome, s.nome, s.sla_horas, s.prioridade_padrao, s.exige_unidade
                       FROM subcategorias_chamado s JOIN categorias_chamado c ON c.id = s.categoria_id
                       WHERE s.ativo AND c.ativo ORDER BY c.nome, s.nome""")
        subs = [Subcategoria(*r) for r in cur.fetchall()]
        cur.execute("SELECT de, para, perfis FROM chamado_transicoes")
        trans = {(de, para): tuple(perfis) for de, para, perfis in cur.fetchall()}
    with crm.cursor() as cur:
        cur.execute("SELECT codigo, id, grupo FROM motivos_contato")
        motivos = {cod: (i, g) for cod, i, g in cur.fetchall()}
    ca.commit()
    crm.commit()
    if not subs:
        raise SystemExit("subcategorias_chamado vazia: aplique condoadmin/sql/003_dados_referencia.sql")
    if {k: set(v) for k, v in trans.items()} != {k: set(v) for k, v in TRANSICOES.items()}:
        raise SystemExit("chamado_transicoes no banco difere da máquina de estados conhecida pelo seed")
    return subs, trans, motivos


def reset(ca: psycopg.Connection, crm: psycopg.Connection) -> None:
    for conn, tabelas in ((ca, DADOS_CA), (crm, DADOS_CRM)):
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            existentes = {r[0] for r in cur.fetchall()}
            alvo = [t for t in tabelas if t in existentes]
            cur.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in alvo) + " RESTART IDENTITY CASCADE")
        conn.commit()
    log.info("reset: tabelas de dados esvaziadas (referência preservada)")


def verificar_compatibilidade(ca: psycopg.Connection, crm: psycopg.Connection, m: Mundo) -> None:
    """Evita misturar cargas de sementes/datas diferentes (o que quebraria a coerência por id)."""
    c1 = m.ca["condominios"][0]
    ch1 = m.ca["chamados"][0]
    it1 = m.crm["interacoes"][0]
    erros = []
    with ca.cursor() as cur:
        cur.execute("SELECT cnpj FROM condominios WHERE id = 1")
        r = cur.fetchone()
        if r and r[0] != c1["cnpj"]:
            erros.append("condominios")
        cur.execute("SELECT protocolo, criado_em FROM chamados WHERE id = 1")
        r = cur.fetchone()
        if r and (r[0], r[1]) != (ch1["protocolo"], ch1["criado_em"]):
            erros.append("chamados")
        cur.execute("SELECT count(*) FROM condominios")
        vazio_ca = cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM chamados")
        if vazio_ca and cur.fetchone()[0] > 0:
            erros.append("chamados sem condomínios")
    with crm.cursor() as cur:
        cur.execute("SELECT count(*), count(*) FILTER (WHERE id = %s) FROM interacoes", (it1["id"],))
        n, achou = cur.fetchone()
        if n and not achou:
            erros.append("interacoes (CRM)")
    ca.commit()
    crm.commit()
    if erros:
        raise SystemExit(
            "Os bancos já têm dados gerados com outra --seed/--data-referencia (" + ", ".join(erros) + "). "
            "Rode com os mesmos parâmetros da carga anterior ou use --reset.")


# --------------------------------------------------------------------------- senhas
def _logins_existentes(conn: psycopg.Connection, tabela: str) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT login::text, senha_hash FROM {tabela}")
        r = dict(cur.fetchall())
    conn.commit()
    return r


def preparar_senhas(ca: psycopg.Connection, crm: psycopg.Connection, m: Mundo, senhas: Senhas) -> list[tuple]:
    """Preenche senha_hash dos usuários novos; devolve UPDATEs para os existentes (só com SEED_SENHA_PADRAO)."""
    exist_ca = _logins_existentes(ca, "usuarios")
    exist_crm = _logins_existentes(crm, "atendentes")
    atualizar = []
    for sistema, linhas, exist in (("condoadmin", m.ca["usuarios"], exist_ca), ("crm", m.crm["atendentes"], exist_crm)):
        for u in linhas:
            atual = exist.get(u["login"])
            if atual is None:
                u["senha_hash"] = senhas.hash_para(sistema, u["login"])
            elif senhas.padrao and (precisa_refazer(atual) or not confere(atual, senhas.padrao)):
                u["senha_hash"] = senhas.hash_para(sistema, u["login"])
                atualizar.append((sistema, u["login"], u["senha_hash"]))
            elif precisa_refazer(atual):
                # senha aleatória desconhecida: não dá para refazer o hash; avisa (a app refaz no login)
                log.warning("%s.%s: hash com parâmetros antigos e sem SEED_SENHA_PADRAO; "
                            "será refeito no próximo login", sistema, u["login"])
                u["senha_hash"] = atual
            else:
                u["senha_hash"] = atual
    return atualizar


# --------------------------------------------------------------------------- carga
def carregar_condoadmin(conn: psycopg.Connection, m: Mundo, atualizar_senhas: list[tuple]) -> dict[str, tuple]:
    res = {}
    with db.triggers_desligadas(conn, list(COLUNAS_CA)):
        with conn.cursor() as cur:
            for tabela, colunas in COLUNAS_CA.items():
                t = time.perf_counter()
                res[tabela] = db.carregar(cur, tabela, colunas, m.ca[tabela])
                log.info("condoadmin.%-20s %6d/%6d linhas novas (%.2fs)", tabela, *res[tabela], time.perf_counter() - t)
            for tabela, colunas in COLUNAS_CA.items():
                if "id" in colunas:
                    db.ajustar_sequencia(cur, tabela)
            db.atualizar_protocolos(cur, [("chamados", "protocolo"), ("reservas", "protocolo"),
                                          ("boleto_emissoes", "protocolo")])
            for sistema, login, h in atualizar_senhas:
                if sistema == "condoadmin":
                    cur.execute("UPDATE usuarios SET senha_hash = %s, senha_alterada_em = now() WHERE login = %s",
                                (h, login))
                    log.info("condoadmin: senha de %s redefinida para SEED_SENHA_PADRAO", login)
    conn.commit()
    return res


def carregar_crm(conn: psycopg.Connection, m: Mundo, atualizar_senhas: list[tuple]) -> dict[str, tuple]:
    res = {}
    with db.triggers_desligadas(conn, list(COLUNAS_CRM)):
        with conn.cursor() as cur:
            for tabela, colunas in COLUNAS_CRM.items():
                t = time.perf_counter()
                res[tabela] = db.carregar(cur, tabela, colunas, m.crm[tabela],
                                          jsonb=("unidades_resumo",) if tabela == "moradores" else ())
                log.info("crm.%-27s %6d/%6d linhas novas (%.2fs)", tabela, *res[tabela], time.perf_counter() - t)
            db.atualizar_protocolos(cur, [("interacoes", "protocolo")])
            for sistema, login, h in atualizar_senhas:
                if sistema == "crm":
                    cur.execute("UPDATE atendentes SET senha_hash = %s WHERE login = %s", (h, login))
                    log.info("crm: senha de %s redefinida para SEED_SENHA_PADRAO", login)
    conn.commit()
    return res


# --------------------------------------------------------------------------- resumo
def _q(conn: psycopg.Connection, sql: str, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        r = cur.fetchall()
    conn.commit()
    return r


def resumo(ca: psycopg.Connection, crm: psycopg.Connection, data_ref) -> str:
    out = []
    out.append("\n=== Contagens por tabela ===")
    for nome, conn, tabelas in (("condoadmin", ca, list(COLUNAS_CA) + ["protocolo_sequencias", "outbox"]),
                                ("crm", crm, list(COLUNAS_CRM) + ["protocolo_sequencias", "outbox"])):
        for t in tabelas:
            n = _q(conn, f'SELECT count(*) FROM "{t}"')[0][0]
            out.append(f"  {nome}.{t:<22} {n:>8}")

    out.append("\n=== Inadimplência por competência (boletos já vencidos) ===")
    out.append("  competência  boletos  pagos em dia  pagos c/ atraso  em aberto/acordo  % atraso  % em aberto")
    for comp, n, emdia, atraso, aberto in _q(ca, """
        SELECT to_char(competencia, 'YYYY-MM'), count(*),
               count(*) FILTER (WHERE status = 'pago' AND pago_em <= vencimento),
               count(*) FILTER (WHERE status = 'pago' AND pago_em > vencimento),
               count(*) FILTER (WHERE status IN ('aberto', 'acordo'))
        FROM boletos WHERE vencimento < %s GROUP BY 1 ORDER BY 1""", (data_ref,)):
        out.append(f"  {comp}      {n:>6}  {emdia:>12}  {atraso:>15}  {aberto:>16}  "
                   f"{100 * (atraso + aberto) / n:>7.1f}%  {100 * aberto / n:>10.1f}%")

    out.append("\n=== Motivos das interações (CRM) ===")
    tot = _q(crm, "SELECT count(*) FROM interacoes")[0][0] or 1
    for cod, n in _q(crm, """SELECT mo.codigo, count(*) FROM interacoes i JOIN motivos_contato mo ON mo.id = i.motivo_id
                             GROUP BY 1 ORDER BY 2 DESC"""):
        out.append(f"  {cod:<22} {n:>6}  {100 * n / tot:5.1f}%")
    for rot, sqlq in (("canal", "SELECT canal, count(*) FROM interacoes GROUP BY 1 ORDER BY 2 DESC"),
                      ("resultado", "SELECT resultado, count(*) FROM interacoes GROUP BY 1 ORDER BY 2 DESC")):
        out.append(f"  por {rot}: " + ", ".join(f"{k} {100 * n / tot:.1f}%" for k, n in _q(crm, sqlq)))
    ni = _q(crm, "SELECT count(*) FROM interacoes WHERE morador_id IS NULL")[0][0]
    out.append(f"  não identificados: {ni} ({100 * ni / tot:.1f}%)")

    out.append("\n=== Estados dos chamados ===")
    totc = _q(ca, "SELECT count(*) FROM chamados")[0][0] or 1
    for st, n in _q(ca, "SELECT status, count(*) FROM chamados GROUP BY 1 ORDER BY 2 DESC"):
        out.append(f"  {st:<20} {n:>6}  {100 * n / totc:5.1f}%")
    nres, fora = _q(ca, """SELECT count(*), count(*) FILTER (WHERE resolvido_em > prazo_sla)
                           FROM chamados WHERE resolvido_em IS NOT NULL""")[0]
    abertos_vencidos = _q(ca, """SELECT count(*) FROM chamados WHERE resolvido_em IS NULL
                                 AND status NOT IN ('cancelado') AND prazo_sla < %s::date""", (data_ref,))[0][0]
    out.append(f"  resolvidos fora do SLA: {fora} de {nres} ({100 * fora / max(nres, 1):.1f}%); "
               f"em andamento com SLA estourado: {abertos_vencidos}")

    out.append("\n=== Reservas ===")
    out.append("  " + ", ".join(f"{s} {n}" for s, n in _q(ca, "SELECT status, count(*) FROM reservas GROUP BY 1 ORDER BY 2 DESC")))
    out.append("  lista de espera: " + ", ".join(f"{s} {n}" for s, n in _q(ca, "SELECT status, count(*) FROM lista_espera GROUP BY 1 ORDER BY 2 DESC")))
    return "\n".join(out)
