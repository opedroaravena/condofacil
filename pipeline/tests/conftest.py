import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import envelope

BRT = timezone(timedelta(hours=-3))
T0 = datetime(2026, 3, 2, 9, 0, tzinfo=BRT)


def snapshot_chamado(**kw):
    d = {"chamado_id": 101, "protocolo": "CH-2026-000101", "condominio_id": 7, "condominio_codigo": "CF007",
         "condominio_nome": "Residencial Ipê", "unidade_id": 70, "morador_id": 700, "categoria": "Hidráulica",
         "subcategoria": "Falta de água", "prioridade": "urgente", "status": "aberto",
         "canal_origem": "whatsapp", "prestador_id": None, "prazo_sla": "2026-03-02T13:00:00-03:00",
         "criado_em": "2026-03-02T09:00:00-03:00"}
    d.update(kw)
    return d


def evento(tipo, data, quando=T0, source="condoadmin", event_id=None):
    bruto = envelope.montar(event_id=event_id or str(uuid.uuid4()), source=source, event_type=tipo,
                            aggregate_id=str(data.get("chamado_id", "x")), ocorrido_em=quando,
                            payload_json=json.dumps(data), traceparent=None)
    return envelope.parse(bruto)


def transicao(de, para, quando, **kw):
    return evento("chamado.status_alterado",
                  snapshot_chamado(status=para, status_anterior=de, status_novo=para, usuario_id=1, **kw), quando)


@pytest.fixture
def db():
    """Banco analytics de teste (pipe_analytics). Pula se não houver Postgres."""
    psycopg = pytest.importorskip("psycopg")
    dsn = os.getenv("PIPELINE_TEST_ANALYTICS_DSN",
                    "postgresql://analytics_writer:dev@localhost:54329/pipe_analytics")
    try:
        conn = psycopg.connect(dsn, connect_timeout=3)
    except psycopg.OperationalError as e:
        pytest.skip(f"sem banco de teste: {e}")
    conn.execute("SET TIME ZONE 'America/Sao_Paulo'")
    # analytics_writer não tem TRUNCATE (mesmos privilégios de produção): DELETE basta
    for t in ("eventos_recebidos", "eventos_rejeitados", "dim_condominio", "fato_chamados",
              "fato_chamado_transicoes", "fato_segundas_vias", "fato_reservas", "fato_lista_espera",
              "fato_interacoes"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    yield conn
    conn.rollback()
    conn.close()
