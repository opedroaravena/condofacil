"""Estrutura em memória do "mundo" gerado, antes de ir para os bancos."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .util import Params

# Máquina de estados de condoadmin/sql/001_schema.sql (chamado_transicoes). A carga confere
# esta cópia com a tabela do banco antes de gerar qualquer coisa.
TRANSICOES: dict[tuple[str, str], tuple[str, ...]] = {
    ("aberto", "em_triagem"): ("atendente", "gestor"),
    ("aberto", "cancelado"): ("atendente", "gestor"),
    ("em_triagem", "atribuido"): ("atendente", "gestor"),
    ("em_triagem", "aguardando_morador"): ("atendente", "gestor"),
    ("em_triagem", "cancelado"): ("atendente", "gestor"),
    ("atribuido", "em_execucao"): ("prestador",),
    ("atribuido", "em_triagem"): ("prestador", "gestor"),
    ("em_execucao", "aguardando_morador"): ("prestador",),
    ("em_execucao", "resolvido"): ("prestador",),
    ("aguardando_morador", "em_triagem"): ("atendente", "gestor"),
    ("aguardando_morador", "em_execucao"): ("prestador",),
    ("aguardando_morador", "cancelado"): ("atendente", "gestor"),
    ("resolvido", "fechado"): ("atendente", "gestor"),
    ("resolvido", "em_execucao"): ("atendente", "gestor"),
}
EXIGE_COMENTARIO = {("aberto", "cancelado"), ("em_triagem", "aguardando_morador"),
                    ("em_triagem", "cancelado"), ("atribuido", "em_triagem"),
                    ("em_execucao", "aguardando_morador"), ("em_execucao", "resolvido"),
                    ("aguardando_morador", "cancelado"), ("resolvido", "em_execucao")}


@dataclass(frozen=True)
class Subcategoria:
    id: int
    categoria: str
    nome: str
    sla_horas: int
    prioridade: str
    exige_unidade: bool


class Mundo:
    def __init__(self, params: Params, subcategorias: list[Subcategoria],
                 transicoes: dict[tuple[str, str], tuple[str, ...]] | None = None):
        self.p = params
        self.subcategorias = subcategorias
        self.transicoes = transicoes or TRANSICOES
        # linhas por tabela (chaves = colunas; chaves começando com "_" não vão para o banco)
        self.ca: dict[str, list[dict]] = defaultdict(list)    # condoadmin
        self.crm: dict[str, list[dict]] = defaultdict(list)   # crm
        # índices
        self.unidades_por_condo: dict[int, list[dict]] = defaultdict(list)
        self.residentes: dict[int, list[tuple[int, str, bool]]] = defaultdict(list)  # unidade -> (morador, tipo, resp)
        self.resp_fin: dict[int, int] = {}
        self.unidades_do_morador: dict[int, list[int]] = defaultdict(list)
        self.telefones: dict[int, list[dict]] = defaultdict(list)
        self.condo: dict[int, dict] = {}
        self.unidade: dict[int, dict] = {}
        self.morador: dict[int, dict] = {}
        self.usuario_por_login: dict[str, dict] = {}
        self.gestor_do_condo: dict[int, int] = {}
        self.prestador_usuario: dict[int, int] = {}          # prestador_id -> usuario_id
        self.cronicas: set[int] = set()                      # unidades inadimplentes crônicas
        self.boletos_por_unidade: dict[int, list[dict]] = defaultdict(list)
        self.interacoes: list[dict] = []                     # CRM (montadas no fim)

    def proximo_id(self, tabela: str) -> int:
        return len(self.ca[tabela]) + 1
