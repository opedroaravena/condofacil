-- Simula o backfill da etapa 6: 12 mil chamados históricos x 5 eventos = 60 mil linhas na
-- outbox, com ocorrido_em no passado, numa única transação (60 mil NOTIFY de uma vez).
\set ON_ERROR_STOP 1
BEGIN;
WITH ch AS (
  SELECT 100000 + g AS id, now() - (random() * interval '365 days') AS t0,
         (ARRAY['Hidráulica','Elétrica','Elevadores','Portaria e acesso'])[1 + g % 4] AS cat,
         (ARRAY['baixa','media','alta','urgente'])[1 + g % 4] AS prio
  FROM generate_series(1, 12000) g
), ev AS (
  SELECT ch.*, s.n, s.de, s.para, ch.t0 + s.n * interval '3 hours' AS quando
  FROM ch CROSS JOIN (VALUES (0, NULL, 'aberto'), (1, 'aberto', 'em_triagem'), (2, 'em_triagem', 'atribuido'),
                             (3, 'atribuido', 'em_execucao'), (4, 'em_execucao', 'resolvido')) AS s(n, de, para)
)
INSERT INTO outbox (topic, aggregate_type, aggregate_id, event_type, payload, ocorrido_em)
SELECT 'condoadmin.chamados', 'chamado', id::text,
       CASE WHEN n = 0 THEN 'chamado.criado' ELSE 'chamado.status_alterado' END,
       jsonb_build_object('chamado_id', id, 'protocolo', 'CH-2025-' || lpad(id::text, 6, '0'),
           'condominio_id', 1 + id % 40, 'condominio_codigo', 'CF' || lpad((1 + id % 40)::text, 3, '0'),
           'condominio_nome', 'Condomínio ' || (1 + id % 40), 'unidade_id', NULL, 'morador_id', NULL,
           'categoria', cat, 'subcategoria', cat || ' geral', 'prioridade', prio, 'status', para,
           'canal_origem', 'telefone', 'prestador_id', CASE WHEN n >= 2 THEN 1 END,
           'prazo_sla', t0 + interval '24 hours', 'criado_em', t0)
       || CASE WHEN n > 0 THEN jsonb_build_object('status_anterior', de, 'status_novo', para, 'usuario_id', 1)
               ELSE '{}'::jsonb END,
       quando
FROM ev ORDER BY id, n;
COMMIT;
