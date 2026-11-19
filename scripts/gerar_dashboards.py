"""Gera os dashboards provisionados do CondoFácil em deploy/grafana/dashboards/."""
import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
PG = {"type": "grafana-postgresql-datasource", "uid": "analytics"}
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TZ = "America/Sao_Paulo"

# Filtros SQL reutilizados. allValue '__all' = "Todos" sem expandir a lista (funciona com dim vazia)
F_COND = "('__all' IN (${condominio:sqlstring}) OR d.codigo IN (${condominio:sqlstring}))"
F_COND_COD = "('__all' IN (${condominio:sqlstring}) OR i.condominio_codigo IN (${condominio:sqlstring}))"
F_CANAL = "('__all' IN (${canal:sqlstring}) OR i.canal IN (${canal:sqlstring}))"
F_PRIO = "('__all' IN (${prioridade:sqlstring}) OR f.prioridade IN (${prioridade:sqlstring}))"
DIA = "date_trunc('day', {c} AT TIME ZONE '" + TZ + "') AT TIME ZONE '" + TZ + "'"
SEMANA = "date_trunc('week', {c} AT TIME ZONE '" + TZ + "') AT TIME ZONE '" + TZ + "'"
MES = "date_trunc('month', {c} AT TIME ZONE '" + TZ + "') AT TIME ZONE '" + TZ + "'"


class Dash:
    def __init__(self, uid, title, tags, desc, time_from="now-30d", refresh="5m"):
        self.uid, self.title, self.tags, self.desc = uid, title, tags, desc
        self.time_from, self.refresh = time_from, refresh
        self.panels, self.vars, self._y, self._x, self._h, self._id = [], [], 0, 0, 0, 0

    def row(self, title):
        self._newline()
        self._id += 1
        self.panels.append({"type": "row", "title": title, "id": self._id, "collapsed": False,
                            "gridPos": {"x": 0, "y": self._y, "w": 24, "h": 1}, "panels": []})
        self._y += 1

    def _newline(self):
        if self._x:
            self._y += self._h
            self._x, self._h = 0, 0

    def add(self, panel, w=12, h=8):
        if self._x + w > 24:
            self._newline()
        self._id += 1
        panel["id"] = self._id
        panel["gridPos"] = {"x": self._x, "y": self._y, "w": w, "h": h}
        self.panels.append(panel)
        self._x += w
        self._h = max(self._h, h)
        if self._x >= 24:
            self._newline()

    def json(self):
        return {
            "uid": self.uid, "title": self.title, "tags": ["condofacil"] + self.tags,
            "description": self.desc, "timezone": TZ, "editable": False, "graphTooltip": 1,
            "schemaVersion": 39, "version": 1, "refresh": self.refresh, "fiscalYearStartMonth": 0,
            "time": {"from": self.time_from, "to": "now"},
            "timepicker": {}, "weekStart": "monday", "liveNow": False,
            "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                                      "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)",
                                      "name": "Annotations & Alerts", "type": "dashboard"}]},
            "templating": {"list": self.vars}, "links": [
                {"type": "dashboards", "tags": ["condofacil"], "asDropdown": True, "title": "CondoFácil",
                 "includeVars": False, "keepTime": True}],
            "panels": self.panels,
        }


def sql(raw, fmt="table", ref="A"):
    return {"refId": ref, "datasource": PG, "editorMode": "code", "format": fmt, "rawQuery": True, "rawSql": raw.strip()}


def prom(expr, legend="__auto", ref="A", instant=False, fmt=None):
    t = {"refId": ref, "datasource": PROM, "editorMode": "code", "expr": expr, "legendFormat": legend,
         "range": not instant, "instant": instant}
    if fmt:
        t["format"] = fmt
    return t


def panel(kind, title, targets, ds, desc="", unit=None, decimals=None, options=None, overrides=None,
          custom=None, thresholds=None, min_=None, max_=None, transformations=None, mappings=None):
    defaults = {}
    if unit:
        defaults["unit"] = unit
    if decimals is not None:
        defaults["decimals"] = decimals
    if min_ is not None:
        defaults["min"] = min_
    if max_ is not None:
        defaults["max"] = max_
    if custom:
        defaults["custom"] = custom
    if mappings:
        defaults["mappings"] = mappings
    defaults["thresholds"] = thresholds or {"mode": "absolute", "steps": [{"color": "green", "value": None}]}
    p = {"type": kind, "title": title, "description": desc, "datasource": ds, "targets": targets,
         "fieldConfig": {"defaults": defaults, "overrides": overrides or []}, "options": options or {}}
    if transformations:
        p["transformations"] = transformations
    return p


def stat(title, targets, ds, unit=None, desc="", thresholds=None, decimals=None, color_mode="value"):
    return panel("stat", title, targets, ds, desc, unit, decimals, thresholds=thresholds, options={
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        "colorMode": color_mode, "graphMode": "none", "justifyMode": "auto", "textMode": "auto",
        "orientation": "auto", "showPercentChange": False, "wideLayout": True})


