from django.urls import path

from financeiro import views

app_name = "financeiro"
urlpatterns = [
    path("unidades/<int:unidade_id>/boletos", views.boletos_unidade, name="boletos_unidade"),
    path("boletos/<int:boleto_id>", views.boleto_detalhe, name="boleto"),
    path("boletos/<int:boleto_id>/segunda-via", views.segunda_via, name="segunda_via"),
    path("emissoes/<int:emissao_id>", views.emissao, name="emissao"),
    path("emissoes/<int:emissao_id>/pdf", views.emissao_pdf, name="emissao_pdf"),
]
