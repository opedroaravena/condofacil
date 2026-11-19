from django.urls import include, path

from condoadmin import views
from financeiro import views as financeiro_views

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("healthz", views.healthz, name="healthz"),
    path("boleto/<str:token>", financeiro_views.link_publico, name="boleto_publico"),
    path("", include("contas.urls")),
    path("", include("cadastro.urls")),
    path("", include("financeiro.urls")),
    path("chamados/", include("chamados.urls")),
    path("reservas/", include("reservas.urls")),
    path("relatorios/", include("relatorios.urls")),
]

handler404 = "condoadmin.views.nao_encontrado"
handler500 = "condoadmin.views.erro_servidor"
