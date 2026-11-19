from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from contas import servicos, totp
from contas.forms import LoginForm, TotpForm

MSG_LOGIN = "Usuário ou senha inválidos"


def _destino(request):
    nxt = request.POST.get("next") or request.GET.get("next") or request.session.get("pre_next")
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return nxt
    return "/"


def login(request):
    if request.usuario:
        return redirect("/")
    form = LoginForm(request.POST or None)
    erro = None
    if request.method == "POST":
        if form.is_valid():
            usuario = servicos.autenticar_senha(request, form.cleaned_data["login"],
                                                form.cleaned_data["senha"])
            if usuario is None:
                erro = MSG_LOGIN
            elif usuario.perfil == "gestor":
                request.session.cycle_key()
                request.session["pre_uid"] = usuario.id
                request.session["pre_em"] = timezone.now().timestamp()
                request.session["pre_next"] = _destino(request)
                return redirect("contas:totp" if usuario.totp_ativo else "contas:totp_cadastro")
            else:
                servicos.concluir_login(request, usuario)
                return redirect(_destino(request))
        else:
            erro = MSG_LOGIN
    return render(request, "contas/login.html", {
        "form": form, "erro": erro, "next": request.GET.get("next", "")}, status=200 if not erro else 401)


def _falha_totp(request, usuario):
    bloqueou = servicos.registrar_falha(request, usuario, usuario.login, "totp")
    if bloqueou:
        request.session.flush()
        messages.error(request, MSG_LOGIN)
        return True
    return False


def totp_verificar(request):
    usuario = servicos.usuario_pre_autenticado(request)
    if usuario is None or not usuario.totp_ativo:
        return redirect("contas:login")
    form = TotpForm(request.POST or None)
    erro = None
    if request.method == "POST":
        segredo = totp.decifrar(usuario.totp_secret or "")
        if form.is_valid() and segredo and totp.verificar_codigo(segredo, form.cleaned_data["codigo"]):
            destino = request.session.get("pre_next", "/")
            servicos.concluir_login(request, usuario, metodo="senha+totp")
            return redirect(destino)
        if _falha_totp(request, usuario):
            return redirect("contas:login")
        erro = "Código inválido. Verifique o horário do celular e tente de novo."
    return render(request, "contas/totp.html", {"form": form, "erro": erro}, status=401 if erro else 200)


def totp_cadastro(request):
    usuario = servicos.usuario_pre_autenticado(request)
    if usuario is None:
        return redirect("contas:login")
    if usuario.totp_ativo:
        return redirect("contas:totp")
    cifrado = request.session.get("totp_pendente")
    segredo = totp.decifrar(cifrado) if cifrado else None
    if segredo is None:
        segredo = totp.novo_segredo()
        request.session["totp_pendente"] = totp.cifrar(segredo)
    form = TotpForm(request.POST or None)
    erro = None
    if request.method == "POST":
        if form.is_valid() and totp.verificar_codigo(segredo, form.cleaned_data["codigo"]):
            if servicos.ativar_totp(request, usuario, request.session["totp_pendente"]):
                destino = request.session.get("pre_next", "/")
                servicos.concluir_login(request, usuario, metodo="senha+totp_cadastro")
                messages.success(request, "Autenticação em dois fatores ativada.")
                return redirect(destino)
            return redirect("contas:login")
        if _falha_totp(request, usuario):
            return redirect("contas:login")
        erro = "Código inválido. Confira se o aplicativo leu o QR code e tente de novo."
    uri = totp.uri_provisionamento(segredo, usuario.login)
    grupos = " ".join(segredo[i:i + 4] for i in range(0, len(segredo), 4))
    return render(request, "contas/totp_cadastro.html", {
        "form": form, "erro": erro, "qrcode": totp.qrcode_svg(uri), "segredo": grupos,
    }, status=401 if erro else 200)


@require_POST
def logout(request):
    servicos.logout(request)
    messages.info(request, "Sessão encerrada.")
    return redirect("contas:login")
