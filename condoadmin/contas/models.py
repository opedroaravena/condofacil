from django.db import models

from cadastro.models import Condominio, Prestador


class Usuario(models.Model):
    login = models.CharField(max_length=30, unique=True)
    nome = models.CharField(max_length=120)
    email = models.CharField(max_length=254)
    senha_hash = models.TextField()
    perfil = models.CharField(max_length=10)
    prestador = models.ForeignKey(Prestador, models.DO_NOTHING, null=True)
    totp_secret = models.CharField(max_length=64, null=True)
    totp_ativo = models.BooleanField(default=False)
    tentativas_falhas = models.SmallIntegerField(default=0)
    bloqueado_ate = models.DateTimeField(null=True)
    senha_alterada_em = models.DateTimeField()
    ultimo_login = models.DateTimeField(null=True)
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "usuarios"

    def __str__(self):
        return self.login

    @property
    def is_gestor(self):
        return self.perfil == "gestor"

    @property
    def is_atendente(self):
        return self.perfil == "atendente"

    @property
    def is_prestador(self):
        return self.perfil == "prestador"


class UsuarioCondominio(models.Model):
    # PK composta (usuario_id, condominio_id), suportada pelo Django 5.2.
    pk = models.CompositePrimaryKey("usuario_id", "condominio_id")
    usuario = models.ForeignKey(Usuario, models.DO_NOTHING)
    condominio = models.ForeignKey(Condominio, models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = "usuario_condominios"


class Auditoria(models.Model):
    id = models.BigAutoField(primary_key=True)
    usuario = models.ForeignKey(Usuario, models.DO_NOTHING, null=True)
    acao = models.CharField(max_length=40)
    entidade = models.CharField(max_length=40, null=True)
    entidade_id = models.BigIntegerField(null=True)
    detalhes = models.JSONField(null=True)
    ip = models.GenericIPAddressField(null=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = False
        db_table = "auditoria"
