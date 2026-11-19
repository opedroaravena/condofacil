import secrets

from django.contrib import messages
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cadastro.models import Condominio, Prestador
from chamados import servicos
from chamados.forms import AberturaForm, FiltroChamadosForm
from chamados.models import STATUS_FINAIS, STATUS_NOMES, Chamado
from condoadmin.forms import MENSAGEM_GENERICA
from condoadmin.paginacao import paginar
from contas.permissoes import condominios_permitidos, pode_condominio, perfil_requerido

CAMPOS = ["condominio", "unidade", "morador", "categoria", "subcategoria", "local_descricao",
          "descricao", "prioridade", "canal_origem"]


def _valores(querydict):
    return {k: querydict.get(k, "") for k in CAMPOS + ["sub_anterior"]}


@perfil_requerido("atendente", "gestor")
def novo(request):
    """Abertura em etapas, estilo legado: selects que recarregam a página (acao=recarregar),
    tela de revisão (acao=revisar) e confirmação (acao=confirmar)."""
    acao = request.POST.get("acao", "") if request.method == "POST" else "inicio"
    usuario = request.usuario
    erro = None

    if acao in ("inicio", "recarregar", "editar"):
        fonte = request.GET if acao == "inicio" else request.POST
        valores = _valores(fonte)
        if acao == "inicio" and not valores["canal_origem"]:
            valores["canal_origem"] = "telefone"
        form = AberturaForm(initial=valores, usuario=usuario)
        sub = form.subcategoria_escolhida
        # Prioridade sugerida pela subcategoria quando ela muda
        if sub and (valores.get("sub_anterior") != str(sub.id) or not valores.get("prioridade")):
            form.initial["prioridade"] = sub.prioridade_padrao
        form.initial["sub_anterior"] = str(sub.id) if sub else ""
        return render(request, "chamados/novo.html", {"form": form, "sub": sub})

    form = AberturaForm(request.POST, usuario=usuario)
    if not form.is_valid():
        erro = MENSAGEM_GENERICA
        return render(request, "chamados/novo.html", {"form": form, "sub": form.subcategoria_escolhida,
                                                      "erro": erro}, status=400)
    if acao == "revisar":
        nonce = secrets.token_urlsafe(16)
        request.session.setdefault("chamado_nonces", [])
        request.session["chamado_nonces"] = (request.session["chamado_nonces"] + [nonce])[-5:]
        return render(request, "chamados/revisao.html", {
            "form": form, "d": form.cleaned_data, "nonce": nonce})
    if acao == "confirmar":
        nonce = request.POST.get("nonce", "")
        criados = request.session.get("chamados_criados", {})
        if nonce in criados:  # duplo clique / reenvio: não abre duas vezes
            return redirect("chamados:criado", chamado_id=criados[nonce])
        if nonce not in request.session.get("chamado_nonces", []):
            messages.error(request, "A revisão expirou. Revise os dados e confirme de novo.")
            return render(request, "chamados/revisao.html", {
                "form": form, "d": form.cleaned_data,
                "nonce": _novo_nonce(request)}, status=400)
        chamado_id, _protocolo = servicos.criar_chamado(request, form.cleaned_data)
        request.session["chamado_nonces"] = [n for n in request.session["chamado_nonces"] if n != nonce]
        criados[nonce] = chamado_id
        request.session["chamados_criados"] = dict(list(criados.items())[-5:])
        return redirect("chamados:criado", chamado_id=chamado_id)
    return redirect("chamados:novo")


def _novo_nonce(request):
    nonce = secrets.token_urlsafe(16)
    request.session["chamado_nonces"] = (request.session.get("chamado_nonces", []) + [nonce])[-5:]
    return nonce


