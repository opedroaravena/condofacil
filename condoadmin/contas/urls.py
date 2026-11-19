from django.urls import path

from contas import views

app_name = "contas"
urlpatterns = [
    path("login", views.login, name="login"),
    path("login/totp", views.totp_verificar, name="totp"),
    path("login/totp/cadastro", views.totp_cadastro, name="totp_cadastro"),
    path("logout", views.logout, name="logout"),
]