def ts(title, targets, ds, unit=None, desc="", stack=False, bars=False, decimals=None, overrides=None,
       thresholds=None, min_=None, legend_calcs=None):
    custom = {"drawStyle": "bars" if bars else "line", "lineWidth": 1 if bars else 2,
              "fillOpacity": 80 if bars else 10, "showPoints": "never", "spanNulls": False,
              "stacking": {"mode": "normal" if stack else "none", "group": "A"},
              "axisPlacement": "auto", "barAlignment": 0, "gradientMode": "none", "lineInterpolation": "linear",
              "thresholdsStyle": {"mode": "line" if thresholds else "off"}}
    return panel("timeseries", title, targets, ds, desc, unit, decimals, custom=custom, overrides=overrides,
                 thresholds=thresholds, min_=min_, options={
                     "legend": {"displayMode": "table" if legend_calcs else "list", "placement": "bottom",
                                "showLegend": True, "calcs": legend_calcs or []},
                     "tooltip": {"mode": "multi", "sort": "desc"}})


def barchart(title, targets, ds, unit=None, desc="", horizontal=False, stack=False, overrides=None):
    return panel("barchart", title, targets, ds, desc, unit, overrides=overrides, custom={
        "lineWidth": 1, "fillOpacity": 80, "gradientMode": "none", "axisPlacement": "auto"}, options={
        "orientation": "horizontal" if horizontal else "auto", "xTickLabelRotation": 0 if horizontal else -45,
        "xTickLabelSpacing": 0, "showValue": "auto", "stacking": "normal" if stack else "none",
        "groupWidth": 0.7, "barWidth": 0.9, "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
        "tooltip": {"mode": "multi", "sort": "none"}})


def table(title, targets, ds, desc="", overrides=None, sort=None, transformations=None):
    opts = {"showHeader": True, "cellHeight": "sm", "footer": {"show": False, "reducer": ["sum"], "countRows": False}}
    if sort:
        opts["sortBy"] = [{"displayName": sort, "desc": True}]
    return panel("table", title, targets, ds, desc, overrides=overrides, options=opts,
                 custom={"align": "auto", "cellOptions": {"type": "auto"}, "inspect": False},
                 transformations=transformations)


def logs(title, expr, desc=""):
    return {"type": "logs", "title": title, "description": desc, "datasource": LOKI,
            "targets": [{"refId": "A", "datasource": LOKI, "editorMode": "code", "expr": expr, "queryType": "range"}],
            "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                        "dedupStrategy": "none", "prettifyLogMessage": False, "showCommonLabels": False,
                        "showLabels": False}}


def ov_unit(name, unit, decimals=None):
    props = [{"id": "unit", "value": unit}]
    if decimals is not None:
        props.append({"id": "decimals", "value": decimals})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def ov_gauge_cell(name, red_at):
    return {"matcher": {"id": "byName", "options": name}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
        {"id": "thresholds", "value": {"mode": "absolute", "steps": [
            {"color": "transparent", "value": None}, {"color": "red", "value": red_at}]}}]}


TH_PCT_SLA = {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 10},
                                            {"color": "red", "value": 25}]}


def var_condominio():
    return {"name": "condominio", "label": "Condomínio", "type": "query", "datasource": PG,
            "query": "SELECT codigo || ' · ' || nome AS __text, codigo AS __value FROM dim_condominio ORDER BY codigo",
            "definition": "SELECT codigo || ' · ' || nome AS __text, codigo AS __value FROM dim_condominio ORDER BY codigo",
            "refresh": 1, "multi": True, "includeAll": True, "allValue": "__all",
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "sort": 0, "hide": 0,
            "options": [], "regex": "", "skipUrlSync": False}


def var_custom(name, label, values):
    return {"name": name, "label": label, "type": "custom", "query": ",".join(values), "multi": True,
            "includeAll": True, "allValue": "__all", "current": {"selected": True, "text": ["All"], "value": ["$__all"]},
            "options": [], "hide": 0, "skipUrlSync": False}


def var_prom(name, label, query, all_value=".+"):
    return {"name": name, "label": label, "type": "query", "datasource": PROM,
            "query": {"query": query, "refId": "PrometheusVariableQueryEditor-VariableQuery", "qryType": 1},
            "definition": query, "refresh": 2, "multi": True, "includeAll": True, "allValue": all_value,
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "sort": 1, "hide": 0,
            "options": [], "regex": "", "skipUrlSync": False}


dashboards = []

# ============================================================== (a) contatos por motivo
d = Dash("cf-contatos-motivo", "Contatos por motivo e por dia", ["negocio", "crm"],
         "Interações registradas no CRM (fato_interacoes), por motivo, canal e dia (fuso de São Paulo).")
d.vars += [var_custom("canal", "Canal", ["telefone", "whatsapp", "email"]), var_condominio()]
FI = f"FROM fato_interacoes i WHERE $__timeFilter(i.iniciado_em) AND {F_CANAL} AND {F_COND_COD}"
d.add(stat("Contatos no período", [sql(f"SELECT count(*) AS contatos {FI}")], PG), w=6, h=4)
d.add(stat("Duração média", [sql(f"SELECT avg(duracao_seg) AS duracao {FI}")], PG, unit="s"), w=6, h=4)
d.add(stat("Resolvidos no 1º contato", [sql(
    f"SELECT 100.0 * count(*) FILTER (WHERE resultado = 'resolvido') / nullif(count(*), 0) AS pct {FI}")], PG,
    unit="percent", decimals=1), w=6, h=4)
