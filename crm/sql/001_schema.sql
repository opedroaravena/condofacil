-- =============================================================================
-- CRM de Atendimento — schema (banco: crm)
--
-- Sistema mais novo, com modelo próprio. O cadastro de moradores aqui é uma
-- CÓPIA parcial do CondoAdmin (ref_condoadmin), mantida pelo consumo do tópico
-- condoadmin.moradores. Contatos de números desconhecidos existem só no CRM.
-- Divergências entre os dois cadastros são esperadas (e realistas).
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE moradores (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    ref_condoadmin     integer UNIQUE,              -- moradores.id no CondoAdmin
    nome               varchar(120) NOT NULL,
    cpf                char(11) UNIQUE CHECK (cpf ~ '^[0-9]{11}$'),
    email              citext,
    -- Desnormalizado para a tela do atendente ("CF012 · Bloco B 304")
    unidades_resumo    jsonb NOT NULL DEFAULT '[]',
    sincronizado_em    timestamptz,
    criado_em          timestamptz NOT NULL DEFAULT now(),
    atualizado_em      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_crm_moradores_nome ON moradores (lower(nome) text_pattern_ops);

CREATE TABLE canais_contato (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    morador_id  uuid NOT NULL REFERENCES moradores(id) ON DELETE CASCADE,
    tipo        varchar(10) NOT NULL CHECK (tipo IN ('telefone','whatsapp','email')),
    valor       varchar(120) NOT NULL,   -- telefone em E.164 sem '+', ou e-mail minúsculo
    principal   boolean NOT NULL DEFAULT false,
    verificado  boolean NOT NULL DEFAULT false,
    origem      varchar(12) NOT NULL DEFAULT 'condoadmin' CHECK (origem IN ('condoadmin','atendimento')),
    criado_em   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tipo, valor, morador_id),
    CHECK (tipo = 'email' OR valor ~ '^55[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})$')
);
-- Busca principal da API: GET /moradores?telefone=...
CREATE INDEX ix_canais_valor ON canais_contato (valor);

CREATE TABLE motivos_contato (
    id         serial PRIMARY KEY,
    codigo     varchar(40) NOT NULL UNIQUE CHECK (codigo ~ '^[A-Z0-9_]+$'),
    descricao  varchar(100) NOT NULL,
    grupo      varchar(30) NOT NULL,   -- financeiro, manutencao, reservas, cadastro, outros
    ativo      boolean NOT NULL DEFAULT true,
    ordem      smallint NOT NULL DEFAULT 100
);

CREATE TABLE atendentes (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    login              citext NOT NULL UNIQUE CHECK (login ~ '^[a-z0-9._]{3,30}$'),
    nome               varchar(120) NOT NULL,
    email              citext NOT NULL UNIQUE,
    senha_hash         text NOT NULL,                -- argon2id (argon2-cffi)
    papel              varchar(12) NOT NULL DEFAULT 'atendente' CHECK (papel IN ('atendente','supervisor')),
    ativo              boolean NOT NULL DEFAULT true,
    tentativas_falhas  smallint NOT NULL DEFAULT 0,
    bloqueado_ate      timestamptz,
    criado_em          timestamptz NOT NULL DEFAULT now()
);

-- Sessões da interface web (cookie guarda só o token; aqui fica o hash)
CREATE TABLE sessoes_web (
    token_hash    char(64) PRIMARY KEY,                 -- sha256 hex
    atendente_id  uuid NOT NULL REFERENCES atendentes(id) ON DELETE CASCADE,
    csrf_token    char(43) NOT NULL,
    ip            inet,
    user_agent    varchar(200),
    criado_em     timestamptz NOT NULL DEFAULT now(),
    expira_em     timestamptz NOT NULL,
    revogada_em   timestamptz
);
CREATE INDEX ix_sessoes_atendente ON sessoes_web (atendente_id);

-- Tokens da API REST: "cfk_<prefixo 8>_<segredo 32>"; guarda-se só o sha256
CREATE TABLE api_tokens (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nome            varchar(80) NOT NULL,            -- "integração URA", "bot WhatsApp"
    prefixo         char(8) NOT NULL UNIQUE,
    token_hash      char(64) NOT NULL UNIQUE,
    escopos         text[] NOT NULL CHECK (escopos <@ ARRAY['moradores:ler','interacoes:ler','interacoes:escrever','motivos:ler']),
    atendente_id    uuid REFERENCES atendentes(id),  -- quem "assina" interações criadas pelo token
    criado_em       timestamptz NOT NULL DEFAULT now(),
    expira_em       timestamptz,
    revogado_em     timestamptz,
    ultimo_uso_em   timestamptz
);

CREATE TABLE protocolo_sequencias (
    prefixo varchar(4) NOT NULL, ano smallint NOT NULL, ultimo integer NOT NULL DEFAULT 0,
    PRIMARY KEY (prefixo, ano)
);
CREATE OR REPLACE FUNCTION gerar_protocolo(p_prefixo text, p_em timestamptz DEFAULT now())
RETURNS text LANGUAGE plpgsql AS $$
DECLARE v_ano smallint := extract(year FROM p_em AT TIME ZONE 'America/Sao_Paulo'); v_n integer;
BEGIN
    INSERT INTO protocolo_sequencias VALUES (p_prefixo, v_ano, 1)
    ON CONFLICT (prefixo, ano) DO UPDATE SET ultimo = protocolo_sequencias.ultimo + 1
    RETURNING ultimo INTO v_n;
    RETURN format('%s-%s-%s', p_prefixo, v_ano, lpad(v_n::text, 7, '0'));
