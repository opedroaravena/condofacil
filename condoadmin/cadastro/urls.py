from django.urls import path

from cadastro import views

app_name = "cadastro"
urlpatterns = [
    path("moradores/buscar", views.buscar, name="buscar"),
    path("moradores/<int:morador_id>", views.ficha, name="ficha"),
    path("unidades/<int:unidade_id>", views.unidade, name="unidade"),
]
