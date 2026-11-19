-- Uma interação registrada no CRM, com o evento gravado na outbox na mesma transação (como a app faz)
\set ON_ERROR_STOP 1
BEGIN;
INSERT INTO atendentes (id, login, nome, email, senha_hash) VALUES ('a0000000-0000-4000-8000-000000000001', 'ana.souza', 'Ana Souza', 'ana@x.com', 'x');
INSERT INTO interacoes (id, protocolo, canal, contato_valor, motivo_id, resumo, atendente_id, resultado, referencia_externa, iniciado_em, finalizado_em, origem)
SELECT 'b0000000-0000-4000-8000-000000000001', gerar_protocolo('AT'), 'whatsapp', '5511987654321', id,
       'Pediu segunda via do boleto de outubro', 'a0000000-0000-4000-8000-000000000001', 'resolvido',
       'SV-2026-000001', now() - interval '312 seconds', now(), 'web'
FROM motivos_contato WHERE codigo='SEGUNDA_VIA_BOLETO';
INSERT INTO outbox (topic, aggregate_type, aggregate_id, event_type, payload, ocorrido_em)
SELECT 'crm.interacoes', 'interacao', i.id::text, 'interacao.registrada', jsonb_build_object(
  'interacao_id', i.id, 'protocolo', i.protocolo, 'morador_id', i.morador_id, 'morador_ref_condoadmin', 1,
  'condominio_codigo', 'CF901', 'canal', i.canal, 'direcao', i.direcao, 'motivo_codigo', m.codigo,
  'motivo_grupo', m.grupo, 'resultado', i.resultado, 'atendente_id', a.id, 'atendente_nome', a.nome,
  'referencia_externa', i.referencia_externa, 'iniciado_em', i.iniciado_em, 'finalizado_em', i.finalizado_em,
  'duracao_seg', i.duracao_seg, 'origem', i.origem,
  'traceparent', '00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01'), i.finalizado_em
FROM interacoes i JOIN motivos_contato m ON m.id = i.motivo_id JOIN atendentes a ON a.id = i.atendente_id;
COMMIT;
