from django.urls import path

from relatorios import views

app_name = "relatorios"
urlpatterns = [path("mensal", views.mensal, name="mensal")]
