"""Reservas de espaço comum: regras, conflito (EXCLUDE do banco) e lista de espera.

As regras de negócio são da app; a garantia contra overbooking é do banco
(EXCLUDE USING gist em reservas). Por isso o INSERT é a "checagem" de conflito:
capturamos a ExclusionViolation (SQLSTATE 23P01) num savepoint e oferecemos a
lista de espera. Datas/horas de reserva são locais (America/Sao_Paulo), como a
coluna `periodo` (tsrange sem fuso).
"""

import logging
from calendar import monthrange
from datetime import date, datetime, timedelta

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from condoadmin.db import EXCLUSION_VIOLATION, UNIQUE_VIOLATION, sqlstate
from condoadmin.logs import log_acao
from contas.auditoria import auditar
from reservas.models import Espaco

logger = logging.getLogger("condoadmin.reservas")

STATUS_ATIVOS = ("pendente", "confirmada")
DIAS_INADIMPLENCIA = 30


class ReservaRecusada(Exception):
    def __init__(self, erros):
        self.erros = erros if isinstance(erros, list) else [erros]
        super().__init__("; ".join(self.erros))


class HorarioOcupado(Exception):
    """O EXCLUDE recusou: há reserva ativa sobreposta. A tela oferece a lista de espera."""


def agora_local():
    return timezone.localtime().replace(tzinfo=None)


def _horas(td):
    return td.total_seconds() / 3600


def inadimplente(cur, unidade_id, hoje):
    cur.execute("SELECT EXISTS (SELECT 1 FROM boletos WHERE unidade_id = %s AND status = 'aberto' "
                "AND vencimento < %s)", [unidade_id, hoje - timedelta(days=DIAS_INADIMPLENCIA)])
    return cur.fetchone()[0]


def reservas_no_mes(cur, espaco_id, unidade_id, dia, ignorar_id=None):
    primeiro = dia.replace(day=1)
    ultimo = dia.replace(day=monthrange(dia.year, dia.month)[1])
    cur.execute("SELECT count(*) FROM reservas WHERE espaco_id = %s AND unidade_id = %s "
                "AND data BETWEEN %s AND %s AND status IN ('pendente','confirmada','concluida') "
                "AND id IS DISTINCT FROM %s", [espaco_id, unidade_id, primeiro, ultimo, ignorar_id])
    return cur.fetchone()[0]


def validar_regras(cur, espaco, unidade_id, morador_id, dia, inicio, fim, convidados=0, agora=None):
    """Lista de violações (vazia = ok). Não verifica conflito de horário (é do banco)."""
    agora = agora or agora_local()
    erros = []
    if fim <= inicio:
        erros.append("O horário de término deve ser depois do início.")
        return erros
    ini_dt, fim_dt = datetime.combine(dia, inicio), datetime.combine(dia, fim)
    if not espaco.ativo:
        erros.append("Espaço inativo.")
    if inicio < espaco.horario_abertura or fim > espaco.horario_fechamento:
        erros.append(f"Fora do horário de funcionamento ({espaco.horario_abertura:%H:%M}–"
                     f"{espaco.horario_fechamento:%H:%M}).")
    if _horas(fim_dt - ini_dt) > espaco.duracao_max_horas:
        erros.append(f"Duração máxima de {espaco.duracao_max_horas} h.")
    if _horas(ini_dt - agora) < espaco.antecedencia_min_horas:
        erros.append(f"Reserva exige antecedência mínima de {espaco.antecedencia_min_horas} h.")
    if dia > agora.date() + timedelta(days=espaco.antecedencia_max_dias):
        erros.append(f"Reserva só pode ser feita com até {espaco.antecedencia_max_dias} dias de antecedência.")
    if convidados is not None and convidados > espaco.capacidade:
        erros.append(f"Capacidade máxima do espaço: {espaco.capacidade} pessoas.")
    cur.execute("SELECT 1 FROM vinculos v JOIN unidades u ON u.id = v.unidade_id "
                "WHERE v.unidade_id = %s AND v.morador_id = %s AND v.fim IS NULL AND u.condominio_id = %s",
                [unidade_id, morador_id, espaco.condominio_id])
    if not cur.fetchone():
        erros.append("O morador não tem vínculo ativo com a unidade neste condomínio.")
    if reservas_no_mes(cur, espaco.id, unidade_id, dia) >= espaco.limite_mensal_por_unidade:
        erros.append(f"Limite de {espaco.limite_mensal_por_unidade} reserva(s) por mês para a unidade "
                     "neste espaço atingido.")
    if espaco.bloqueia_inadimplente and inadimplente(cur, unidade_id, agora.date()):
        erros.append(f"Unidade com boleto vencido há mais de {DIAS_INADIMPLENCIA} dias: reserva bloqueada.")
    return erros


