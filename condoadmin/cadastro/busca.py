"""Busca de moradores (por telefone, CPF, unidade ou início do nome)."""

from django.db.models import Exists, OuterRef, Q
from django.db.models.functions import Lower

from cadastro.models import Morador, Vinculo
from contas.permissoes import condominios_permitidos


def buscar_moradores(usuario, dados):
    qs = Morador.objects.all()
    tipo = dados["tipo"]
    if tipo == "telefone":
        qs = qs.filter(telefones__numero=dados["telefone_norm"])
    elif tipo == "cpf":
        qs = qs.filter(cpf=dados["cpf_norm"])
    elif tipo == "unidade":
        filtro = Q(unidade__condominio_id=dados["condominio"].id,
                   unidade__numero__iexact=dados["numero"].strip(), fim__isnull=True)
        bloco = (dados.get("bloco") or "").strip()
        if bloco:
            filtro &= Q(unidade__bloco__nome__iexact=bloco)
        qs = qs.filter(Exists(Vinculo.objects.filter(filtro, morador_id=OuterRef("pk"))))
    elif tipo == "nome":
        # lower(nome) LIKE 'x%' usa o índice ix_moradores_nome (text_pattern_ops)
        qs = qs.annotate(nome_l=Lower("nome")).filter(nome_l__startswith=dados["nome"].strip().lower())

    permitidos = condominios_permitidos(usuario)
    if permitidos is not None:
        qs = qs.filter(Exists(Vinculo.objects.filter(
            morador_id=OuterRef("pk"), fim__isnull=True, unidade__condominio_id__in=permitidos)))
    return qs.distinct().order_by("nome", "id")


def morador_visivel(usuario, morador_id) -> bool:
    permitidos = condominios_permitidos(usuario)
    if permitidos is None:
        return True
    return Vinculo.objects.filter(morador_id=morador_id, fim__isnull=True,
                                  unidade__condominio_id__in=permitidos).exists()
