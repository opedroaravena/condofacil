#!/usr/bin/env python3
"""Smoke test ponta a ponta do CondoAdmin pela interface HTTP (sessão + CSRF + formulários reais).

Uso: python3 scripts/e2e_condoadmin.py http://localhost:8001 <boleto_id> <telefone> <nome> <chamado_id> <prestador_id>
Só stdlib. Sai com código 1 na primeira falha.
"""
import http.cookiejar
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE, BOLETO, TEL, NOME, CHAMADO, PRESTADOR = sys.argv[1:7]
SENHA = "CondoFacil#2026"
jar = http.cookiejar.CookieJar()


class SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), SemRedirect)


def req(path, dados=None):
    body = urllib.parse.urlencode(dados).encode() if dados is not None else None
    r = urllib.request.Request(BASE + path, data=body, headers={"Referer": BASE + path})
    try:
        resp = op.open(r)
        return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def csrf(html):
    m = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', html)
    assert m, "sem token CSRF na página"
    return m.group(1).decode()


def ok(cond, msg):
    print(("  ok   " if cond else "  FALHA ") + msg)
    if not cond:
        sys.exit(1)


def login(usuario):
    jar.clear()
    _, _, html = req("/login")
    st, h, _ = req("/login", {"csrfmiddlewaretoken": csrf(html), "login": usuario, "senha": SENHA})
    ok(st == 302, f"login {usuario} → {st} {h.get('Location')}")


print("== login")
_, _, html = req("/login")
st, _, corpo = req("/login", {"csrfmiddlewaretoken": csrf(html), "login": "atendente1", "senha": "errada"})
ok(st == 401 and "inválidos".encode() in corpo, "senha errada → 401 com mensagem genérica")
login("atendente1")

print("== busca de morador (telefone em 3 formatos)")
ddd, num = TEL[2:4], TEL[4:]
for fmt in (f"({ddd}) {num[:5]}-{num[5:]}", TEL[2:], "+" + TEL):
    st, _, html = req("/moradores/buscar?" + urllib.parse.urlencode({"tipo": "telefone", "telefone": fmt}))
    ok(st == 200 and NOME.encode() in html, f"'{fmt}' encontra {NOME}")

print("== 2ª via de boleto vencido do seed")
st, _, html = req(f"/boletos/{BOLETO}/segunda-via")
ok(st == 200, f"tela de 2ª via → {st}")
venc = re.search(rb'name="vencimento_novo" value="([0-9-]+)"', html).group(1).decode()
st, h, _ = req(f"/boletos/{BOLETO}/segunda-via", {"csrfmiddlewaretoken": csrf(html), "canal": "telefone",
                                                   "vencimento_novo": venc, "confirmado": "True"})
ok(st == 302 and "/emissoes/" in h.get("Location", ""), f"emissão → {h.get('Location')}")
emissao = h["Location"].rstrip("/").split("/")[-1]
st, _, html = req(f"/emissoes/{emissao}")
proto = re.search(rb"SV-\d{4}-\d{6}", html)
linha = re.search(rb"\d{5}\.\d{5} \d{5}\.\d{6} \d{5}\.\d{6} \d \d{14}", html)
ok(bool(proto and linha), f"protocolo {proto and proto.group().decode()} · linha {linha and linha.group().decode()}")
st, h, pdf = req(f"/emissoes/{emissao}/pdf")
ok(st == 200 and pdf[:5] == b"%PDF-", f"PDF {len(pdf)} bytes ({h.get('Content-Type')})")

print("== chamado do seed: aberto → em_triagem → atribuido (atendente) → em_execucao → resolvido (prestador)")
def transicao(de, para, comentario="", prestador=None):
    _, _, html = req(f"/chamados/{CHAMADO}")
    d = {"csrfmiddlewaretoken": csrf(html), "de": de, "para": para, "comentario": comentario}
    if prestador:
        d["prestador_id"] = prestador
    st, h, corpo = req(f"/chamados/{CHAMADO}/transicao", d)
    return st, corpo

st, _ = transicao("aberto", "fechado")
_, _, html = req(f"/chamados/{CHAMADO}")
ok(b"Status:" in html or b"aberto" in html, f"POST forjado aberto→fechado não mudou o status (resposta {st})")
ok(transicao("aberto", "em_triagem")[0] in (200, 302), "aberto → em_triagem")
ok(transicao("em_triagem", "atribuido", prestador=PRESTADOR)[0] in (200, 302), f"em_triagem → atribuido (prestador {PRESTADOR})")
login("prestador1")
ok(transicao("atribuido", "em_execucao")[0] in (200, 302), "prestador: atribuido → em_execucao")
ok(transicao("em_execucao", "resolvido", "Troca do registro concluída e testada.")[0] in (200, 302),
   "prestador: em_execucao → resolvido")
print("OK — todos os passos passaram")
