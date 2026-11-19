from django.db import models
from django.utils import timezone

from cadastro.models import Unidade
from contas.models import Usuario


class Boleto(models.Model):
    id = models.BigAutoField(primary_key=True)
    unidade = models.ForeignKey(Unidade, models.DO_NOTHING, related_name="boletos")
    competencia = models.DateField()
    vencimento = models.DateField()
    valor_original = models.DecimalField(max_digits=10, decimal_places=2)
    nosso_numero = models.CharField(max_length=20)
    linha_digitavel = models.CharField(max_length=54)
    codigo_barras = models.CharField(max_length=44)
    status = models.CharField(max_length=10)
    valor_pago = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    pago_em = models.DateField(null=True)
    criado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "boletos"
        ordering = ["-competencia"]

    @property
    def status_exibicao(self):
        """'vencido' é derivado: aberto com vencimento anterior a hoje."""
        if self.status == "aberto" and self.vencimento < timezone.localdate():
            return "vencido"
        return self.status

    @property
    def dias_vencido(self):
        return max(0, (timezone.localdate() - self.vencimento).days)


class BoletoItem(models.Model):
    id = models.BigAutoField(primary_key=True)
    boleto = models.ForeignKey(Boleto, models.DO_NOTHING, related_name="itens")
    descricao = models.CharField(max_length=80)
    valor = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        managed = False
        db_table = "boleto_itens"
        ordering = ["id"]


class BoletoEmissao(models.Model):
    id = models.BigAutoField(primary_key=True)
    protocolo = models.CharField(max_length=20)
    boleto = models.ForeignKey(Boleto, models.DO_NOTHING, related_name="emissoes")
    usuario = models.ForeignKey(Usuario, models.DO_NOTHING)
    canal = models.CharField(max_length=10)
    vencimento_novo = models.DateField()
    valor_atualizado = models.DecimalField(max_digits=10, decimal_places=2)
    multa = models.DecimalField(max_digits=10, decimal_places=2)
    juros = models.DecimalField(max_digits=10, decimal_places=2)
    dias_atraso = models.IntegerField()
    token_link = models.UUIDField()
    link_expira_em = models.DateTimeField()
    downloads = models.IntegerField()
    emitido_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "boleto_emissoes"
        ordering = ["-emitido_em"]

    @property
    def link_valido(self):
        return self.link_expira_em > timezone.now()