def _inserir_reserva(cur, espaco_id, unidade_id, morador_id, dia, inicio, fim, convidados, usuario_id):
    """INSERT num savepoint; ExclusionViolation → HorarioOcupado (a transação externa segue viva)."""
    try:
        with transaction.atomic():
            cur.execute(
                "INSERT INTO reservas (espaco_id, unidade_id, morador_id, data, inicio, fim, convidados, "
                "status, criado_por, protocolo) VALUES (%s, %s, %s, %s, %s, %s, %s, 'confirmada', %s, NULL) "
                "RETURNING id, protocolo",
                [espaco_id, unidade_id, morador_id, dia, inicio, fim, convidados, usuario_id])
            return cur.fetchone()
    except IntegrityError as e:
        if sqlstate(e) == EXCLUSION_VIOLATION:
            raise HorarioOcupado() from e
        raise


def _travar_unidade(cur, unidade_id):
    # Serializa reservas da mesma unidade (limite mensal sob concorrência).
    cur.execute("SELECT id FROM unidades WHERE id = %s FOR UPDATE", [unidade_id])


def criar_reserva(request, espaco_id, unidade_id, morador_id, dia, inicio, fim, convidados=0):
    usuario = request.usuario
    with transaction.atomic(), connection.cursor() as cur:
        espaco = Espaco.objects.get(id=espaco_id)
        _travar_unidade(cur, unidade_id)
        erros = validar_regras(cur, espaco, unidade_id, morador_id, dia, inicio, fim, convidados)
        if erros:
            raise ReservaRecusada(erros)
        reserva_id, protocolo = _inserir_reserva(cur, espaco.id, unidade_id, morador_id, dia, inicio,
                                                 fim, convidados, usuario.id)
        auditar(request, "criar_reserva", "reserva", reserva_id, {"protocolo": protocolo})
    log_acao(logger, "criar_reserva", "reserva criada", protocolo=protocolo, reserva_id=reserva_id)
    return reserva_id, protocolo