d.add(stat("Morador não identificado", [sql(
    f"SELECT 100.0 * count(*) FILTER (WHERE NOT morador_identificado) / nullif(count(*), 0) AS pct {FI}")], PG,
    unit="percent", decimals=1, desc="Contatos de números que não estão no cadastro"), w=6, h=4)
d.add(ts("Contatos por dia, por motivo", [sql(
    f"SELECT {DIA.format(c='i.iniciado_em')} AS time, i.motivo_codigo AS metric, count(*) AS contatos "
    f"{FI} GROUP BY 1, 2 ORDER BY 1", fmt="time_series")], PG, bars=True, stack=True,
    desc="Barras empilhadas: um segmento por motivo. Dia em America/Sao_Paulo."), w=24, h=10)
d.add(barchart("Contatos por motivo e canal", [sql(
    f"SELECT i.motivo_codigo AS motivo, count(*) FILTER (WHERE i.canal = 'telefone') AS telefone, "
    f"count(*) FILTER (WHERE i.canal = 'whatsapp') AS whatsapp, count(*) FILTER (WHERE i.canal = 'email') AS email "
    f"{FI} GROUP BY 1 ORDER BY count(*) DESC")], PG, horizontal=True, stack=True), w=12, h=10)
d.add(table("Resumo por motivo (vw_contatos_por_motivo_dia)", [sql(
    "SELECT v.motivo_codigo AS \"Motivo\", sum(v.contatos) AS \"Contatos\", "
    "round(sum(v.contatos * v.duracao_media_seg)::numeric / nullif(sum(v.contatos), 0)) AS \"Duração média (s)\", "
    "round(sum(v.contatos)::numeric / greatest(count(DISTINCT v.dia), 1), 1) AS \"Média por dia com contato\" "
    "FROM vw_contatos_por_motivo_dia v "
    "WHERE v.dia BETWEEN ($__timeFrom()::timestamptz AT TIME ZONE '" + TZ + "')::date "
    "AND ($__timeTo()::timestamptz AT TIME ZONE '" + TZ + "')::date "
    "AND ('__all' IN (${canal:sqlstring}) OR v.canal IN (${canal:sqlstring})) "
    "GROUP BY 1 ORDER BY 2 DESC")], PG, sort="Contatos",
    desc="A view não tem condomínio: o filtro de condomínio não se aplica a este painel.",
    overrides=[ov_unit("Duração média (s)", "s")]), w=12, h=10)
d.add(ts("Contatos por canal", [sql(
    f"SELECT {DIA.format(c='i.iniciado_em')} AS time, i.canal AS metric, count(*) AS contatos "
    f"{FI} GROUP BY 1, 2 ORDER BY 1", fmt="time_series")], PG), w=12, h=8)
d.add(barchart("Resultado do atendimento por grupo de motivo", [sql(
    f"SELECT i.motivo_grupo AS grupo, count(*) FILTER (WHERE resultado = 'resolvido') AS resolvido, "
    f"count(*) FILTER (WHERE resultado = 'encaminhado') AS encaminhado, "
    f"count(*) FILTER (WHERE resultado = 'pendente') AS pendente, "
    f"count(*) FILTER (WHERE resultado IN ('sem_retorno', 'abandonado')) AS \"sem retorno/abandonado\" "
    f"{FI} GROUP BY 1 ORDER BY count(*) DESC")], PG, stack=True), w=12, h=8)
dashboards.append(("contatos-por-motivo.json", d))

# ============================================================== (b) tempo de resolução
d = Dash("cf-tempo-resolucao", "Tempo médio de resolução de chamados", ["negocio", "chamados"],
         "Chamados resolvidos no período (vw_tempo_resolucao): horas da abertura até 'resolvido', e % que "
         "estourou o prazo de SLA. O período filtra pela data de resolução.", time_from="now-90d")
d.vars += [var_condominio(), var_custom("prioridade", "Prioridade", ["urgente", "alta", "media", "baixa"])]
VR = (f"FROM vw_tempo_resolucao v JOIN fato_chamados f USING (chamado_id) "
      f"LEFT JOIN dim_condominio d ON d.condominio_id = v.condominio_id "
      f"WHERE $__timeFilter(v.resolvido_em) AND {F_COND} AND {F_PRIO}")
d.add(stat("Resolvidos no período", [sql(f"SELECT count(*) AS resolvidos {VR}")], PG), w=6, h=4)
d.add(stat("Tempo médio até resolver", [sql(f"SELECT avg(v.horas_ate_resolver) AS horas {VR}")], PG,
           unit="h", decimals=1), w=6, h=4)
d.add(stat("Mediana", [sql(
    f"SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY v.horas_ate_resolver) AS horas {VR}")], PG,
    unit="h", decimals=1), w=6, h=4)
