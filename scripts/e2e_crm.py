#!/usr/bin/env python3
"""Smoke test ponta a ponta do CRM: UI do supervisor (cria token) + API REST + UI da atendente.

Uso: python3 scripts/e2e_crm.py http://localhost:8002 <telefone> <nome> <referencia_externa>
Só stdlib. Sai com código 1 na primeira falha.
"""
import http.cookiejar
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE, TEL, NOME, REF = sys.argv[1:5]
SENHA = "CondoFacil#2026"
jar = http.cookiejar.CookieJar()


class SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), SemRedirect)


def req(path, dados=None, headers=None, json_body=None, metodo=None):
    h = dict(headers or {})
    body = None
    if json_body is not None:
        body = json.dumps(json_body).encode()
        h["Content-Type"] = "application/json"
    elif dados is not None:
        body = urllib.parse.urlencode(dados, doseq=True).encode()
    r = urllib.request.Request(BASE + path, data=body, headers=h, method=metodo)
    try:
        resp = op.open(r)
        return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def campo(html, nome):
    m = re.search(rb'name="' + nome.encode() + rb'" value="([^"]+)"', html)
    assert m, f"campo {nome} não encontrado"
    return m.group(1).decode()


def ok(cond, msg):
    print(("  ok   " if cond else "  FALHA ") + msg)
    if not cond:
        sys.exit(1)


def login(usuario):
    jar.clear()
    _, _, html = req("/login")
    st, h, _ = req("/login", {"csrf_login": campo(html, "csrf_login"), "login": usuario, "senha": SENHA})
    ok(st in (302, 303), f"login {usuario} → {st}")


print("== supervisor cria token pela UI")
login("supervisor1")
_, _, html = req("/supervisor/tokens")
# Token com interacoes:escrever exige atendente responsável (quem "assina" as interações)
atendente = re.search(rb'<option value="([0-9a-f-]{36})"', html).group(1).decode()
st, _, html = req("/supervisor/tokens", {
    "csrf_token": campo(html, "csrf_token"), "nome": "e2e integração URA", "atendente_id": atendente,
    "escopos": ["moradores:ler", "interacoes:ler", "interacoes:escrever", "motivos:ler"], "validade_dias": "1"})
m = re.search(rb"cfk_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{20,}", html)
ok(st == 201 and bool(m), f"token criado ({st}) e exibido uma vez")
token = m.group().decode()
auth = {"Authorization": f"Bearer {token}"}

print("== API REST")
st, _, _ = req("/api/v1/motivos")
ok(st == 401, f"sem token → {st}")
st, _, corpo = req("/api/v1/motivos", headers=auth)
ok(st == 200 and len(json.loads(corpo)["itens"]) == 11, "GET /motivos → 11 motivos")
ddd, num = TEL[2:4], TEL[4:]
st, _, corpo = req("/api/v1/moradores?" + urllib.parse.urlencode({"telefone": f"({ddd}) {num[:5]}-{num[5:]}"}), headers=auth)
itens = json.loads(corpo)["itens"]
ok(st == 200 and any(i["nome"] == NOME for i in itens), f"GET /moradores?telefone → {[i['nome'] for i in itens]}")
morador = next(i for i in itens if i["nome"] == NOME)
st, _, corpo = req(f"/api/v1/moradores/{morador['id']}/interacoes", headers=auth)
hist = json.loads(corpo)
ok(st == 200, f"GET interações do morador (seed) → {st}, {len(hist.get('itens', []))} na 1ª página")

agora = datetime.now(timezone.utc)
nova = {"morador_id": morador["id"], "canal": "whatsapp", "contato_valor": TEL, "direcao": "entrada",
        "motivo_codigo": "SEGUNDA_VIA_BOLETO", "resultado": "resolvido",
        "resumo": "Morador pediu 2ª via do boleto vencido; enviada pelo WhatsApp.",
        "referencia_externa": REF,
        "iniciado_em": (agora - timedelta(minutes=4)).isoformat(), "finalizado_em": agora.isoformat()}
chave = {"Idempotency-Key": str(uuid.uuid4()), **auth}
st1, _, c1 = req("/api/v1/interacoes", headers=chave, json_body=nova)
st2, h2, c2 = req("/api/v1/interacoes", headers=chave, json_body=nova)
ok(st1 == 201, f"POST /interacoes → {st1} {json.loads(c1).get('protocolo')}")
ok(st2 == 201 and c1 == c2 and h2.get("Idempotent-Replayed") == "true", "replay com mesma Idempotency-Key → mesma resposta")
st, _, c = req("/api/v1/interacoes", headers=chave, json_body={**nova, "resumo": "outro corpo diferente aqui"})
ok(st == 422, f"mesma chave, corpo diferente → {st}")
st, _, c = req("/api/v1/interacoes", headers={"Idempotency-Key": str(uuid.uuid4()), **auth},
               json_body={**nova, "resultado": "encaminhado", "referencia_externa": None})
ok(st == 422, f"encaminhado sem referência → {st}")

print("== UI da atendente")
login("atendente1")
st, _, html = req("/?" + urllib.parse.urlencode({"telefone": TEL[2:]}))
ok(st == 200 and NOME.encode() in html, "página completa: busca por telefone mostra o morador")
st, h, html = req("/buscar?" + urllib.parse.urlencode({"telefone": TEL[2:]}), headers={"HX-Request": "true"})
ok(st == 200 and NOME.encode() in html and h.get("HX-Push-Url"), "HTMX: parcial com o morador e HX-Push-Url")
print("OK — todos os passos passaram")
print(json.loads(c1)["protocolo"])
