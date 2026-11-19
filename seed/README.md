# Seed de dados sintéticos

Gerador **idempotente**: semente fixa (`--seed 42`), chaves naturais (`codigo`, `cpf`, `nosso_numero`, `protocolo`) e `ON CONFLICT DO NOTHING`. Rodar duas vezes gera exatamente o mesmo banco.

## Volumes e distribuições

| Entidade | Volume | Realismo |
|---|---|---|
| Condomínios | 40 | 70% em SP capital e Grande SP, o resto em Campinas, Santos, RJ e BH. CNPJ com DV válido, CEP coerente com o bairro |
| Unidades | ~3.000 | De 24 a 200 por condomínio, com blocos A–D. Fração ideal proporcional à área (45–180 m²) |
| Moradores | ~4.500 | Nomes do IBGE (frequência real de nomes e sobrenomes), CPF com DV válido, celular `55 + DDD da cidade + 9XXXX-XXXX`. 70% proprietários, 25% inquilinos, o resto dependentes |
| Boletos | 12 × ~3.000 = ~36.000 | Taxa = fração × orçamento do condomínio (R$ 380–1.900), 10% de fundo de reserva, água individual em parte dos condomínios. ~91% pagos em dia, ~5% pagos com atraso, ~4% inadimplência crônica (unidades fixas). Pico de atraso em janeiro (IPTU/IPVA) |
| Chamados | ~6.000 | Hidráulica e elétrica ≈ 40%. Estados: ~75% fechados, ~8% resolvidos, ~10% em andamento, ~7% cancelados. Tempo de resolução log-normal por prioridade, com "encalhes" (orçamento, peça, assembleia) mais raros e curtos quanto mais urgente: mediana de 1 h (urgente) a 1 dia (baixa), média de 11 h a 37 dias. ~16% dos resolvidos fora do SLA (9% urgente, 26% baixa) |
| Reservas | ~1.500 | Concentradas em sextas e sábados e em dezembro. ~10% canceladas, com lista de espera nos espaços concorridos |
| Interações CRM | ~20.000 | Motivos: 2ª via 32%, status de chamado 15%, abrir chamado 13%, dúvida de cobrança 10%, reserva 9%, cadastro 6%, cancelar reserva 4%, acordo 4%, informações 5%, outros 2%. WhatsApp 62%, telefone 33%, e-mail 5%. Picos perto do vencimento e na segunda-feira de manhã. ~3% de números não identificados |

## Usuários de teste

| Login | Perfil | Sistema |
|---|---|---|
| `atendente1` … `atendente8` | atendente | CondoAdmin + CRM |
| `gestor1` … `gestor4` | gestor (10 condomínios cada, TOTP) | CondoAdmin |
| `prestador1` … `prestador6` | prestador (uma empresa cada) | CondoAdmin |
| `supervisor1` | supervisor | CRM |

As senhas são geradas na primeira execução e impressas uma única vez (ficam em `seed/.credenciais`, modo 600). Em dev, `SEED_SENHA_PADRAO` define uma senha comum. Nada de `123456`.

## Status


Implementado. `python -m seed [--seed 42] [--data-referencia AAAA-MM-DD] [--reset]` e `python -m seed.backfill [--desde AAAA-MM-DD]`
(na EC2: `make seed` / `make backfill`). Carga completa em ~4 s; backfill de ~63 mil eventos em ~2 s.
