from django.http import Http404
from django.shortcuts import get_object_or_404, render

from cadastro.busca import buscar_moradores, morador_visivel
from cadastro.forms import BuscaMoradorForm
from cadastro.models import Morador, Unidade, Vinculo
from chamados.models import Chamado
from condoadmin.forms import MENSAGEM_GENERICA
from condoadmin.logs import log_acao
from condoadmin.paginacao import paginar
from contas.auditoria import auditar
from contas.permissoes import exigir_condominio, perfil_requerido
from reservas.models import Reserva

import logging

logger = logging.getLogger("condoadmin.cadastro")


@perfil_requerido("atendente", "gestor")
def buscar(request):
    form = BuscaMoradorForm(request.GET or None, usuario=request.usuario)
    pagina = None
    erro = None
    if form.is_bound:
        if form.is_valid():
            qs = buscar_moradores(request.usuario, form.cleaned_data).prefetch_related(
                "telefones", "vinculos__unidade__condominio", "vinculos__unidade__bloco")
            pagina = paginar(request, qs)
            log_acao(logger, "buscar_morador", "busca de morador", tipo=form.cleaned_data["tipo"],
                     resultados=pagina.paginator.count)
        else:
            erro = MENSAGEM_GENERICA
    return render(request, "cadastro/buscar.html", {"form": form, "pagina": pagina, "erro": erro},
                  status=400 if erro else 200)


@perfil_requerido("atendente", "gestor")
def ficha(request, morador_id):
    morador = get_object_or_404(Morador, id=morador_id)
    if not morador_visivel(request.usuario, morador.id):
        raise Http404
    vinculos = (Vinculo.objects.filter(morador=morador).select_related("unidade__condominio", "unidade__bloco")
                .order_by("fim", "-inicio"))
    unidades_ids = [v.unidade_id for v in vinculos if v.fim is None]
    chamados = (Chamado.objects.filter(morador=morador) | Chamado.objects.filter(unidade_id__in=unidades_ids))
    chamados = chamados.select_related("subcategoria", "condominio").order_by("-criado_em")[:10]
    reservas = (Reserva.objects.filter(morador=morador).select_related("espaco")
                .order_by("-data", "-inicio")[:10])
    auditar(request, "ver_morador", "morador", morador.id)
    return render(request, "cadastro/ficha.html", {
        "m": morador, "telefones": morador.telefones.all(), "vinculos": vinculos,
        "chamados": chamados, "reservas": reservas})


@perfil_requerido("atendente", "gestor")
def unidade(request, unidade_id):
    u = get_object_or_404(Unidade.objects.select_related("condominio", "bloco"), id=unidade_id)
    exigir_condominio(request.usuario, u.condominio_id)
    vinculos = Vinculo.objects.filter(unidade=u, fim__isnull=True).select_related("morador")
    return render(request, "cadastro/unidade.html", {"u": u, "vinculos": vinculos})
