from django import forms

from cadastro.models import Condominio, Morador, Unidade
from chamados.models import CANAIS, PRIORIDADES, STATUS, Categoria, Subcategoria
from condoadmin.forms import FormLegado
from contas.permissoes import filtrar_condominios

AUTO = {"data-autosubmit": "1"}


def _id(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


class AberturaForm(FormLegado):
    condominio = forms.ModelChoiceField(label="Condomínio", queryset=Condominio.objects.none(),
                                        empty_label="— selecione —", widget=forms.Select(attrs=AUTO))
    unidade = forms.ModelChoiceField(label="Unidade", queryset=Unidade.objects.none(), required=False,
                                     empty_label="— área comum / não se aplica —",
                                     widget=forms.Select(attrs=AUTO))
    morador = forms.ModelChoiceField(label="Solicitante (morador)", queryset=Morador.objects.none(),
                                     required=False, empty_label="— não informado —")
    categoria = forms.ModelChoiceField(label="Categoria", queryset=Categoria.objects.filter(ativo=True),
                                       empty_label="— selecione —", widget=forms.Select(attrs=AUTO))
    subcategoria = forms.ModelChoiceField(label="Subcategoria", queryset=Subcategoria.objects.none(),
                                          empty_label="— selecione a categoria primeiro —",
                                          widget=forms.Select(attrs=AUTO))
    local_descricao = forms.CharField(label="Local", max_length=120, required=False,
                                      widget=forms.TextInput(attrs={"placeholder": "Hall do bloco B, garagem G2..."}))
    descricao = forms.CharField(label="Descrição (mínimo 20 caracteres)", min_length=20, max_length=4000,
                                widget=forms.Textarea(attrs={"rows": 5, "minlength": 20}))
    prioridade = forms.ChoiceField(label="Prioridade", choices=PRIORIDADES)
    canal_origem = forms.ChoiceField(label="Canal de origem", choices=CANAIS, initial="telefone")
    sub_anterior = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        fonte = self.data if self.is_bound else self.initial
        self.fields["condominio"].queryset = filtrar_condominios(
            Condominio.objects.filter(ativo=True), usuario, "id")
        condo_id = _id(fonte.get("condominio"))
        if condo_id and self.fields["condominio"].queryset.filter(id=condo_id).exists():
            self.fields["unidade"].queryset = (Unidade.objects.filter(condominio_id=condo_id, ativo=True)
                                               .select_related("bloco").order_by("bloco__nome", "numero"))
            self.fields["unidade"].label_from_instance = lambda u: u.descricao
        unidade_id = _id(fonte.get("unidade"))
        if unidade_id:
            self.fields["morador"].queryset = Morador.objects.filter(
                vinculos__unidade_id=unidade_id, vinculos__fim__isnull=True).distinct()
        cat_id = _id(fonte.get("categoria"))
        if cat_id:
            self.fields["subcategoria"].queryset = Subcategoria.objects.filter(categoria_id=cat_id, ativo=True)
            self.fields["subcategoria"].empty_label = "— selecione —"
        self.subcategoria_escolhida = None
        sub_id = _id(fonte.get("subcategoria"))
        if sub_id:
            self.subcategoria_escolhida = self.fields["subcategoria"].queryset.filter(id=sub_id).first()
        if self.subcategoria_escolhida and self.subcategoria_escolhida.exige_unidade:
            self.fields["unidade"].required = True
            self.fields["unidade"].empty_label = "— selecione —"

    def clean(self):
        d = super().clean()
        unidade, condo, sub = d.get("unidade"), d.get("condominio"), d.get("subcategoria")
        if sub and sub.exige_unidade and not unidade:
            self.add_error("unidade", "Esta subcategoria exige a unidade.")
        if unidade and condo and unidade.condominio_id != condo.id:
            self.add_error("unidade", "Unidade de outro condomínio.")
        if d.get("descricao") is not None and len(d["descricao"].strip()) < 20:
            self.add_error("descricao", "Descreva com pelo menos 20 caracteres.")
        if d.get("morador") and not unidade:
            self.add_error("morador", "Informe a unidade do solicitante.")
        return d


class FiltroChamadosForm(forms.Form):
    protocolo = forms.CharField(label="Protocolo", required=False, max_length=20)
    condominio = forms.ModelChoiceField(label="Condomínio", queryset=Condominio.objects.none(),
                                        required=False, empty_label="Todos")
    status = forms.ChoiceField(label="Status", required=False,
                               choices=[("", "Todos"), ("ativos", "Em andamento")] + STATUS)
    categoria = forms.ModelChoiceField(label="Categoria", queryset=Categoria.objects.all(),
                                       required=False, empty_label="Todas")
    prioridade = forms.ChoiceField(label="Prioridade", required=False, choices=[("", "Todas")] + PRIORIDADES)
    sla = forms.BooleanField(label="Só SLA estourado", required=False)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["condominio"].queryset = filtrar_condominios(Condominio.objects.all(), usuario, "id")