d.add(stat("% fora do SLA", [sql(
    f"SELECT 100.0 * count(*) FILTER (WHERE v.estourou_sla) / nullif(count(*), 0) AS pct {VR}")], PG,
    unit="percent", decimals=1, thresholds=TH_PCT_SLA, color_mode="background"), w=6, h=4)
d.add(barchart("Tempo médio por prioridade", [sql(
    f"SELECT v.prioridade, avg(v.horas_ate_resolver) AS \"horas (média)\", "
    f"percentile_cont(0.9) WITHIN GROUP (ORDER BY v.horas_ate_resolver) AS \"horas (p90)\" {VR} "
    "GROUP BY 1 ORDER BY array_position(ARRAY['urgente','alta','media','baixa']::text[], v.prioridade::text)")], PG,
    unit="h"), w=8, h=9)
d.add(barchart("% fora do SLA por prioridade", [sql(
    f"SELECT v.prioridade, 100.0 * count(*) FILTER (WHERE v.estourou_sla) / count(*) AS \"% fora do SLA\" {VR} "
    "GROUP BY 1 ORDER BY array_position(ARRAY['urgente','alta','media','baixa']::text[], v.prioridade::text)")], PG,
    unit="percent"), w=8, h=9)
d.add(ts("Tempo médio por semana", [sql(
    f"SELECT {SEMANA.format(c='v.resolvido_em')} AS time, v.prioridade AS metric, avg(v.horas_ate_resolver) AS horas "
    f"{VR} GROUP BY 1, 2 ORDER BY 1", fmt="time_series")], PG, unit="h"), w=8, h=9)
d.add(table("Por categoria", [sql(
    f"SELECT v.categoria AS \"Categoria\", count(*) AS \"Resolvidos\", "
    f"round(avg(v.horas_ate_resolver)::numeric, 1) AS \"Horas (média)\", "
    f"round(100.0 * count(*) FILTER (WHERE v.estourou_sla) / count(*), 1) AS \"% fora do SLA\", "
    f"round(avg(f.reaberturas)::numeric, 2) AS \"Reaberturas/chamado\" {VR} GROUP BY 1 ORDER BY 3 DESC")], PG,
    sort="Horas (média)", overrides=[ov_unit("Horas (média)", "h"), ov_unit("% fora do SLA", "percent"),
                                     ov_gauge_cell("% fora do SLA", 25)]), w=12, h=10)
d.add(table("Por condomínio", [sql(
    f"SELECT d.codigo AS \"Código\", d.nome AS \"Condomínio\", count(*) AS \"Resolvidos\", "
    f"round(avg(v.horas_ate_resolver)::numeric, 1) AS \"Horas (média)\", "
    f"round(100.0 * count(*) FILTER (WHERE v.estourou_sla) / count(*), 1) AS \"% fora do SLA\" {VR} "
    "GROUP BY 1, 2 ORDER BY 4 DESC")], PG, sort="Horas (média)",
    overrides=[ov_unit("Horas (média)", "h"), ov_unit("% fora do SLA", "percent"),
               ov_gauge_cell("% fora do SLA", 25)]), w=12, h=10)
d.add(table("Tempo até a triagem (primeira saída de 'aberto')", [sql(
    "SELECT f.prioridade AS \"Prioridade\", count(*) AS \"Chamados\", "
    "round(avg(extract(epoch FROM f.triado_em - f.criado_em) / 3600.0)::numeric, 2) AS \"Horas até triagem (média)\" "
    "FROM fato_chamados f LEFT JOIN dim_condominio d ON d.condominio_id = f.condominio_id "
    f"WHERE f.triado_em IS NOT NULL AND $__timeFilter(f.criado_em) AND {F_COND} AND {F_PRIO} "
    "GROUP BY 1 ORDER BY array_position(ARRAY['urgente','alta','media','baixa']::text[], f.prioridade::text)")], PG,
    desc="Chamados abertos no período", overrides=[ov_unit("Horas até triagem (média)", "h")]), w=24, h=7)
dashboards.append(("tempo-resolucao.json", d))

# ============================================================== (c) chamados abertos
d = Dash("cf-chamados-abertos", "Chamados abertos por condomínio", ["negocio", "chamados"],
         "Estado atual (fato_chamados): chamados que não estão resolvidos, fechados ou cancelados. "
         "Não depende do período selecionado. Fora do SLA = agora > prazo_sla.", time_from="now-24h", refresh="1m")
d.vars += [var_condominio(), var_custom("prioridade", "Prioridade", ["urgente", "alta", "media", "baixa"])]
AB = ("FROM fato_chamados f LEFT JOIN dim_condominio d ON d.condominio_id = f.condominio_id "
      f"WHERE f.status_atual NOT IN ('resolvido', 'fechado', 'cancelado') AND {F_COND} AND {F_PRIO}")
d.add(stat("Abertos agora", [sql(f"SELECT count(*) AS abertos {AB}")], PG), w=6, h=4)
d.add(stat("Fora do SLA", [sql(f"SELECT count(*) FILTER (WHERE now() > f.prazo_sla) AS fora {AB}")], PG,
           thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}]},
           color_mode="background"), w=6, h=4)
d.add(stat("Urgentes abertos", [sql(f"SELECT count(*) FILTER (WHERE f.prioridade = 'urgente') AS urgentes {AB}")], PG,
           thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1}]}),
      w=6, h=4)
