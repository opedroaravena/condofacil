from django.db import models

from cadastro.models import Condominio, Morador, Unidade
from contas.models import Usuario


class Espaco(models.Model):
    condominio = models.ForeignKey(Condominio, models.DO_NOTHING, related_name="espacos")
    nome = models.CharField(max_length=60)
    capacidade = models.SmallIntegerField()
    antecedencia_min_horas = models.IntegerField()
    antecedencia_max_dias = models.IntegerField()
    limite_mensal_por_unidade = models.SmallIntegerField()
    horario_abertura = models.TimeField()
    horario_fechamento = models.TimeField()
    duracao_max_horas = models.SmallIntegerField()
    cancelamento_min_horas = models.IntegerField()
    taxa_reserva = models.DecimalField(max_digits=8, decimal_places=2)
    bloqueia_inadimplente = models.BooleanField()
    ativo = models.BooleanField()

    class Meta:
        managed = False
        db_table = "espacos_comuns"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Reserva(models.Model):
    id = models.BigAutoField(primary_key=True)
    protocolo = models.CharField(max_length=20)
    espaco = models.ForeignKey(Espaco, models.DO_NOTHING, related_name="reservas")
    unidade = models.ForeignKey(Unidade, models.DO_NOTHING)
    morador = models.ForeignKey(Morador, models.DO_NOTHING)
    data = models.DateField()
    inicio = models.TimeField()
    fim = models.TimeField()
    convidados = models.SmallIntegerField()
    status = models.CharField(max_length=10)
    criado_por = models.ForeignKey(Usuario, models.DO_NOTHING, db_column="criado_por")
    criado_em = models.DateTimeField()
    cancelado_em = models.DateTimeField(null=True)
    motivo_cancelamento = models.CharField(max_length=200, null=True)

    class Meta:
        managed = False
        db_table = "reservas"
        ordering = ["data", "inicio"]


class ListaEspera(models.Model):
    id = models.BigAutoField(primary_key=True)
    espaco = models.ForeignKey(Espaco, models.DO_NOTHING, related_name="lista_espera")
    unidade = models.ForeignKey(Unidade, models.DO_NOTHING)
    morador = models.ForeignKey(Morador, models.DO_NOTHING)
    data = models.DateField()
    inicio = models.TimeField()
    fim = models.TimeField()
    status = models.CharField(max_length=10)
    reserva = models.ForeignKey(Reserva, models.DO_NOTHING, null=True)
    criado_por = models.ForeignKey(Usuario, models.DO_NOTHING, db_column="criado_por")
    criado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "lista_espera"
        ordering = ["criado_em", "id"]
