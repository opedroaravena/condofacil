import calendar
from datetime import date, datetime, timedelta

from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cadastro.models import Condominio, Vinculo
from condoadmin.forms import MENSAGEM_GENERICA, FormLegado
from contas.permissoes import exigir_condominio, filtrar_condominios, perfil_requerido
from reservas import servicos
from reservas.models import Espaco, ListaEspera, Reserva

MESES = ["", "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]


class ReservaForm(FormLegado):
    vinculo = forms.ChoiceField(label="Unidade e morador")
    inicio = forms.TimeField(label="Início", widget=forms.TimeInput(attrs={"type": "time", "step": 1800},
                                                                    format="%H:%M"))
    fim = forms.TimeField(label="Fim", widget=forms.TimeInput(attrs={"type": "time", "step": 1800},
                                                              format="%H:%M"))
    convidados = forms.IntegerField(label="Convidados", min_value=0, max_value=999, initial=0)

    def __init__(self, *args, espaco=None, **kwargs):
        super().__init__(*args, **kwargs)
        vinculos = (Vinculo.objects.filter(unidade__condominio_id=espaco.condominio_id, fim__isnull=True)
                    .select_related("unidade__bloco", "morador")
                    .order_by("unidade__bloco__nome", "unidade__numero", "morador__nome"))
        self.fields["vinculo"].choices = [("", "— selecione —")] + [
            (f"{v.unidade_id}:{v.morador_id}", f"{v.unidade.descricao} · {v.morador.nome} ({v.tipo})")
            for v in vinculos]

    def clean_vinculo(self):
        try:
            u, m = self.cleaned_data["vinculo"].split(":")
            return int(u), int(m)
        except (ValueError, AttributeError):
            raise forms.ValidationError("Selecione a unidade e o morador.")


def _espaco_permitido(request, espaco_id):
    espaco = get_object_or_404(Espaco.objects.select_related("condominio"), id=espaco_id)
    exigir_condominio(request.usuario, espaco.condominio_id)
    return espaco


@perfil_requerido("atendente", "gestor")
def inicio(request):
    condominios = filtrar_condominios(Condominio.objects.filter(ativo=True), request.usuario, "id")
    condo = None
    espacos = []
    proximas = []
    cid = request.GET.get("condominio")
    if cid and cid.isdigit():
        condo = condominios.filter(id=int(cid)).first()
    if condo:
        espacos = Espaco.objects.filter(condominio=condo, ativo=True)
        proximas = (Reserva.objects.filter(espaco__condominio=condo, data__gte=timezone.localdate(),
                                           status__in=servicos.STATUS_ATIVOS)
                    .select_related("espaco", "unidade__bloco", "morador").order_by("data", "inicio")[:50])
    return render(request, "reservas/inicio.html", {
        "condominios": condominios, "condo": condo, "espacos": espacos, "proximas": proximas})


@perfil_requerido("atendente", "gestor")
def calendario(request, espaco_id):
    espaco = _espaco_permitido(request, espaco_id)
    hoje = timezone.localdate()
    try:
        ano, mes = (int(x) for x in request.GET.get("mes", f"{hoje:%Y-%m}").split("-"))
        date(ano, mes, 1)
    except ValueError:
        ano, mes = hoje.year, hoje.month
    ocupacao = servicos.ocupacao_do_mes(espaco, ano, mes)
    semanas = []
    for semana in calendar.Calendar(firstweekday=6).monthdatescalendar(ano, mes):
        semanas.append([{"data": d, **ocupacao[d]} if d.month == mes else None for d in semana])
    anterior = date(ano - 1, 12, 1) if mes == 1 else date(ano, mes - 1, 1)
    proximo = date(ano + 1, 1, 1) if mes == 12 else date(ano, mes + 1, 1)
    return render(request, "reservas/calendario.html", {
        "espaco": espaco, "semanas": semanas, "titulo_mes": f"{MESES[mes]} de {ano}",
        "anterior": anterior, "proximo": proximo, "hoje": hoje})


def _contexto_dia(espaco, dia):
    return {
        "espaco": espaco, "dia": dia,
        "reservas": Reserva.objects.filter(espaco=espaco, data=dia).select_related(
            "unidade__bloco", "morador").order_by("inicio"),
        "fila": ListaEspera.objects.filter(espaco=espaco, data=dia, status="aguardando").select_related(
            "unidade__bloco", "morador"),
    }


@perfil_requerido("atendente", "gestor")
def dia(request, espaco_id, data):
    espaco = _espaco_permitido(request, espaco_id)
    try:
        d = date.fromisoformat(data)
    except ValueError:
        return redirect("reservas:calendario", espaco_id=espaco.id)
    ctx = _contexto_dia(espaco, d)
    status = 200
    if request.method == "POST":
        form = ReservaForm(request.POST, espaco=espaco)
        acao = request.POST.get("acao", "reservar")
        if form.is_valid():
            f = form.cleaned_data
            unidade_id, morador_id = f["vinculo"]
            try:
                if acao == "lista_espera":
                    _, posicao = servicos.entrar_lista_espera(request, espaco.id, unidade_id, morador_id, d,
                                                              f["inicio"], f["fim"])
                    messages.success(request, f"Unidade incluída na lista de espera (posição {posicao}).")
                    return redirect("reservas:dia", espaco_id=espaco.id, data=d.isoformat())
                reserva_id, protocolo = servicos.criar_reserva(request, espaco.id, unidade_id, morador_id, d,
                                                               f["inicio"], f["fim"], f["convidados"])
                messages.success(request, f"Reserva confirmada. Protocolo {protocolo}.")
                return redirect("reservas:detalhe", reserva_id=reserva_id)
            except servicos.HorarioOcupado:
                ctx["ocupado"] = True
                status = 409
            except servicos.ReservaRecusada as e:
                ctx["erros_regra"] = e.erros
                status = 422
        else:
            ctx["erro"] = MENSAGEM_GENERICA
            status = 400
    else:
        abre = datetime.combine(d, espaco.horario_abertura)
        fim = min(abre + timedelta(hours=min(4, espaco.duracao_max_horas)),
                  datetime.combine(d, espaco.horario_fechamento))
        form = ReservaForm(espaco=espaco, initial={"inicio": abre.time(), "fim": fim.time()})
    ctx["form"] = form
    return render(request, "reservas/dia.html", ctx, status=status)


@perfil_requerido("atendente", "gestor")
def detalhe(request, reserva_id):
    r = get_object_or_404(Reserva.objects.select_related("espaco__condominio", "unidade__bloco", "morador",
                                                         "criado_por"), id=reserva_id)
    exigir_condominio(request.usuario, r.espaco.condominio_id)
    return render(request, "reservas/detalhe.html", {"r": r})


@require_POST
@perfil_requerido("atendente", "gestor")
def cancelar(request, reserva_id):
    r = get_object_or_404(Reserva.objects.select_related("espaco"), id=reserva_id)
    exigir_condominio(request.usuario, r.espaco.condominio_id)
    try:
        promovida = servicos.cancelar_reserva(request, r.id, request.POST.get("motivo", ""))
    except servicos.ReservaRecusada as e:
        for erro in e.erros:
            messages.error(request, erro)
        return redirect("reservas:detalhe", reserva_id=r.id)
    if promovida:
        nova = Reserva.objects.get(id=promovida[1])
        messages.success(request, f"Reserva cancelada. O primeiro da lista de espera foi promovido "
                                  f"(protocolo {nova.protocolo}).")
    else:
        messages.success(request, "Reserva cancelada.")
    return redirect("reservas:detalhe", reserva_id=r.id)


@require_POST
@perfil_requerido("atendente", "gestor")
def cancelar_espera(request, le_id):
    le = get_object_or_404(ListaEspera.objects.select_related("espaco"), id=le_id)
    exigir_condominio(request.usuario, le.espaco.condominio_id)
    try:
        servicos.cancelar_lista_espera(request, le.id)
        messages.success(request, "Entrada da lista de espera cancelada.")
    except servicos.ReservaRecusada as e:
        messages.error(request, e.erros[0])
    return redirect("reservas:dia", espaco_id=le.espaco_id, data=le.data.isoformat())