d.add(stat("Idade média dos abertos", [sql(
    f"SELECT avg(extract(epoch FROM now() - f.criado_em) / 3600.0) AS horas {AB}")], PG, unit="h", decimals=1), w=6, h=4)
d.add(barchart("Abertos por condomínio (no prazo × fora do SLA)", [sql(
    f"SELECT d.codigo AS condominio, count(*) FILTER (WHERE now() <= f.prazo_sla) AS \"no prazo\", "
    f"count(*) FILTER (WHERE now() > f.prazo_sla) AS \"fora do SLA\" {AB} "
    "GROUP BY 1 ORDER BY count(*) DESC LIMIT 25")], PG, stack=True, overrides=[
    {"matcher": {"id": "byName", "options": "fora do SLA"}, "properties": [
        {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}}]},
    {"matcher": {"id": "byName", "options": "no prazo"}, "properties": [
        {"id": "color", "value": {"mode": "fixed", "fixedColor": "green"}}]}]), w=24, h=10)
d.add(table("Por condomínio (vw_chamados_abertos_por_condominio)", [sql(
    "SELECT v.codigo AS \"Código\", v.nome AS \"Condomínio\", sum(v.chamados) AS \"Abertos\", "
    "sum(v.fora_do_sla) AS \"Fora do SLA\", "
    "sum(v.chamados) FILTER (WHERE v.prioridade IN ('urgente', 'alta')) AS \"Urgentes/altos\", "
    "string_agg(DISTINCT v.status_atual, ', ') AS \"Status presentes\" "
    "FROM vw_chamados_abertos_por_condominio v "
    "WHERE ('__all' IN (${condominio:sqlstring}) OR v.codigo IN (${condominio:sqlstring})) "
    "AND ('__all' IN (${prioridade:sqlstring}) OR v.prioridade IN (${prioridade:sqlstring})) "
    "GROUP BY 1, 2 ORDER BY 4 DESC, 3 DESC")], PG, sort="Fora do SLA",
    overrides=[ov_gauge_cell("Fora do SLA", 1)]), w=12, h=11)
d.add(barchart("Abertos por status", [sql(
    f"SELECT f.status_atual AS status, count(*) AS chamados {AB} GROUP BY 1 "
    "ORDER BY array_position(ARRAY['aberto','em_triagem','atribuido','em_execucao','aguardando_morador']::text[], "
    "f.status_atual::text)")], PG), w=12, h=11)
d.add(table("Fora do SLA há mais tempo", [sql(
    "SELECT f.protocolo AS \"Protocolo\", d.codigo AS \"Cond.\", f.categoria AS \"Categoria\", "
    "f.subcategoria AS \"Subcategoria\", f.prioridade AS \"Prioridade\", f.status_atual AS \"Status\", "
    "f.criado_em AS \"Aberto em\", f.prazo_sla AS \"Prazo SLA\", "
    "round((extract(epoch FROM now() - f.prazo_sla) / 3600.0)::numeric, 1) AS \"Horas de atraso\" "
    f"{AB} AND now() > f.prazo_sla ORDER BY f.prazo_sla LIMIT 50")], PG,
    overrides=[ov_unit("Horas de atraso", "h")]), w=24, h=10)
dashboards.append(("chamados-abertos.json", d))

# ============================================================== (d) reservas por espaço
d = Dash("cf-reservas-espaco", "Reservas por espaço", ["negocio", "reservas"],
         "Reservas (fato_reservas, estado atual) pela data de uso; lista de espera (fato_lista_espera).",
         time_from="now-6M")
d.vars += [var_condominio()]
FR = ("FROM fato_reservas r LEFT JOIN dim_condominio d ON d.condominio_id = r.condominio_id "
      f"WHERE r.data BETWEEN ($__timeFrom()::timestamptz AT TIME ZONE '{TZ}')::date "
      f"AND ($__timeTo()::timestamptz AT TIME ZONE '{TZ}')::date AND {F_COND}")
d.add(stat("Reservas efetivas", [sql(
    f"SELECT count(*) FILTER (WHERE r.status_atual IN ('confirmada', 'concluida')) AS efetivas {FR}")], PG), w=6, h=4)
d.add(stat("Canceladas", [sql(f"SELECT count(*) FILTER (WHERE r.status_atual = 'cancelada') AS canceladas {FR}")], PG),
      w=6, h=4)
d.add(stat("Taxa de cancelamento", [sql(
    f"SELECT 100.0 * count(*) FILTER (WHERE r.status_atual = 'cancelada') / nullif(count(*), 0) AS pct {FR}")], PG,
    unit="percent", decimals=1), w=6, h=4)
d.add(stat("Entradas na lista de espera", [sql(
    "SELECT count(*) AS entradas FROM fato_lista_espera l "
    f"WHERE l.status = 'aguardando' AND $__timeFilter(l.ocorrido_em)")], PG,
    desc="Sem filtro de condomínio (o evento de lista de espera não traz o condomínio)"), w=6, h=4)
