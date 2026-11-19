from django import forms

from condoadmin.forms import FormLegado


class LoginForm(FormLegado):
    login = forms.CharField(label="Usuário", max_length=30,
                            widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    senha = forms.CharField(label="Senha", max_length=200,
                            widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class TotpForm(FormLegado):
    codigo = forms.CharField(label="Código de 6 dígitos", max_length=8, widget=forms.TextInput(attrs={
        "autocomplete": "one-time-code", "inputmode": "numeric", "pattern": "[0-9 ]{6,8}", "autofocus": True}))
