from django import forms

from cadastro.models import Condominio
from cadastro.normalizacao import normalizar_cpf, normalizar_telefone
from condoadmin.forms import FormLegado
from contas.permissoes import filtrar_condominios

TIPOS = [("telefone", "Telefone"), ("cpf", "CPF"), ("unidade", "Unidade"), ("nome", "Nome")]


class BuscaMoradorForm(FormLegado):
    tipo = forms.ChoiceField(label="Buscar por", choices=TIPOS, initial="telefone",
                             widget=forms.RadioSelect)
    telefone = forms.CharField(label="Telefone", required=False, max_length=30,
                               widget=forms.TextInput(attrs={"inputmode": "tel",
                                                             "placeholder": "(11) 98765-4321"}))
    cpf = forms.CharField(label="CPF", required=False, max_length=20,
                          widget=forms.TextInput(attrs={"inputmode": "numeric",
                                                        "placeholder": "000.000.000-00"}))
    condominio = forms.ModelChoiceField(label="Condomínio", required=False,
                                        queryset=Condominio.objects.none(),
                                        empty_label="— selecione —")
    bloco = forms.CharField(label="Bloco", required=False, max_length=30)
    numero = forms.CharField(label="Número", required=False, max_length=10)
    nome = forms.CharField(label="Nome (início)", required=False, max_length=120)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["condominio"].queryset = filtrar_condominios(
            Condominio.objects.filter(ativo=True), usuario, "id")

    def clean(self):
        dados = super().clean()
        tipo = dados.get("tipo")
        if tipo == "telefone":
            tel = normalizar_telefone(dados.get("telefone"))
            if not tel:
                self.add_error("telefone", "Telefone inválido.")
            dados["telefone_norm"] = tel
        elif tipo == "cpf":
            cpf = normalizar_cpf(dados.get("cpf"))
            if not cpf:
                self.add_error("cpf", "CPF inválido.")
            dados["cpf_norm"] = cpf
        elif tipo == "unidade":
            if not dados.get("condominio"):
                self.add_error("condominio", "Informe o condomínio.")
            if not (dados.get("numero") or "").strip():
                self.add_error("numero", "Informe o número da unidade.")
        elif tipo == "nome":
            if len((dados.get("nome") or "").strip()) < 3:
                self.add_error("nome", "Informe ao menos 3 letras.")
        return dados
