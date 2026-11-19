"""Cadastro (managed=False: o schema vive em sql/001_schema.sql)."""

from django.db import models


class Condominio(models.Model):
    codigo = models.CharField(max_length=6, unique=True)
    nome = models.CharField(max_length=120)
    cnpj = models.CharField(max_length=14)
    logradouro = models.CharField(max_length=150)
    numero = models.CharField(max_length=10)
    bairro = models.CharField(max_length=80)
    cidade = models.CharField(max_length=80)
    uf = models.CharField(max_length=2)
    cep = models.CharField(max_length=8)
    sindico_nome = models.CharField(max_length=120, null=True)
    dia_vencimento = models.SmallIntegerField()
    multa_pct = models.DecimalField(max_digits=4, decimal_places=2)
    juros_mes_pct = models.DecimalField(max_digits=4, decimal_places=2)
    banco_codigo = models.CharField(max_length=3)
    agencia = models.CharField(max_length=5)
    conta = models.CharField(max_length=12)
    carteira = models.CharField(max_length=3)
    ativo = models.BooleanField()
    criado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "condominios"
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} · {self.nome}"


class Bloco(models.Model):
    condominio = models.ForeignKey(Condominio, models.DO_NOTHING, related_name="blocos")
    nome = models.CharField(max_length=30)

    class Meta:
        managed = False
        db_table = "blocos"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Unidade(models.Model):
    condominio = models.ForeignKey(Condominio, models.DO_NOTHING, related_name="unidades")
    bloco = models.ForeignKey(Bloco, models.DO_NOTHING, null=True, related_name="unidades")
    numero = models.CharField(max_length=10)
    tipo = models.CharField(max_length=12)
    area_m2 = models.DecimalField(max_digits=7, decimal_places=2)
    fracao_ideal = models.DecimalField(max_digits=9, decimal_places=6)
    vagas = models.SmallIntegerField()
    ativo = models.BooleanField()

    class Meta:
        managed = False
        db_table = "unidades"

    @property
    def descricao(self):
        return f"Bloco {self.bloco.nome} · {self.numero}" if self.bloco_id else self.numero

    def __str__(self):
        return self.descricao


class Morador(models.Model):
    nome = models.CharField(max_length=120)
    cpf = models.CharField(max_length=11)
    data_nascimento = models.DateField(null=True)
    email = models.CharField(max_length=254, null=True)
    observacoes = models.TextField(null=True)
    criado_em = models.DateTimeField()
    atualizado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "moradores"
        ordering = ["nome"]

    @property
    def cpf_formatado(self):
        c = (self.cpf or "").strip()
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}" if len(c) == 11 else c

    def __str__(self):
        return self.nome


class MoradorTelefone(models.Model):
    morador = models.ForeignKey(Morador, models.DO_NOTHING, related_name="telefones")
    numero = models.CharField(max_length=13)
    tipo = models.CharField(max_length=10)
    whatsapp = models.BooleanField()
    principal = models.BooleanField()

    class Meta:
        managed = False
        db_table = "morador_telefones"
        ordering = ["-principal", "id"]

    @property
    def formatado(self):
        n = self.numero
        if len(n) == 13:
            return f"+55 ({n[2:4]}) {n[4:9]}-{n[9:]}"
        if len(n) == 12:
            return f"+55 ({n[2:4]}) {n[4:8]}-{n[8:]}"
        return n


class Vinculo(models.Model):
    morador = models.ForeignKey(Morador, models.DO_NOTHING, related_name="vinculos")
    unidade = models.ForeignKey(Unidade, models.DO_NOTHING, related_name="vinculos")
    tipo = models.CharField(max_length=12)
    responsavel_financeiro = models.BooleanField()
    inicio = models.DateField()
    fim = models.DateField(null=True)

    class Meta:
        managed = False
        db_table = "vinculos"


class Prestador(models.Model):
    razao_social = models.CharField(max_length=150)
    nome_fantasia = models.CharField(max_length=100, null=True)
    cnpj = models.CharField(max_length=14)
    telefone = models.CharField(max_length=13)
    email = models.CharField(max_length=254, null=True)
    ativo = models.BooleanField()

    class Meta:
        managed = False
        db_table = "prestadores"
        ordering = ["razao_social"]

    def __str__(self):
        return self.nome_fantasia or self.razao_social