d.add(barchart("Reservas por espaço", [sql(
    f"SELECT d.codigo || ' · ' || r.espaco_nome AS espaco, "
    f"count(*) FILTER (WHERE r.status_atual IN ('confirmada', 'concluida')) AS efetivas, "
    f"count(*) FILTER (WHERE r.status_atual = 'pendente') AS pendentes, "
    f"count(*) FILTER (WHERE r.status_atual = 'cancelada') AS canceladas {FR} "
    "GROUP BY 1 ORDER BY count(*) DESC LIMIT 30")], PG, horizontal=True, stack=True), w=12, h=14)
d.add(table("Por espaço e mês (vw_reservas_por_espaco)", [sql(
    "SELECT v.condominio_codigo AS \"Cond.\", v.espaco_nome AS \"Espaço\", to_char(v.mes, 'YYYY-MM') AS \"Mês\", "
    "v.reservas_efetivas AS \"Efetivas\", v.canceladas AS \"Canceladas\" FROM vw_reservas_por_espaco v "
    f"WHERE v.mes BETWEEN date_trunc('month', ($__timeFrom()::timestamptz AT TIME ZONE '{TZ}'))::date "
    f"AND ($__timeTo()::timestamptz AT TIME ZONE '{TZ}')::date "
    "AND ('__all' IN (${condominio:sqlstring}) OR v.condominio_codigo IN (${condominio:sqlstring})) "
    "ORDER BY 3 DESC, 4 DESC")], PG), w=12, h=14)
d.add(ts("Reservas efetivas por mês, por tipo de espaço", [sql(
    f"SELECT date_trunc('month', r.data)::timestamp AT TIME ZONE '{TZ}' AS time, r.espaco_nome AS metric, "
    f"count(*) FILTER (WHERE r.status_atual IN ('confirmada', 'concluida')) AS reservas {FR} "
    "GROUP BY 1, 2 ORDER BY 1", fmt="time_series")], PG, bars=True, stack=True), w=12, h=9)
d.add(barchart("Lista de espera por desfecho", [sql(
    "SELECT to_char(date_trunc('month', l.data), 'YYYY-MM') AS mes, "
    "count(*) FILTER (WHERE l.status = 'aguardando') AS entradas, "
    "count(*) FILTER (WHERE l.status = 'promovida') AS promovidas, "
    "count(*) FILTER (WHERE l.status = 'expirada') AS expiradas, "
    "count(*) FILTER (WHERE l.status = 'cancelada') AS canceladas FROM fato_lista_espera l "
    "WHERE $__timeFilter(l.ocorrido_em) GROUP BY 1 ORDER BY 1")], PG), w=12, h=9)
dashboards.append(("reservas-por-espaco.json", d))

# ============================================================== (e) erros por serviço
d = Dash("cf-erros-servico", "Erros por serviço", ["operacao", "erros"],
         "Taxa de respostas 5xx (métricas HTTP do OTel no Prometheus), erros do pipeline e logs de erro (Loki).",
         time_from="now-6h", refresh="30s")
d.vars += [var_prom("servico", "Serviço", "label_values(http_server_request_duration_seconds_count, service_name)")]
SEL = 'service_name=~"$servico"'
d.add(ts("Taxa de 5xx por serviço (%)", [prom(
    f'100 * sum by (service_name) (rate(http_server_request_duration_seconds_count{{{SEL}, http_response_status_code=~"5.."}}[$__rate_interval]))'
    f' / sum by (service_name) (rate(http_server_request_duration_seconds_count{{{SEL}}}[$__rate_interval]))',
    "{{service_name}}")], PROM, unit="percent", min_=0,
    thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}]},
    desc="Linha vermelha = limite do alerta (1% por 5 min)"), w=12, h=8)
d.add(ts("Respostas 5xx por segundo, por rota", [prom(
    f'sum by (service_name, http_route, http_response_status_code) (rate(http_server_request_duration_seconds_count{{{SEL}, http_response_status_code=~"5.."}}[$__rate_interval]))',
    "{{service_name}} {{http_route}} {{http_response_status_code}}")], PROM, unit="reqps", min_=0), w=12, h=8)
d.add(ts("Requisições por status (classe)", [prom(
    f'sum by (service_name, classe) (label_replace(rate(http_server_request_duration_seconds_count{{{SEL}}}[$__rate_interval]), "classe", "${{1}}xx", "http_response_status_code", "([0-9]).."))',
    "{{service_name}} {{classe}}")], PROM, unit="reqps", stack=True, min_=0), w=12, h=8)
d.add(ts("Erros do pipeline", [
    prom("sum by (source, tipo) (increase(outbox_erros_total[$__rate_interval]))", "relay {{source}} {{tipo}}", "A"),
    prom("sum by (topic) (increase(consumer_eventos_rejeitados_total[$__rate_interval]))", "DLQ {{topic}}", "B")],
    PROM, bars=True, min_=0, desc="Falhas de entrega/banco no outbox-relay e mensagens enviadas à dlq.analytics"),
    w=12, h=8)