def _chamado_visivel(request, chamado_id):
    ch = get_object_or_404(Chamado.objects.select_related(
        "condominio", "unidade__bloco", "morador", "subcategoria__categoria", "prestador", "aberto_por"),
        id=chamado_id)
    u = request.usuario
    if u.perfil == "prestador":
        if ch.prestador_id != u.prestador_id:
            raise Http404
    elif not pode_condominio(u, ch.condominio_id):
        raise Http404
    return ch


@perfil_requerido("atendente", "gestor")
def criado(request, chamado_id):
    ch = _chamado_visivel(request, chamado_id)
    return render(request, "chamados/criado.html", {"ch": ch})


def lista(request):
    u = request.usuario
    qs = Chamado.objects.select_related("condominio", "unidade__bloco", "subcategoria__categoria",
                                        "prestador")
    form = FiltroChamadosForm(request.GET or None, usuario=u)
    if u.perfil == "prestador":
        qs = qs.filter(prestador_id=u.prestador_id)
        form.fields["condominio"].queryset = Condominio.objects.filter(
            id__in=Chamado.objects.filter(prestador_id=u.prestador_id).values("condominio_id"))
    else:
        permitidos = condominios_permitidos(u)
        if permitidos is not None:
            qs = qs.filter(condominio_id__in=permitidos)
    if form.is_valid():
        f = form.cleaned_data
        if f["protocolo"]:
            qs = qs.filter(protocolo__iexact=f["protocolo"].strip())
        if f["condominio"]:
            qs = qs.filter(condominio=f["condominio"])
        if f["status"] == "ativos":
            qs = qs.exclude(status__in=STATUS_FINAIS | {"resolvido"})
        elif f["status"]:
            qs = qs.filter(status=f["status"])
        if f["categoria"]:
            qs = qs.filter(subcategoria__categoria=f["categoria"])
        if f["prioridade"]:
            qs = qs.filter(prioridade=f["prioridade"])
        if f["sla"]:
            agora = timezone.now()
            qs = qs.exclude(status="cancelado").filter(
                Q(resolvido_em__isnull=True, prazo_sla__lt=agora) | Q(resolvido_em__gt=F("prazo_sla")))
    pagina = paginar(request, qs.order_by("-criado_em", "-id"))
    return render(request, "chamados/lista.html", {"form": form, "pagina": pagina,
                                                   "status_nomes": STATUS_NOMES})


def detalhe(request, chamado_id):
    ch = _chamado_visivel(request, chamado_id)
    u = request.usuario
    botoes = servicos.transicoes_disponiveis(ch.status, u.perfil)
    for b in botoes:
        b["nome"] = STATUS_NOMES.get(b["para"], b["para"])
    return render(request, "chamados/detalhe.html", {
        "ch": ch, "botoes": botoes, "status_nomes": STATUS_NOMES,
        "historico": ch.historico.select_related("usuario"),
        "prestadores": Prestador.objects.filter(ativo=True) if any(b["para"] == "atribuido" for b in botoes) else [],
    })


@require_POST
def transicionar(request, chamado_id):
    ch = _chamado_visivel(request, chamado_id)
    para = request.POST.get("para", "")
    try:
        servicos.mudar_status(request, ch.id, request.POST.get("de", ch.status), para,
                              request.POST.get("comentario", ""), request.POST.get("prestador_id") or None)
    except servicos.TransicaoRecusada as e:
        messages.error(request, str(e))
        return redirect("chamados:detalhe", chamado_id=ch.id)
    messages.success(request, f"Status alterado para “{STATUS_NOMES.get(para, para)}”.")
    return redirect("chamados:detalhe", chamado_id=ch.id)


@require_POST
def comentar(request, chamado_id):
    ch = _chamado_visivel(request, chamado_id)
    texto = request.POST.get("comentario", "").strip()
    if len(texto) < 3:
        messages.error(request, "Escreva o comentário.")
    else:
        servicos.comentar(request, ch.id, texto)
        messages.success(request, "Comentário registrado.")
    return redirect("chamados:detalhe", chamado_id=ch.id)
