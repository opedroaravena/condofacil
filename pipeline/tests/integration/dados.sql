-- Dados mínimos em pipe_condoadmin; cada transição numa transação própria (como a app),
-- para as triggers gerarem chamado.criado + um status_alterado por transição.
\set ON_ERROR_STOP 1
INSERT INTO condominios (codigo, nome, cnpj, logradouro, numero, bairro, cidade, uf, cep, agencia, conta)
VALUES ('CF901', 'Residencial Teste Pipeline', '11222333000181', 'Rua A', '10', 'Centro', 'São Paulo', 'SP', '01001000', '0001', '12345-6');
INSERT INTO unidades (condominio_id, numero, area_m2, fracao_ideal) SELECT id, '101', 70, 0.01 FROM condominios WHERE codigo='CF901';
INSERT INTO moradores (nome, cpf) VALUES ('Maria Teste da Silva', '52998224725');
INSERT INTO usuarios (login, nome, email, senha_hash, perfil) VALUES ('gestor.teste', 'Gestor Teste', 'g@t.com', 'x', 'gestor');
INSERT INTO prestadores (razao_social, cnpj, telefone) VALUES ('Hidro Ltda', '11444777000161', '5511987654321');
INSERT INTO usuarios (login, nome, email, senha_hash, perfil, prestador_id) SELECT 'prest.teste', 'Prestador', 'p@t.com', 'x', 'prestador', id FROM prestadores;

-- Chamado 1: ciclo completo com reabertura
INSERT INTO chamados (condominio_id, unidade_id, morador_id, subcategoria_id, descricao, prioridade, canal_origem, aberto_por)
SELECT c.id, u.id, m.id, s.id, 'Falta de água no bloco inteiro desde cedo', 'urgente', 'whatsapp', us.id
FROM condominios c, unidades u, moradores m, subcategorias_chamado s, usuarios us
WHERE c.codigo='CF901' AND s.nome='Falta de água' AND us.login='gestor.teste';
BEGIN; SET LOCAL condoadmin.perfil='gestor'; SET LOCAL condoadmin.usuario_id='1'; UPDATE chamados SET status='em_triagem' WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='gestor'; UPDATE chamados SET status='atribuido', prestador_id=1 WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='prestador'; UPDATE chamados SET status='em_execucao' WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='prestador'; UPDATE chamados SET status='resolvido' WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='gestor'; UPDATE chamados SET status='em_execucao' WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='prestador'; UPDATE chamados SET status='resolvido' WHERE id=1; COMMIT;
BEGIN; SET LOCAL condoadmin.perfil='gestor'; UPDATE chamados SET status='fechado' WHERE id=1; COMMIT;
-- Chamado 2: aberto e cancelado; chamado 3: fica aberto (prazo vencido no passado)
INSERT INTO chamados (condominio_id, subcategoria_id, descricao, prioridade, canal_origem, aberto_por)
SELECT c.id, s.id, 'Lâmpada queimada no hall de entrada principal', 'baixa', 'telefone', 1
FROM condominios c, subcategorias_chamado s WHERE c.codigo='CF901' AND s.nome='Lâmpada queimada em área comum';
BEGIN; SET LOCAL condoadmin.perfil='gestor'; UPDATE chamados SET status='cancelado' WHERE id=2; COMMIT;
INSERT INTO chamados (condominio_id, subcategoria_id, descricao, prioridade, canal_origem, aberto_por, criado_em)
SELECT c.id, s.id, 'Elevador social parado no térreo desde ontem', 'urgente', 'telefone', 1, now() - interval '2 days'
FROM condominios c, subcategorias_chamado s WHERE c.codigo='CF901' AND s.nome='Elevador parado';

-- Boleto + 2ª via
INSERT INTO boletos (unidade_id, competencia, vencimento, valor_original, nosso_numero, linha_digitavel, codigo_barras)
VALUES (1, '2026-10-01', '2026-10-10', 850.10, 'NN1', 'LD1', lpad('1', 44, '0'));
INSERT INTO boleto_emissoes (protocolo, boleto_id, usuario_id, canal, vencimento_novo, valor_atualizado, multa, juros, dias_atraso, link_expira_em)
VALUES ('SV-2026-000001', 1, 1, 'whatsapp', '2026-11-25', 893.57, 17.00, 26.47, 40, now() + interval '72 hours');

-- Reserva + lista de espera + cancelamento + promoção
INSERT INTO espacos_comuns (condominio_id, nome, capacidade) SELECT id, 'Salão de festas', 80 FROM condominios WHERE codigo='CF901';
INSERT INTO reservas (espaco_id, unidade_id, morador_id, data, inicio, fim, criado_por) VALUES (1, 1, 1, '2026-12-20', '12:00', '18:00', 1);
INSERT INTO lista_espera (espaco_id, unidade_id, morador_id, data, inicio, fim, criado_por) VALUES (1, 1, 1, '2026-12-20', '12:00', '18:00', 1);
UPDATE reservas SET status='cancelada', cancelado_em=now(), motivo_cancelamento='viagem' WHERE id=1;
INSERT INTO reservas (espaco_id, unidade_id, morador_id, data, inicio, fim, criado_por) VALUES (1, 1, 1, '2026-12-20', '12:00', '18:00', 1);
UPDATE lista_espera SET status='promovida', reserva_id=2 WHERE id=1;