LOG_ERR = '{service_name=~"$servico"} | severity_text=~"ERROR|CRITICAL|FATAL"'
d.add(ts("Logs de erro por serviço", [{
    "refId": "A", "datasource": LOKI, "editorMode": "code", "queryType": "range", "legendFormat": "{{service_name}}",
    "expr": f'sum by (service_name) (count_over_time({LOG_ERR} [$__auto]))'}], LOKI, bars=True, stack=True, min_=0),
    w=24, h=7)
d.add(logs("Logs de erro (Loki, OTLP)", LOG_ERR,
           desc="Logs OTLP no Loki 3: service_name é label; severity_text é metadado estruturado."), w=24, h=14)
dashboards.append(("erros-por-servico.json", d))

# ============================================================== (f) latência por endpoint
d = Dash("cf-latencia-endpoint", "Latência por endpoint", ["operacao", "latencia"],
         "p50/p95/p99 de http.server.request.duration (histograma OTel) por http_route.",
         time_from="now-6h", refresh="30s")
d.vars += [var_prom("servico", "Serviço", "label_values(http_server_request_duration_seconds_count, service_name)"),
           var_prom("rota", "Rota", 'label_values(http_server_request_duration_seconds_count{service_name=~"$servico"}, http_route)')]
SEL = 'service_name=~"$servico", http_route=~"$rota"'
for q, w in (("0.50", 8), ("0.95", 8), ("0.99", 8)):
    d.add(ts(f"p{int(float(q) * 100)} por rota", [prom(
        f'histogram_quantile({q}, sum by (le, service_name, http_route) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}[$__rate_interval])))',
        "{{service_name}} {{http_route}}")], PROM, unit="s", min_=0), w=w, h=9)
d.add(ts("p50 / p95 / p99 do serviço (todas as rotas filtradas)", [
    prom(f'histogram_quantile(0.50, sum by (le, service_name) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}[$__rate_interval])))', "{{service_name}} p50", "A"),
    prom(f'histogram_quantile(0.95, sum by (le, service_name) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}[$__rate_interval])))', "{{service_name}} p95", "B"),
    prom(f'histogram_quantile(0.99, sum by (le, service_name) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}[$__rate_interval])))', "{{service_name}} p99", "C")],
    PROM, unit="s", min_=0), w=12, h=9)
d.add(ts("Requisições por segundo, por rota", [prom(
    f'sum by (service_name, http_route) (rate(http_server_request_duration_seconds_count{{{SEL}}}[$__rate_interval]))',
    "{{service_name}} {{http_route}}")], PROM, unit="reqps", min_=0), w=12, h=9)
RNG = "[$__range]"
d.add(table("Rotas no período (p50, p95, p99, volume)", [
    prom(f'histogram_quantile(0.50, sum by (le, service_name, http_route) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}{RNG})))', "", "A", instant=True, fmt="table"),
    prom(f'histogram_quantile(0.95, sum by (le, service_name, http_route) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}{RNG})))', "", "B", instant=True, fmt="table"),
    prom(f'histogram_quantile(0.99, sum by (le, service_name, http_route) (rate(http_server_request_duration_seconds_bucket{{{SEL}}}{RNG})))', "", "C", instant=True, fmt="table"),
    prom(f'sum by (service_name, http_route) (increase(http_server_request_duration_seconds_count{{{SEL}}}{RNG}))', "", "D", instant=True, fmt="table")],
    PROM, sort="p95", transformations=[
        {"id": "merge", "options": {}},
        {"id": "organize", "options": {"excludeByName": {"Time": True},
                                       "renameByName": {"service_name": "Serviço", "http_route": "Rota",
                                                        "Value #A": "p50", "Value #B": "p95", "Value #C": "p99",
                                                        "Value #D": "Requisições"}}}],
    overrides=[ov_unit("p50", "s"), ov_unit("p95", "s"), ov_unit("p99", "s"), ov_unit("Requisições", "short", 0)]),
    w=24, h=11)
dashboards.append(("latencia-por-endpoint.json", d))

# ============================================================== (g) operação / infra
d = Dash("cf-operacao", "Operação e infraestrutura", ["operacao", "infra", "pipeline"],
         "Memória por container (docker_stats), host (hostmetrics), Postgres (receiver postgresql) e pipeline "
         "(lag do consumer, outbox pendente).", time_from="now-6h", refresh="30s")
d.add({"type": "alertlist", "title": "Alertas", "datasource": None, "targets": [],
       "options": {"viewMode": "list", "groupMode": "default", "groupBy": [], "maxItems": 20, "sortOrder": 1,
                   "dashboardAlerts": False, "alertName": "", "alertInstanceLabelFilter": "", "folder": None,
                   "stateFilter": {"firing": True, "pending": True, "noData": True, "normal": False, "error": True},
                   "showInstances": False}}, w=8, h=8)
d.add(stat("Outbox pendente", [prom("sum by (source) (outbox_pendentes)", "{{source}}", instant=True)], PROM,
           thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1},
                                                      {"color": "red", "value": 1000}]}, color_mode="background"),
      w=4, h=8)
d.add(stat("Lag do consumer", [prom("sum(kafka_consumer_lag)", "total", instant=True)], PROM,
           thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 100},
                                                      {"color": "red", "value": 1000}]}, color_mode="background"),
      w=4, h=8)