END $$;

CREATE TABLE interacoes (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    protocolo            varchar(20) NOT NULL UNIQUE,          -- AT-2026-0001234
    morador_id           uuid REFERENCES moradores(id),         -- NULL = contato não identificado
    canal                varchar(10) NOT NULL CHECK (canal IN ('telefone','whatsapp','email')),
    contato_valor        varchar(120) NOT NULL,                 -- número/e-mail de onde veio
    direcao              varchar(7) NOT NULL DEFAULT 'entrada' CHECK (direcao IN ('entrada','saida')),
    motivo_id            integer NOT NULL REFERENCES motivos_contato(id),
    resumo               text NOT NULL CHECK (length(trim(resumo)) >= 10),
    atendente_id         uuid NOT NULL REFERENCES atendentes(id),
    resultado            varchar(12) NOT NULL
                         CHECK (resultado IN ('resolvido','encaminhado','pendente','sem_retorno','abandonado')),
    -- Protocolo gerado no CondoAdmin (CH-..., RS-..., SV-...) quando houve ação lá
    referencia_externa   varchar(20) CHECK (referencia_externa ~ '^(CH|RS|SV)-[0-9]{4}-[0-9]{6}$'),
    iniciado_em          timestamptz NOT NULL,
    finalizado_em        timestamptz NOT NULL,
    duracao_seg          integer GENERATED ALWAYS AS (extract(epoch FROM finalizado_em - iniciado_em)::int) STORED,
    origem               varchar(10) NOT NULL DEFAULT 'web' CHECK (origem IN ('web','api','importacao')),
    criado_em            timestamptz NOT NULL DEFAULT now(),
    CHECK (finalizado_em >= iniciado_em),
    CHECK (resultado <> 'encaminhado' OR referencia_externa IS NOT NULL)
);
CREATE INDEX ix_interacoes_morador ON interacoes (morador_id, iniciado_em DESC);
CREATE INDEX ix_interacoes_iniciado ON interacoes (iniciado_em DESC);
CREATE INDEX ix_interacoes_atendente ON interacoes (atendente_id, iniciado_em DESC);

-- Idempotência de escrita via API (header Idempotency-Key)
CREATE TABLE idempotencia (
    chave         varchar(80) NOT NULL,
    token_id      uuid NOT NULL REFERENCES api_tokens(id),
    resposta      jsonb NOT NULL,
    status_http   smallint NOT NULL,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (token_id, chave)
);

-- Outbox: aqui a PRÓPRIA aplicação grava o evento na transação (sistema novo)
CREATE TABLE outbox (
    id              bigserial PRIMARY KEY,
    event_id        uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    topic           varchar(60) NOT NULL,
    aggregate_type  varchar(30) NOT NULL,
    aggregate_id    text NOT NULL,
    event_type      varchar(60) NOT NULL,
    payload         jsonb NOT NULL,
    ocorrido_em     timestamptz NOT NULL DEFAULT now(),
    publicado_em    timestamptz,
    tentativas      smallint NOT NULL DEFAULT 0,
    ultimo_erro     text
);
CREATE INDEX ix_outbox_pendentes ON outbox (id) WHERE publicado_em IS NULL;
CREATE OR REPLACE FUNCTION trg_outbox_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM pg_notify('outbox', NEW.id::text); RETURN NULL; END $$;
CREATE TRIGGER outbox_notify AFTER INSERT ON outbox FOR EACH ROW EXECUTE FUNCTION trg_outbox_notify();

INSERT INTO motivos_contato (codigo, descricao, grupo, ordem) VALUES
    ('SEGUNDA_VIA_BOLETO',   'Segunda via de boleto',              'financeiro', 10),
    ('DUVIDA_COBRANCA',      'Dúvida sobre valor / cobrança',      'financeiro', 20),
    ('ACORDO_INADIMPLENCIA', 'Negociação de débito / acordo',      'financeiro', 30),
    ('ABRIR_CHAMADO',        'Abrir chamado de manutenção',        'manutencao', 40),
    ('STATUS_CHAMADO',       'Consultar status de chamado',        'manutencao', 50),
    ('RECLAMACAO_CHAMADO',   'Reclamação sobre chamado/prestador', 'manutencao', 60),
    ('RESERVA_ESPACO',       'Reservar espaço comum',              'reservas',   70),
    ('CANCELAR_RESERVA',     'Cancelar / alterar reserva',         'reservas',   80),
    ('ATUALIZAR_CADASTRO',   'Atualização cadastral',              'cadastro',   90),
    ('INFORMACOES_GERAIS',   'Informações gerais / regulamento',   'outros',    100),
    ('OUTROS',               'Outros',                             'outros',    999)
ON CONFLICT (codigo) DO NOTHING;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_relay') THEN
        GRANT SELECT ON outbox TO outbox_relay;
        GRANT UPDATE (publicado_em, tentativas, ultimo_erro) ON outbox TO outbox_relay;
    END IF;
END $$;