def entrar_lista_espera(request, espaco_id, unidade_id, morador_id, dia, inicio, fim):
    usuario = request.usuario
    with transaction.atomic(), connection.cursor() as cur:
        espaco = Espaco.objects.get(id=espaco_id)
        _travar_unidade(cur, unidade_id)
        erros = validar_regras(cur, espaco, unidade_id, morador_id, dia, inicio, fim, 0)
        if erros:
            raise ReservaRecusada(erros)
        try:
            with transaction.atomic():
                cur.execute(
                    "INSERT INTO lista_espera (espaco_id, unidade_id, morador_id, data, inicio, fim, criado_por) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    [espaco.id, unidade_id, morador_id, dia, inicio, fim, usuario.id])
                (le_id,) = cur.fetchone()
        except IntegrityError as e:
            if sqlstate(e) == UNIQUE_VIOLATION:
                raise ReservaRecusada("A unidade já está na lista de espera deste horário.") from e
            raise
        cur.execute("SELECT count(*) FROM lista_espera WHERE espaco_id = %s AND data = %s "
                    "AND status = 'aguardando' AND (criado_em, id) <= "
                    "(SELECT criado_em, id FROM lista_espera WHERE id = %s)", [espaco.id, dia, le_id])
        (posicao,) = cur.fetchone()
        auditar(request, "entrar_lista_espera", "lista_espera", le_id, {"posicao": posicao})
    log_acao(logger, "entrar_lista_espera", "entrada na lista de espera", lista_espera_id=le_id)
    return le_id, posicao


def promover_fila(cur, espaco, dia, agora=None):
    """Promove o primeiro da fila (por ordem de entrada) que caiba no horário e passe nas
    regras. Entradas cujo horário já não respeita a antecedência mínima expiram.
    Roda na mesma transação do cancelamento. Retorna (lista_espera_id, reserva_id) ou None."""
    agora = agora or agora_local()
    cur.execute("SELECT id, unidade_id, morador_id, inicio, fim, criado_por FROM lista_espera "
                "WHERE espaco_id = %s AND data = %s AND status = 'aguardando' "
                "ORDER BY criado_em, id FOR UPDATE", [espaco.id, dia])
    for le_id, unidade_id, morador_id, inicio, fim, criado_por in cur.fetchall():
        if _horas(datetime.combine(dia, inicio) - agora) < espaco.antecedencia_min_horas:
            cur.execute("UPDATE lista_espera SET status = 'expirada' WHERE id = %s", [le_id])
            continue
        _travar_unidade(cur, unidade_id)
        if validar_regras(cur, espaco, unidade_id, morador_id, dia, inicio, fim, 0, agora):
            continue  # não pode ser promovido agora (limite, inadimplência...); segue aguardando
        try:
            reserva_id, _ = _inserir_reserva(cur, espaco.id, unidade_id, morador_id, dia, inicio, fim,
                                             0, criado_por)
        except HorarioOcupado:
            continue  # o horário dele ainda conflita com outra reserva
        cur.execute("UPDATE lista_espera SET status = 'promovida', reserva_id = %s WHERE id = %s",
                    [reserva_id, le_id])
        log_acao(logger, "promover_lista_espera", "lista de espera promovida",
                 lista_espera_id=le_id, reserva_id=reserva_id)
        return le_id, reserva_id
    return None


def cancelar_reserva(request, reserva_id, motivo):
    motivo = (motivo or "").strip()[:200]
    if len(motivo) < 3:
        raise ReservaRecusada("Informe o motivo do cancelamento.")
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("SELECT espaco_id, data, inicio, status FROM reservas WHERE id = %s FOR UPDATE",
                    [reserva_id])
        linha = cur.fetchone()
        if not linha:
            raise ReservaRecusada("Reserva não encontrada.")
        espaco_id, dia, inicio, status = linha
        if status not in STATUS_ATIVOS:
            raise ReservaRecusada("A reserva não está ativa.")
        espaco = Espaco.objects.get(id=espaco_id)
        if _horas(datetime.combine(dia, inicio) - agora_local()) < espaco.cancelamento_min_horas:
            raise ReservaRecusada(f"Cancelamento exige antecedência mínima de "
                                  f"{espaco.cancelamento_min_horas} h.")
        cur.execute("UPDATE reservas SET status = 'cancelada', cancelado_em = now(), "
                    "motivo_cancelamento = %s WHERE id = %s", [motivo, reserva_id])
        promovida = promover_fila(cur, espaco, dia)
        auditar(request, "cancelar_reserva", "reserva", reserva_id,
                {"motivo": motivo, "promovida_lista_espera_id": promovida[0] if promovida else None})
    log_acao(logger, "cancelar_reserva", "reserva cancelada", reserva_id=reserva_id)
    return promovida


def cancelar_lista_espera(request, le_id):
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE lista_espera SET status = 'cancelada' WHERE id = %s AND status = 'aguardando'",
                    [le_id])
        if cur.rowcount != 1:
            raise ReservaRecusada("Entrada da lista de espera não está aguardando.")
        auditar(request, "cancelar_lista_espera", "lista_espera", le_id)


# ---------------------------------------------------------------------------
# Calendário
# ---------------------------------------------------------------------------
def ocupacao_do_mes(espaco, ano, mes):
    """{date: 'livre' | 'parcial' | 'lotado'} (+ 'fora' fora da janela de reserva)."""
    ultimo = monthrange(ano, mes)[1]
    ini, fim_mes = date(ano, mes, 1), date(ano, mes, ultimo)
    with connection.cursor() as cur:
        cur.execute("SELECT data, inicio, fim FROM reservas WHERE espaco_id = %s AND data BETWEEN %s AND %s "
                    "AND status IN ('pendente','confirmada') ORDER BY data, inicio",
                    [espaco.id, ini, fim_mes])
        por_dia = {}
        for d, i, f in cur.fetchall():
            por_dia.setdefault(d, []).append((i, f))
    abre = datetime.combine(ini, espaco.horario_abertura)
    fecha = datetime.combine(ini, espaco.horario_fechamento)
    agora = agora_local()
    limite = agora.date() + timedelta(days=espaco.antecedencia_max_dias)
    resultado = {}
    for dia_n in range(1, ultimo + 1):
        d = date(ano, mes, dia_n)
        ocupados = por_dia.get(d, [])
        if not ocupados:
            situacao = "livre"
        else:
            # maior intervalo livre ≥ 1 h → parcial; senão lotado
            cursor_t, maior = abre, timedelta(0)
            for i, f in ocupados:
                i_dt, f_dt = datetime.combine(ini, i), datetime.combine(ini, f)
                maior = max(maior, i_dt - cursor_t)
                cursor_t = max(cursor_t, f_dt)
            maior = max(maior, fecha - cursor_t)
            situacao = "parcial" if maior >= timedelta(hours=1) else "lotado"
        reservavel = (datetime.combine(d, espaco.horario_fechamento) - agora >=
                      timedelta(hours=espaco.antecedencia_min_horas)) and d <= limite
        resultado[d] = {"situacao": situacao, "reservas": len(ocupados), "reservavel": reservavel}
    return resultado