d.add(stat("Disco / (host)", [prom(
    '100 * sum(system_filesystem_usage_bytes{mountpoint="/", state="used"}) / sum(system_filesystem_usage_bytes{mountpoint="/", state=~"used|free"})',
    "uso", instant=True)], PROM, unit="percent", decimals=1,
    thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 70},
                                               {"color": "red", "value": 80}]}, color_mode="background"), w=4, h=8)
d.add(stat("Horas desde o último backup", [sql("SELECT horas_desde_ultimo FROM vw_ultimo_backup")], PG, unit="h",
           decimals=1, thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None},
                                                                  {"color": "red", "value": 26}]},
           color_mode="background", desc="ops_backups, gravado pelo backup-postgres.sh"), w=4, h=8)
d.row("Memória")
d.add(ts("Memória por container", [prom("sum by (container_name) (container_memory_usage_total_bytes)",
                                        "{{container_name}}")], PROM, unit="bytes", stack=True, min_=0,
         legend_calcs=["lastNotNull", "max"]), w=12, h=10)
d.add(ts("Memória por container (% do mem_limit)", [prom(
    "100 * sum by (container_name) (container_memory_usage_total_bytes) / sum by (container_name) (container_memory_usage_limit_bytes)",
    "{{container_name}}")], PROM, unit="percent", min_=0, legend_calcs=["lastNotNull", "max"],
    thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 90}]}),
    w=12, h=10)
d.add(ts("Memória do host", [prom("sum by (state) (system_memory_usage_bytes)", "{{state}}")], PROM, unit="bytes",
         stack=True, min_=0), w=12, h=8)
d.add(ts("Swap e carga", [
    prom('sum by (state) (system_paging_usage_bytes)', "swap {{state}}", "A"),
    prom("system_cpu_load_average_1m", "load 1m", "B")], PROM, overrides=[
    {"matcher": {"id": "byFrameRefID", "options": "A"}, "properties": [{"id": "unit", "value": "bytes"}]},
    {"matcher": {"id": "byFrameRefID", "options": "B"}, "properties": [
        {"id": "unit", "value": "short"}, {"id": "custom.axisPlacement", "value": "right"}]}]), w=12, h=8)
d.row("Postgres")
d.add(ts("Conexões por banco", [
    prom("sum by (postgresql_database_name) (postgresql_backends)", "{{postgresql_database_name}}", "A"),
    prom("max(postgresql_connection_max)", "max_connections", "B")], PROM, min_=0, stack=False), w=12, h=8)
d.add(ts("Tamanho dos bancos", [prom("sum by (postgresql_database_name) (postgresql_db_size_bytes)",
                                     "{{postgresql_database_name}}")], PROM, unit="bytes", min_=0), w=12, h=8)
d.row("Pipeline")
d.add(ts("Lag do consumer por tópico", [prom("sum by (topic) (kafka_consumer_lag)", "{{topic}}")], PROM, min_=0,
         thresholds={"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1000}]}),
      w=12, h=8)
d.add(ts("Outbox pendente por origem", [prom("sum by (source) (outbox_pendentes)", "{{source}}")], PROM, min_=0),
      w=12, h=8)
d.add(ts("Eventos por segundo", [
    prom("sum by (source) (rate(outbox_publicados_total[$__rate_interval]))", "publicados {{source}}", "A"),
    prom("sum(rate(consumer_eventos_processados_total[$__rate_interval]))", "processados", "B"),
    prom("sum(rate(consumer_eventos_duplicados_total[$__rate_interval]))", "duplicados", "C"),
    prom("sum(rate(consumer_eventos_ignorados_total[$__rate_interval]))", "ignorados (sem handler)", "D")],
    PROM, unit="ops", min_=0), w=12, h=8)
d.add(ts("Atraso de publicação da outbox (p50 / p95)", [
    prom("histogram_quantile(0.5, sum by (le) (rate(outbox_atraso_publicacao_seconds_bucket[$__rate_interval])))", "p50", "A"),
    prom("histogram_quantile(0.95, sum by (le) (rate(outbox_atraso_publicacao_seconds_bucket[$__rate_interval])))", "p95", "B")],
    PROM, unit="s", min_=0, desc="ocorrido_em → confirmação do Kafka. Durante o backfill fica em meses (esperado)."),
    w=12, h=8)
d.add(ts("Mensagens na DLQ (dlq.analytics)", [prom(
    "sum by (topic) (increase(consumer_eventos_rejeitados_total[$__rate_interval]))", "{{topic}}")], PROM, bars=True,
    min_=0), w=12, h=7)
d.add(table("Últimas mensagens rejeitadas (eventos_rejeitados)", [sql(
    "SELECT rejeitado_em AS \"Quando\", topic AS \"Tópico\", particao AS \"Partição\", \"offset\" AS \"Offset\", "
    "erro AS \"Erro\" FROM eventos_rejeitados ORDER BY id DESC LIMIT 20")], PG), w=12, h=7)
dashboards.append(("operacao.json", d))

OUT.mkdir(parents=True, exist_ok=True)
for nome, dash in dashboards:
    (OUT / nome).write_text(json.dumps(dash.json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ok", nome, len(dash.panels), "painéis")
