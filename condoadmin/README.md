# CondoAdmin (legado de operações)

ERP interno da administradora, "construído em 2014". É server-side rendered, **sem API pública**, e toda operação passa por telas e formulários.

## Decisões

- **Django 5 + templates.** Sessão em banco, CSRF, Argon2, `forms` com validação no servidor. O visual é deliberadamente datado: tabelas, botões cinza, `<select>` que recarrega a página.
- **Schema SQL-first** (`sql/`). Os models do Django usam `managed = False`. As regras críticas vivem no banco e valem para qualquer cliente:
  - domínios `cpf`, `cnpj`, `telefone_br`, `cep` e `uf`, com validação de DV;
  - protocolos sem buracos (`gerar_protocolo`) para chamados (`CH-`), reservas (`RS-`) e 2ª via (`SV-`);
  - máquina de estados de chamado como dado (`chamado_transicoes`), validada por trigger, inclusive o perfil via `SET LOCAL condoadmin.perfil`;
  - `EXCLUDE USING gist` contra overbooking de espaço comum.
- **Eventos sem tocar no código.** `002_outbox.sql` é obra da área de operações: triggers gravam na `outbox` na mesma transação. A aplicação nem sabe que o Kafka existe.
- **Chatices intencionais, porque é legado:** a confirmação em modal, a mensagem genérica "Verifique os campos destacados", a unidade obrigatória só em algumas subcategorias, a paginação de 20 itens e a sessão que expira em 30 minutos.

## Perfis

| Perfil | Pode |
|---|---|
| atendente | buscar morador, emitir 2ª via, abrir/triar chamado, reservar |
| gestor | tudo do atendente para a sua carteira, atribuir prestador, relatório mensal. **TOTP obrigatório** |
| prestador | ver e mover só os chamados atribuídos à sua empresa |

## Status

Etapas 1–4 implementadas (Django 5.2, sem `django.contrib.auth`/contenttypes: autenticação
própria sobre `usuarios`, sessão em banco via `sql/004_django_sessao.sql`).

```bash
uv venv --python 3.12 .venv && VIRTUAL_ENV=.venv uv pip install -e '.[dev]'
DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib .venv/bin/pytest      # cria/derruba test_ca_pytest_<pid>
scripts/criar_banco_teste.sh test_ca_demo                          # banco de teste com o schema
DATABASE_URL=postgres://condoadmin_app:dev@localhost:54329/test_ca_demo SECRET_KEY=x \
  TOTP_ENCRYPTION_KEY=<fernet> OTEL_SDK_DISABLED=true .venv/bin/python scripts/popular_demo.py
```

Notas de implementação:

- `sql/005_totp_secret_fernet.sql` alarga `usuarios.totp_secret` (um token Fernet tem 140
  caracteres; não cabe em `varchar(64)`).
- Senhas: `contas.hashers.Argon2CondoFacilHasher` (m=19456, t=2, p=1); hashes antigos são
  refeitos no login.
- 2ª via: campo livre Itaú carteira 109 (`financeiro/febraban.py`); linha digitável e código de
  barras da 2ª via são recalculados de forma determinística (não há colunas para eles em
  `boleto_emissoes`). Novo vencimento sugerido: hoje + 3 dias, no próximo dia útil (sem feriados).
- PDF: WeasyPrint num processo descartável (`condoadmin/pdf_worker.py`), um por container, para
  o worker não reter ~80 MB. `PDF_EM_SUBPROCESSO=false` volta ao import preguiçoso no worker.
