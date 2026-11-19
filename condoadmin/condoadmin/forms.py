"""Base dos formulários "legado": mensagem genérica e campos destacados."""

from django import forms

MENSAGEM_GENERICA = "Verifique os campos destacados"


class FormLegado(forms.Form):
    template_name_div = "forms/legado.html"
    error_css_class = "campo-erro"
    required_css_class = "obrigatorio"

    def is_valid(self):
        valido = super().is_valid()
        for nome in self.errors:
            if nome in self.fields:
                w = self.fields[nome].widget
                w.attrs["aria-invalid"] = "true"
                w.attrs["class"] = (w.attrs.get("class", "") + " erro").strip()
                w.attrs["aria-describedby"] = f"erro_{nome}"
        return valido
