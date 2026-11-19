"""Relatório mensal por condomínio: financeiro, chamados (categoria e SLA) e reservas."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django import forms
from django.db import connection
from django.http import HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone

from cadastro.models import Condominio
from condoadmin.forms import MENSAGEM_GENERICA, FormLegado
from condoadmin.pdf import ErroPDF, html_para_pdf
from contas.auditoria import auditar
from contas.permissoes import filtrar_condominios, perfil_requerido


class RelatorioForm(FormLegado):
    condominio = forms.ModelChoiceField(label="Condomínio", queryset=Condominio.objects.none(),
                                        empty_label="— selecione —")
    mes = forms.CharField(label="Mês (AAAA-MM)", max_length=7,
                          widget=forms.TextInput(attrs={"type": "month"}))

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["condominio"].queryset = filtrar_condominios(Condominio.objects.all(), usuario, "id")

    def clean_mes(self):
        try:
            ano, mes = (int(x) for x in self.cleaned_data["mes"].split("-"))
            return date(ano, mes, 1)
        except ValueError:
            raise forms.ValidationError("Mês inválido.")


def _linhas(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _pct(parte, todo):
    return (Decimal(parte or 0) * 100 / Decimal(todo)).quantize(Decimal("0.1")) if todo else Decimal("0.0")


def montar_relatorio(condo, primeiro):
    ultimo = primeiro.replace(day=monthrange(primeiro.year, primeiro.month)[1])
    tz = timezone.get_current_timezone()
    ini_ts = datetime.combine(primeiro, time.min, tzinfo=tz)
    fim_ts = datetime.combine(ultimo + timedelta(days=1), time.min, tzinfo=tz)
    hoje = timezone.localdate()
    with connection.cursor() as cur:
        cur.execute("""
            SELECT count(*) AS emitidos,
                   coalesce(sum(b.valor_original), 0) AS valor_emitido,
                   count(*) FILTER (WHERE b.status = 'pago') AS pagos,
                   coalesce(sum(b.valor_pago) FILTER (WHERE b.status = 'pago'), 0) AS valor_recebido,
                   count(*) FILTER (WHERE b.status = 'pago' AND b.pago_em > b.vencimento) AS pagos_atraso,
                   count(*) FILTER (WHERE b.status = 'aberto' AND b.vencimento < %(hoje)s) AS vencidos,
                   coalesce(sum(b.valor_original) FILTER (WHERE b.status = 'aberto' AND b.vencimento < %(hoje)s), 0)
                       AS valor_vencido,
                   count(*) FILTER (WHERE b.status = 'aberto' AND b.vencimento >= %(hoje)s) AS a_vencer,
                   count(*) FILTER (WHERE b.status = 'acordo') AS acordos
            FROM boletos b JOIN unidades u ON u.id = b.unidade_id
            WHERE u.condominio_id = %(c)s AND b.competencia = %(comp)s""",
                    {"c": condo.id, "comp": primeiro, "hoje": hoje})
        fin = _linhas(cur)[0]
        fin["inadimplencia_pct"] = _pct(fin["valor_vencido"], fin["valor_emitido"])
        fin["recebido_pct"] = _pct(fin["valor_recebido"], fin["valor_emitido"])

        # Recebimentos no mês (caixa), de qualquer competência
        cur.execute("""SELECT count(*), coalesce(sum(b.valor_pago), 0) FROM boletos b
                       JOIN unidades u ON u.id = b.unidade_id
                       WHERE u.condominio_id = %s AND b.status = 'pago' AND b.pago_em BETWEEN %s AND %s""",
                    [condo.id, primeiro, ultimo])
        fin["caixa_qtd"], fin["caixa_valor"] = cur.fetchone()

        cur.execute("""
            SELECT ca.nome AS categoria, count(*) AS abertos,
                   count(*) FILTER (WHERE c.status IN ('resolvido','fechado')) AS resolvidos,
                   count(*) FILTER (WHERE c.status = 'cancelado') AS cancelados,
                   count(*) FILTER (WHERE c.resolvido_em IS NOT NULL AND c.resolvido_em <= c.prazo_sla) AS no_prazo,
                   count(*) FILTER (WHERE c.status <> 'cancelado' AND
                        coalesce(c.resolvido_em, now()) > c.prazo_sla) AS fora_prazo,
                   round(avg(extract(epoch FROM c.resolvido_em - c.criado_em) / 3600)
                         FILTER (WHERE c.resolvido_em IS NOT NULL)::numeric, 1) AS horas_media
            FROM chamados c JOIN subcategorias_chamado s ON s.id = c.subcategoria_id
            JOIN categorias_chamado ca ON ca.id = s.categoria_id
            WHERE c.condominio_id = %s AND c.criado_em >= %s AND c.criado_em < %s
            GROUP BY ca.nome ORDER BY count(*) DESC, ca.nome""", [condo.id, ini_ts, fim_ts])
        chamados = _linhas(cur)
        for linha in chamados:
            avaliados = linha["no_prazo"] + linha["fora_prazo"]
            linha["sla_pct"] = _pct(linha["no_prazo"], avaliados)
        tot = {k: sum(x[k] for x in chamados) for k in ("abertos", "resolvidos", "cancelados", "no_prazo",
                                                       "fora_prazo")}
        tot["sla_pct"] = _pct(tot["no_prazo"], tot["no_prazo"] + tot["fora_prazo"])

        cur.execute("""
            SELECT e.nome AS espaco,
                   count(r.id) FILTER (WHERE r.status IN ('confirmada','concluida','pendente')) AS reservas,
                   count(r.id) FILTER (WHERE r.status = 'cancelada') AS canceladas,
                   coalesce(round(sum(extract(epoch FROM r.fim - r.inicio) / 3600)
                       FILTER (WHERE r.status IN ('confirmada','concluida','pendente'))::numeric, 1), 0) AS horas,
                   (SELECT count(*) FROM lista_espera le WHERE le.espaco_id = e.id
                        AND le.data BETWEEN %(i)s AND %(f)s) AS lista_espera,
                   (SELECT count(*) FROM lista_espera le WHERE le.espaco_id = e.id
                        AND le.data BETWEEN %(i)s AND %(f)s AND le.status = 'promovida') AS promovidas
            FROM espacos_comuns e
            LEFT JOIN reservas r ON r.espaco_id = e.id AND r.data BETWEEN %(i)s AND %(f)s
            WHERE e.condominio_id = %(c)s
            GROUP BY e.id, e.nome ORDER BY e.nome""", {"c": condo.id, "i": primeiro, "f": ultimo})
        reservas = _linhas(cur)
    return {"condo": condo, "mes": primeiro, "ultimo": ultimo, "fin": fin, "chamados": chamados,
            "chamados_total": tot, "reservas": reservas, "gerado_em": timezone.localtime()}


@perfil_requerido("gestor")
def mensal(request):
    hoje = timezone.localdate()
    inicial = {"mes": f"{(hoje.replace(day=1) - timedelta(days=1)):%Y-%m}"}
    form = RelatorioForm(request.GET or None, usuario=request.usuario, initial=inicial)
    if not form.is_bound:
        return render(request, "relatorios/form.html", {"form": form})
    if not form.is_valid():
        return render(request, "relatorios/form.html", {"form": form, "erro": MENSAGEM_GENERICA}, status=400)
    condo, primeiro = form.cleaned_data["condominio"], form.cleaned_data["mes"]
    ctx = montar_relatorio(condo, primeiro)
    formato = request.GET.get("formato", "html")
    auditar(request, "relatorio_mensal", "condominio", condo.id, {"mes": f"{primeiro:%Y-%m}", "formato": formato})
    if formato == "pdf":
        html = render_to_string("relatorios/mensal_pdf.html", ctx)
        try:
            pdf = html_para_pdf(html)
        except ErroPDF:
            return render(request, "erro.html", {"titulo": "PDF indisponível",
                                                 "mensagem": "Não foi possível gerar o PDF agora."}, status=503)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="relatorio-{condo.codigo}-{primeiro:%Y-%m}.pdf"'
        return resp
    ctx["form"] = form
    ctx["querystring"] = request.GET.urlencode()
    return render(request, "relatorios/mensal.html", ctx)
