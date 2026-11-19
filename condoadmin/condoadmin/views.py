from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET


@require_GET
def healthz(request):
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception:  # noqa: BLE001 - qualquer falha de banco = não saudável
        return JsonResponse({"status": "erro", "banco": "indisponivel"}, status=503)
    return JsonResponse({"status": "ok"})


def inicio(request):
    if request.usuario.perfil == "prestador":
        return redirect("chamados:lista")
    return render(request, "inicio.html")


def csrf_falhou(request, reason=""):
    return render(request, "erro.html", {
        "titulo": "Formulário expirado",
        "mensagem": "A página ficou aberta por muito tempo ou a sessão expirou. Volte, recarregue e tente de novo.",
    }, status=403)


def nao_encontrado(request, exception=None):
    return render(request, "erro.html", {"titulo": "Não encontrado",
                                         "mensagem": "Registro não encontrado ou sem acesso."}, status=404)


def erro_servidor(request):
    return render(request, "erro.html", {"titulo": "Erro interno",
                                         "mensagem": "Ocorreu um erro. Tente novamente; se persistir, avise o suporte."},
                  status=500)
