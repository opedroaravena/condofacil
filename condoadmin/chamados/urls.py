from django.urls import path

from chamados import views

app_name = "chamados"
urlpatterns = [
    path("", views.lista, name="lista"),
    path("novo", views.novo, name="novo"),
    path("<int:chamado_id>", views.detalhe, name="detalhe"),
    path("<int:chamado_id>/criado", views.criado, name="criado"),
    path("<int:chamado_id>/transicao", views.transicionar, name="transicao"),
    path("<int:chamado_id>/comentario", views.comentar, name="comentar"),
]
