"""Injeta mensagens de teste direto no Kafka: inválida (-> DLQ), fora de ordem e duplicada.
Uso: python tests/integration/injetar.py <bootstrap> <prefixo>"""
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone

from confluent_kafka import Producer

from pipeline import envelope

bs, prefixo = sys.argv[1], sys.argv[2]
p = Producer({"bootstrap.servers": bs, "enable.idempotence": True})
topico = prefixo + "condoadmin.chamados"
T = datetime(2026, 1, 5, 10, 0, tzinfo=timezone(timedelta(hours=-3)))   # "histórico"


def snap(status, **kw):
    d = {"chamado_id": 900, "protocolo": "CH-2026-000900", "condominio_id": 1, "condominio_codigo": "CF901",
         "condominio_nome": "Residencial Teste Pipeline", "unidade_id": None, "morador_id": None,
         "categoria": "Elevadores", "subcategoria": "Elevador parado", "prioridade": "urgente", "status": status,
         "canal_origem": "telefone", "prestador_id": 1, "prazo_sla": "2026-01-05T14:00:00-03:00",
         "criado_em": "2026-01-05T10:00:00-03:00"}
    d.update(kw)
    return d


def enviar(tipo, data, quando, eid=None):
    eid = eid or str(uuid.uuid4())
    v = envelope.montar(event_id=eid, source="condoadmin", event_type=tipo, aggregate_id="900", ocorrido_em=quando,
                        payload_json=json.dumps(data), traceparent=None)
    p.produce(topico, key=b"900", value=v, headers=envelope.headers(event_id=eid, event_type=tipo,
                                                                     source="condoadmin", traceparent=None))
    return eid


# 1) fora de ordem: em_execucao->resolvido (T+5h) chega ANTES de criado e de aberto->em_triagem
enviar("chamado.status_alterado", snap("resolvido", status_anterior="em_execucao", status_novo="resolvido"),
       T + timedelta(hours=5))
enviar("chamado.criado", snap("aberto", prestador_id=None), T)
eid = enviar("chamado.status_alterado", snap("em_triagem", status_anterior="aberto", status_novo="em_triagem"),
             T + timedelta(hours=1))
# 2) duplicata explícita (mesmo id, reentrega do relay)
enviar("chamado.status_alterado", snap("em_triagem", status_anterior="aberto", status_novo="em_triagem"),
       T + timedelta(hours=1), eid=eid)
# 3) inválidas -> DLQ
p.produce(topico, key=b"lixo", value=b"isto nao e json")
p.produce(topico, key=b"901", value=envelope.montar(
    event_id=str(uuid.uuid4()), source="condoadmin", event_type="chamado.criado", aggregate_id="901",
    ocorrido_em=T, payload_json=json.dumps({"chamado_id": 901}), traceparent=None))
print("pendentes:", p.flush(10))
