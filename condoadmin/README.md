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

Até agora só existe o schema (`sql/`). O código entra nas etapas 1–4 de [docs/plano.md](../docs/plano.md).
