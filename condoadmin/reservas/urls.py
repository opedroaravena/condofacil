from django.urls import path

from reservas import views

app_name = "reservas"
urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("espacos/<int:espaco_id>", views.calendario, name="calendario"),
    path("espacos/<int:espaco_id>/dia/<str:data>", views.dia, name="dia"),
    path("<int:reserva_id>", views.detalhe, name="detalhe"),
    path("<int:reserva_id>/cancelar", views.cancelar, name="cancelar"),
    path("lista-espera/<int:le_id>/cancelar", views.cancelar_espera, name="cancelar_espera"),
]
