from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.utils import timezone

from cadastro.models import Condominio, Morador, Prestador, Unidade
from contas.models import Usuario

STATUS = [
    ("aberto", "Aberto"), ("em_triagem", "Em triagem"), ("atribuido", "Atribuído"),
    ("em_execucao", "Em execução"), ("aguardando_morador", "Aguardando morador"),
    ("resolvido", "Resolvido"), ("fechado", "Fechado"), ("cancelado", "Cancelado"),
]
STATUS_NOMES = dict(STATUS)
PRIORIDADES = [("baixa", "Baixa"), ("media", "Média"), ("alta", "Alta"), ("urgente", "Urgente")]
CANAIS = [("telefone", "Telefone"), ("whatsapp", "WhatsApp"), ("email", "E-mail"),
          ("presencial", "Presencial"), ("interno", "Interno")]
STATUS_FINAIS = {"fechado", "cancelado"}


class Categoria(models.Model):
    nome = models.CharField(max_length=60)
    ativo = models.BooleanField()

    class Meta:
        managed = False
        db_table = "categorias_chamado"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Subcategoria(models.Model):
    categoria = models.ForeignKey(Categoria, models.DO_NOTHING, related_name="subcategorias")
    nome = models.CharField(max_length=80)
    sla_horas = models.IntegerField()
    prioridade_padrao = models.CharField(max_length=8)
    exige_unidade = models.BooleanField()
    ativo = models.BooleanField()

    class Meta:
        managed = False
        db_table = "subcategorias_chamado"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Chamado(models.Model):
    id = models.BigAutoField(primary_key=True)
    protocolo = models.CharField(max_length=20)
    condominio = models.ForeignKey(Condominio, models.DO_NOTHING)
    unidade = models.ForeignKey(Unidade, models.DO_NOTHING, null=True)
    morador = models.ForeignKey(Morador, models.DO_NOTHING, null=True)
    subcategoria = models.ForeignKey(Subcategoria, models.DO_NOTHING)
    local_descricao = models.CharField(max_length=120, null=True)
    descricao = models.TextField()
    prioridade = models.CharField(max_length=8, choices=PRIORIDADES)
    status = models.CharField(max_length=20, choices=STATUS)
    canal_origem = models.CharField(max_length=10, choices=CANAIS)
    prestador = models.ForeignKey(Prestador, models.DO_NOTHING, null=True)
    aberto_por = models.ForeignKey(Usuario, models.DO_NOTHING, db_column="aberto_por")
    prazo_sla = models.DateTimeField()
    criado_em = models.DateTimeField()
    atualizado_em = models.DateTimeField()
    resolvido_em = models.DateTimeField(null=True)
    fechado_em = models.DateTimeField(null=True)
    cancelado_em = models.DateTimeField(null=True)

    class Meta:
        managed = False
        db_table = "chamados"
        ordering = ["-criado_em"]

    @property
    def sla_estourado(self):
        referencia = self.resolvido_em or self.fechado_em
        if self.status == "cancelado":
            return False
        return (referencia or timezone.now()) > self.prazo_sla


class Transicao(models.Model):
    pk = models.CompositePrimaryKey("de", "para")
    de = models.CharField(max_length=20)
    para = models.CharField(max_length=20)
    perfis = ArrayField(models.TextField())
    exige_comentario = models.BooleanField()

    class Meta:
        managed = False
        db_table = "chamado_transicoes"


class Historico(models.Model):
    id = models.BigAutoField(primary_key=True)
    chamado = models.ForeignKey(Chamado, models.DO_NOTHING, related_name="historico")
    status_anterior = models.CharField(max_length=20, null=True)
    status_novo = models.CharField(max_length=20)
    usuario = models.ForeignKey(Usuario, models.DO_NOTHING)
    comentario = models.TextField(null=True)
    criado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "chamado_historico"
        ordering = ["criado_em", "id"]
