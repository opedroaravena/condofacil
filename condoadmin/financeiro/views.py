import uuid

from django import forms

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET

from cadastro.models import Unidade
from condoadmin.forms import FormLegado
from condoadmin.paginacao import paginar
from condoadmin.pdf import ErroPDF, html_para_pdf, svg_data_uri
from contas.permissoes import exigir_condominio, perfil_requerido
from financeiro import servicos
from financeiro.codigo_barras_svg import svg as barras_svg
from financeiro.models import Boleto, BoletoEmissao


class SegundaViaForm(FormLegado):
    canal = forms.ChoiceField(label="Canal da solicitação", choices=[("", "— selecione —")] + servicos.CANAIS)
    vencimento_novo = forms.DateField(label="Novo vencimento",
                                      widget=forms.DateInput(attrs={"type": "date", "data-autosubmit": "1"},
                                                             format="%Y-%m-%d"))
    confirmado = forms.BooleanField(required=False, widget=forms.HiddenInput)

    def clean_vencimento_novo(self):
        d = self.cleaned_data["vencimento_novo"]
        hoje = timezone.localdate()
        if d < hoje or (d - hoje).days > 30:
            raise forms.ValidationError("O novo vencimento deve estar entre hoje e 30 dias.")
        return d


def _unidade_permitida(request, unidade_id):
    unidade = get_object_or_404(Unidade.objects.select_related("condominio", "bloco"), id=unidade_id)
    exigir_condominio(request.usuario, unidade.condominio_id)
    return unidade


@perfil_requerido("atendente", "gestor")
def boletos_unidade(request, unidade_id):
    unidade = _unidade_permitida(request, unidade_id)
    qs = Boleto.objects.filter(unidade=unidade).order_by("-competencia")
    filtro = request.GET.get("status", "")
    hoje = timezone.localdate()
    if filtro == "vencido":
        qs = qs.filter(status="aberto", vencimento__lt=hoje)
    elif filtro == "aberto":
        qs = qs.filter(status="aberto", vencimento__gte=hoje)
    elif filtro in {"pago", "cancelado", "acordo"}:
        qs = qs.filter(status=filtro)
    pagina = paginar(request, qs.prefetch_related("itens"))
    return render(request, "financeiro/boletos_unidade.html", {
        "unidade": unidade, "pagina": pagina, "filtro": filtro})


@perfil_requerido("atendente", "gestor")
def boleto_detalhe(request, boleto_id):
    boleto = get_object_or_404(Boleto.objects.select_related("unidade__condominio", "unidade__bloco"),
                               id=boleto_id)
    exigir_condominio(request.usuario, boleto.unidade.condominio_id)
    return render(request, "financeiro/boleto_detalhe.html", {
        "boleto": boleto, "itens": boleto.itens.all(),
        "emissoes": boleto.emissoes.select_related("usuario")[:20],
        "emitivel": servicos.boleto_emitivel(boleto)})


@perfil_requerido("atendente", "gestor")
def segunda_via(request, boleto_id):
    boleto = get_object_or_404(Boleto.objects.select_related("unidade__condominio", "unidade__bloco"),
                               id=boleto_id)
    exigir_condominio(request.usuario, boleto.unidade.condominio_id)
    if not servicos.boleto_emitivel(boleto):
        return render(request, "erro.html", {"titulo": "2ª via indisponível",
                                             "mensagem": "Só é possível emitir 2ª via de boleto em aberto."},
                      status=409)
    sugestao = servicos.simular(boleto)
    erro = None
    confirmar = False
    if request.method == "POST":
        form = SegundaViaForm(request.POST)
        if request.POST.get("acao") == "calcular":
            form.fields["canal"].required = False
        if form.is_valid():
            sv = servicos.simular(boleto, form.cleaned_data["vencimento_novo"])
            if request.POST.get("acao") == "calcular":
                pass  # só recalcula (mudou a data): volta ao formulário com os novos valores
            elif form.cleaned_data["confirmado"]:
                try:
                    emissao = servicos.emitir_segunda_via(request, boleto.id, form.cleaned_data["canal"],
                                                          form.cleaned_data["vencimento_novo"])
                except servicos.EmissaoRecusada as e:
                    erro = str(e)
                else:
                    return redirect("financeiro:emissao", emissao_id=emissao.id)
            else:
                # Sem JS (ou modal ignorado): a confirmação vira uma página.
                confirmar = True
            sugestao = sv
        else:
            erro = "Verifique os campos destacados"
    else:
        form = SegundaViaForm(initial={"vencimento_novo": sugestao.vencimento_novo})
    return render(request, "financeiro/segunda_via.html", {
        "boleto": boleto, "form": form, "sv": sugestao, "erro": erro, "confirmar": confirmar},
        status=400 if erro else 200)


@perfil_requerido("atendente", "gestor")
def emissao(request, emissao_id):
    em = get_object_or_404(BoletoEmissao.objects.select_related(
        "boleto__unidade__condominio", "boleto__unidade__bloco", "usuario"), id=emissao_id)
    exigir_condominio(request.usuario, em.boleto.unidade.condominio_id)
    codigos = servicos.codigos_da_emissao(em)
    link = request.build_absolute_uri(f"/boleto/{em.token_link}")
    return render(request, "financeiro/emissao.html", {"em": em, "codigos": codigos, "link": link})


def _pdf_emissao(request, em):
    codigos = servicos.codigos_da_emissao(em)
    html = render_to_string("financeiro/boleto_pdf.html", {
        "em": em, "b": em.boleto, "u": em.boleto.unidade, "c": em.boleto.unidade.condominio,
        "codigos": codigos, "itens": em.boleto.itens.all(),
        "pagador": _pagador(em.boleto.unidade_id),
        "barras": svg_data_uri(barras_svg(codigos.codigo_barras))})
    try:
        pdf = html_para_pdf(html)
    except ErroPDF:
        return render(request, "erro.html", {"titulo": "PDF indisponível",
                                             "mensagem": "Não foi possível gerar o PDF agora. Tente novamente em instantes."},
                      status=503)
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{em.protocolo}.pdf"'
    resp["Cache-Control"] = "no-store"
    return resp


def _pagador(unidade_id):
    from cadastro.models import Vinculo

    v = (Vinculo.objects.filter(unidade_id=unidade_id, fim__isnull=True)
         .select_related("morador").order_by("-responsavel_financeiro", "id").first())
    return v.morador if v else None


@perfil_requerido("atendente", "gestor")
def emissao_pdf(request, emissao_id):
    em = get_object_or_404(BoletoEmissao.objects.select_related(
        "boleto__unidade__condominio", "boleto__unidade__bloco"), id=emissao_id)
    exigir_condominio(request.usuario, em.boleto.unidade.condominio_id)
    return _pdf_emissao(request, em)


@require_GET
def link_publico(request, token):
    """/boleto/<token>: sem login; vale 72 h; cada acesso conta um download."""
    try:
        token = uuid.UUID(str(token))
    except ValueError:
        token = None
    em = servicos.registrar_download(token) if token else None
    if em is None:
        return render(request, "financeiro/link_invalido.html", status=404)
    return _pdf_emissao(request, em)


