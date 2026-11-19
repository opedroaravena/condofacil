-- Dados de referência (não sintéticos: são o catálogo de categorias da administradora)
INSERT INTO categorias_chamado (nome) VALUES
    ('Hidráulica'), ('Elétrica'), ('Elevadores'), ('Portaria e acesso'),
    ('Limpeza e conservação'), ('Áreas comuns'), ('Segurança'), ('Jardinagem'),
    ('Infiltração e estrutura'), ('Barulho e convivência')
ON CONFLICT (nome) DO NOTHING;

INSERT INTO subcategorias_chamado (categoria_id, nome, sla_horas, prioridade_padrao, exige_unidade)
SELECT c.id, s.nome, s.sla, s.prio, s.exige_unidade
FROM (VALUES
    ('Hidráulica', 'Vazamento em área comum',            24, 'alta',    false),
    ('Hidráulica', 'Vazamento vindo de outra unidade',   48, 'alta',    true),
    ('Hidráulica', 'Falta de água',                       4, 'urgente', false),
    ('Hidráulica', 'Entupimento de coluna',              24, 'alta',    true),
    ('Hidráulica', 'Bomba d''água com defeito',           8, 'urgente', false),
    ('Elétrica',   'Lâmpada queimada em área comum',     72, 'baixa',   false),
    ('Elétrica',   'Queda de energia parcial',            8, 'alta',    false),
    ('Elétrica',   'Quadro de medição / disjuntor geral', 24, 'alta',   true),
    ('Elétrica',   'Interfone sem funcionar',            72, 'media',   true),
    ('Elevadores', 'Elevador parado',                     4, 'urgente', false),
    ('Elevadores', 'Ruído ou trepidação',                48, 'media',   false),
    ('Elevadores', 'Pessoa presa no elevador',            1, 'urgente', false),
    ('Portaria e acesso', 'Portão da garagem com defeito', 8, 'alta',   false),
    ('Portaria e acesso', 'Cadastro de tag / controle',   72, 'baixa',  true),
    ('Portaria e acesso', 'Câmera / CFTV sem imagem',     48, 'media',  false),
    ('Limpeza e conservação', 'Limpeza fora do padrão',   72, 'baixa',  false),
    ('Limpeza e conservação', 'Coleta de lixo / entulho', 48, 'media',  false),
    ('Limpeza e conservação', 'Dedetização',             168, 'baixa',  false),
    ('Áreas comuns', 'Equipamento da academia quebrado', 120, 'baixa',  false),
    ('Áreas comuns', 'Piscina (limpeza / tratamento)',    48, 'media',  false),
    ('Áreas comuns', 'Mobiliário danificado',            120, 'baixa',  false),
    ('Segurança',  'Ocorrência de segurança',              4, 'urgente', false),
    ('Segurança',  'Extintor vencido / sinalização',     168, 'media',  false),
    ('Jardinagem', 'Poda de árvore',                     168, 'baixa',  false),
    ('Jardinagem', 'Irrigação com defeito',              120, 'baixa',  false),
    ('Infiltração e estrutura', 'Infiltração em fachada', 168, 'media', true),
    ('Infiltração e estrutura', 'Rachadura / trinca',      72, 'alta',  false),
    ('Infiltração e estrutura', 'Infiltração na garagem', 120, 'media', false),
    ('Barulho e convivência', 'Barulho fora de horário',   24, 'media', true),
    ('Barulho e convivência', 'Animal de estimação',       72, 'baixa', true),
    ('Barulho e convivência', 'Uso indevido de vaga',      48, 'media', true)
) AS s(cat, nome, sla, prio, exige_unidade)
JOIN categorias_chamado c ON c.nome = s.cat
ON CONFLICT (categoria_id, nome) DO NOTHING;
