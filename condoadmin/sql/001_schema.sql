-- =============================================================================
-- CondoAdmin — schema principal (banco: condoadmin)
--
-- Fonte da verdade do modelo. O Django usa models com managed=False apontando
-- para estas tabelas; quem evolui o schema são os arquivos NNN_*.sql aplicados
-- por scripts/migrate.sh. (Exceção: tabelas internas do Django, como
-- django_session, ficam com as migrations do próprio Django.)
--
-- Os eventos de domínio NÃO são publicados pelo código da aplicação: a área de
-- operações adicionou triggers que gravam na tabela `outbox` (002_outbox.sql),
-- sem mexer no código legado. Um relay lê a outbox e publica no Kafka.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS btree_gist;   -- EXCLUDE com '=' em inteiros (reservas)

-- -----------------------------------------------------------------------------
-- Validações brasileiras
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION cpf_valido(c text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE s int; dv int; i int;
BEGIN
    IF c !~ '^[0-9]{11}$' OR c ~ '^(.)\1{10}$' THEN RETURN false; END IF;
    s := 0;
    FOR i IN 1..9 LOOP s := s + substr(c, i, 1)::int * (11 - i); END LOOP;
    dv := (s * 10) % 11; IF dv = 10 THEN dv := 0; END IF;
    IF dv <> substr(c, 10, 1)::int THEN RETURN false; END IF;
    s := 0;
    FOR i IN 1..10 LOOP s := s + substr(c, i, 1)::int * (12 - i); END LOOP;
    dv := (s * 10) % 11; IF dv = 10 THEN dv := 0; END IF;
    RETURN dv = substr(c, 11, 1)::int;
END $$;

CREATE OR REPLACE FUNCTION cnpj_valido(c text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    p1 int[] := ARRAY[5,4,3,2,9,8,7,6,5,4,3,2];
    p2 int[] := ARRAY[6,5,4,3,2,9,8,7,6,5,4,3,2];
    s int; r int; i int;
BEGIN
    IF c !~ '^[0-9]{14}$' OR c ~ '^(.)\1{13}$' THEN RETURN false; END IF;
    s := 0;
    FOR i IN 1..12 LOOP s := s + substr(c, i, 1)::int * p1[i]; END LOOP;
    r := s % 11; r := CASE WHEN r < 2 THEN 0 ELSE 11 - r END;
    IF r <> substr(c, 13, 1)::int THEN RETURN false; END IF;
    s := 0;
    FOR i IN 1..13 LOOP s := s + substr(c, i, 1)::int * p2[i]; END LOOP;
    r := s % 11; r := CASE WHEN r < 2 THEN 0 ELSE 11 - r END;
    RETURN r = substr(c, 14, 1)::int;
END $$;

CREATE DOMAIN cpf  AS char(11) CHECK (cpf_valido(VALUE));
CREATE DOMAIN cnpj AS char(14) CHECK (cnpj_valido(VALUE));
CREATE DOMAIN cep  AS char(8)  CHECK (VALUE ~ '^[0-9]{8}$');
-- Telefone em E.164 sem '+': 55 + DDD (sem zero) + 9 dígitos (celular) ou 8 (fixo, 2-5)
CREATE DOMAIN telefone_br AS varchar(13)
    CHECK (VALUE ~ '^55[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})$');
CREATE DOMAIN uf AS char(2) CHECK (VALUE IN (
    'AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB',
    'PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'));

-- -----------------------------------------------------------------------------
-- Protocolos (CH-2026-000123, RS-2026-000045, SV-2026-000999)
-- Sequência por prefixo+ano com lock de linha: sem buracos visíveis ao morador.
-- -----------------------------------------------------------------------------
CREATE TABLE protocolo_sequencias (
    prefixo varchar(4) NOT NULL,
    ano     smallint   NOT NULL,
    ultimo  integer    NOT NULL DEFAULT 0,
    PRIMARY KEY (prefixo, ano)
);

CREATE OR REPLACE FUNCTION gerar_protocolo(p_prefixo text, p_em timestamptz DEFAULT now())
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    v_ano smallint := extract(year FROM p_em AT TIME ZONE 'America/Sao_Paulo');
    v_n   integer;
BEGIN
    INSERT INTO protocolo_sequencias (prefixo, ano, ultimo) VALUES (p_prefixo, v_ano, 1)
    ON CONFLICT (prefixo, ano) DO UPDATE SET ultimo = protocolo_sequencias.ultimo + 1
    RETURNING ultimo INTO v_n;
    RETURN format('%s-%s-%s', p_prefixo, v_ano, lpad(v_n::text, 6, '0'));
END $$;

-- -----------------------------------------------------------------------------
-- Cadastro: condomínios, blocos, unidades, moradores
-- -----------------------------------------------------------------------------
CREATE TABLE condominios (
    id              serial PRIMARY KEY,
    codigo          varchar(6)  NOT NULL UNIQUE CHECK (codigo ~ '^CF[0-9]{3}$'),
    nome            varchar(120) NOT NULL,
    cnpj            cnpj        NOT NULL UNIQUE,
    logradouro      varchar(150) NOT NULL,
    numero          varchar(10) NOT NULL,
    bairro          varchar(80) NOT NULL,
    cidade          varchar(80) NOT NULL,
    uf              uf          NOT NULL,
    cep             cep         NOT NULL,
    sindico_nome    varchar(120),
    dia_vencimento  smallint    NOT NULL DEFAULT 10 CHECK (dia_vencimento BETWEEN 1 AND 28),
    -- Multa e juros por convenção (Código Civil art. 1.336 limita multa a 2%)
    multa_pct       numeric(4,2) NOT NULL DEFAULT 2.00 CHECK (multa_pct BETWEEN 0 AND 2),
    juros_mes_pct   numeric(4,2) NOT NULL DEFAULT 1.00 CHECK (juros_mes_pct BETWEEN 0 AND 1),
    banco_codigo    char(3)     NOT NULL DEFAULT '341',
    agencia         varchar(5)  NOT NULL,
    conta           varchar(12) NOT NULL,
    carteira        varchar(3)  NOT NULL DEFAULT '109',
    ativo           boolean     NOT NULL DEFAULT true,
    criado_em       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE blocos (
    id             serial PRIMARY KEY,
    condominio_id  integer NOT NULL REFERENCES condominios(id),
    nome           varchar(30) NOT NULL,
    UNIQUE (condominio_id, nome)
);

CREATE TABLE unidades (
    id             serial PRIMARY KEY,
    condominio_id  integer NOT NULL REFERENCES condominios(id),
    bloco_id       integer REFERENCES blocos(id),
    numero         varchar(10) NOT NULL,
    tipo           varchar(12) NOT NULL DEFAULT 'apartamento'
                   CHECK (tipo IN ('apartamento','casa','sala','loja')),
    area_m2        numeric(7,2) NOT NULL CHECK (area_m2 > 0),
    fracao_ideal   numeric(9,6) NOT NULL CHECK (fracao_ideal > 0 AND fracao_ideal < 1),
    vagas          smallint NOT NULL DEFAULT 1 CHECK (vagas >= 0),
    ativo          boolean  NOT NULL DEFAULT true,
    UNIQUE NULLS NOT DISTINCT (condominio_id, bloco_id, numero)
);
CREATE INDEX ix_unidades_condominio ON unidades (condominio_id);

CREATE TABLE moradores (
    id               serial PRIMARY KEY,
    nome             varchar(120) NOT NULL CHECK (length(trim(nome)) >= 5),
    cpf              cpf NOT NULL UNIQUE,
    data_nascimento  date CHECK (data_nascimento > '1900-01-01'),
    email            citext CHECK (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    observacoes      text,
    criado_em        timestamptz NOT NULL DEFAULT now(),
    atualizado_em    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_moradores_nome ON moradores (lower(nome) text_pattern_ops);

CREATE TABLE morador_telefones (
    id          serial PRIMARY KEY,
    morador_id  integer NOT NULL REFERENCES moradores(id) ON DELETE CASCADE,
    numero      telefone_br NOT NULL,
    tipo        varchar(10) NOT NULL CHECK (tipo IN ('celular','fixo','comercial')),
    whatsapp    boolean NOT NULL DEFAULT false,
    principal   boolean NOT NULL DEFAULT false,
    UNIQUE (morador_id, numero)
);
CREATE INDEX ix_morador_telefones_numero ON morador_telefones (numero);
CREATE UNIQUE INDEX ux_morador_telefone_principal ON morador_telefones (morador_id) WHERE principal;

-- Vínculo morador ↔ unidade (um morador pode ter mais de uma unidade e vice-versa)
CREATE TABLE vinculos (
    id                      serial PRIMARY KEY,
    morador_id              integer NOT NULL REFERENCES moradores(id),
    unidade_id              integer NOT NULL REFERENCES unidades(id),
    tipo                    varchar(12) NOT NULL CHECK (tipo IN ('proprietario','inquilino','dependente')),
    responsavel_financeiro  boolean NOT NULL DEFAULT false,
    inicio                  date NOT NULL,
    fim                     date,
    CHECK (fim IS NULL OR fim >= inicio)
);
CREATE INDEX ix_vinculos_unidade ON vinculos (unidade_id) WHERE fim IS NULL;
CREATE INDEX ix_vinculos_morador ON vinculos (morador_id) WHERE fim IS NULL;
-- No máximo um responsável financeiro ativo por unidade
CREATE UNIQUE INDEX ux_vinculo_resp_fin ON vinculos (unidade_id)
    WHERE responsavel_financeiro AND fim IS NULL;

-- -----------------------------------------------------------------------------
-- Usuários internos e prestadores
-- -----------------------------------------------------------------------------
CREATE TABLE prestadores (
    id              serial PRIMARY KEY,
    razao_social    varchar(150) NOT NULL,
    nome_fantasia   varchar(100),
    cnpj            cnpj NOT NULL UNIQUE,
    telefone        telefone_br NOT NULL,
    email           citext,
    especialidades  text[] NOT NULL DEFAULT '{}',
    ativo           boolean NOT NULL DEFAULT true,
    criado_em       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE usuarios (
    id                 serial PRIMARY KEY,
    login              citext NOT NULL UNIQUE CHECK (login ~ '^[a-z0-9._]{3,30}$'),
    nome               varchar(120) NOT NULL,
    email              citext NOT NULL UNIQUE,
    senha_hash         text NOT NULL,                -- formato Django (argon2$...)
    perfil             varchar(10) NOT NULL CHECK (perfil IN ('atendente','gestor','prestador')),
    prestador_id       integer REFERENCES prestadores(id),
    totp_secret        varchar(64),                  -- base32, cifrado em repouso pela app
    totp_ativo         boolean NOT NULL DEFAULT false,
    tentativas_falhas  smallint NOT NULL DEFAULT 0,
    bloqueado_ate      timestamptz,
    senha_alterada_em  timestamptz NOT NULL DEFAULT now(),
    ultimo_login       timestamptz,
    ativo              boolean NOT NULL DEFAULT true,
    criado_em          timestamptz NOT NULL DEFAULT now(),
    CHECK ((perfil = 'prestador') = (prestador_id IS NOT NULL)),
    CHECK (NOT totp_ativo OR totp_secret IS NOT NULL)
);

-- Acesso ao condomínio por usuário (gestor vê só a sua carteira; atendente vê todos)
CREATE TABLE usuario_condominios (
    usuario_id     integer NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    condominio_id  integer NOT NULL REFERENCES condominios(id),
    PRIMARY KEY (usuario_id, condominio_id)
);

-- -----------------------------------------------------------------------------
-- Financeiro: boletos de taxa condominial
-- -----------------------------------------------------------------------------
CREATE TABLE boletos (
    id               bigserial PRIMARY KEY,
    unidade_id       integer NOT NULL REFERENCES unidades(id),
    competencia      date NOT NULL CHECK (extract(day FROM competencia) = 1),
    vencimento       date NOT NULL,
    valor_original   numeric(10,2) NOT NULL CHECK (valor_original > 0),
    nosso_numero     varchar(20) NOT NULL UNIQUE,
    linha_digitavel  varchar(54) NOT NULL UNIQUE,   -- 47 dígitos formatados
    codigo_barras    char(44) NOT NULL UNIQUE,
    status           varchar(10) NOT NULL DEFAULT 'aberto'
                     CHECK (status IN ('aberto','pago','cancelado','acordo')),
    valor_pago       numeric(10,2) CHECK (valor_pago > 0),
    pago_em          date,
    criado_em        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (unidade_id, competencia),
    CHECK ((status = 'pago') = (pago_em IS NOT NULL AND valor_pago IS NOT NULL))
);
-- "vencido" é derivado (status='aberto' AND vencimento < hoje), não armazenado.
CREATE INDEX ix_boletos_abertos ON boletos (unidade_id, vencimento) WHERE status = 'aberto';
CREATE INDEX ix_boletos_competencia ON boletos (competencia);

CREATE TABLE boleto_itens (
    id          bigserial PRIMARY KEY,
    boleto_id   bigint NOT NULL REFERENCES boletos(id) ON DELETE CASCADE,
    descricao   varchar(80) NOT NULL,   -- Taxa ordinária, Fundo de reserva, Água, Rateio extra...
    valor       numeric(10,2) NOT NULL CHECK (valor <> 0)
);
CREATE INDEX ix_boleto_itens_boleto ON boleto_itens (boleto_id);

-- Cada emissão de 2ª via fica registrada (é o evento mais frequente do atendimento)
CREATE TABLE boleto_emissoes (
    id                bigserial PRIMARY KEY,
    protocolo         varchar(20) NOT NULL UNIQUE,
    boleto_id         bigint NOT NULL REFERENCES boletos(id),
    usuario_id        integer NOT NULL REFERENCES usuarios(id),
    canal             varchar(10) NOT NULL CHECK (canal IN ('telefone','whatsapp','email','presencial')),
    vencimento_novo   date NOT NULL,
    valor_atualizado  numeric(10,2) NOT NULL,
    multa             numeric(10,2) NOT NULL DEFAULT 0,
    juros             numeric(10,2) NOT NULL DEFAULT 0,
    dias_atraso       integer NOT NULL DEFAULT 0 CHECK (dias_atraso >= 0),
    token_link        uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    link_expira_em    timestamptz NOT NULL,
    downloads         integer NOT NULL DEFAULT 0,
    emitido_em        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_boleto_emissoes_boleto ON boleto_emissoes (boleto_id);

-- -----------------------------------------------------------------------------
-- Chamados de manutenção
-- -----------------------------------------------------------------------------
CREATE TABLE categorias_chamado (
    id     serial PRIMARY KEY,
    nome   varchar(60) NOT NULL UNIQUE,
    ativo  boolean NOT NULL DEFAULT true
);

CREATE TABLE subcategorias_chamado (
    id                 serial PRIMARY KEY,
    categoria_id       integer NOT NULL REFERENCES categorias_chamado(id),
    nome               varchar(80) NOT NULL,
    sla_horas          integer NOT NULL CHECK (sla_horas > 0),
    prioridade_padrao  varchar(8) NOT NULL CHECK (prioridade_padrao IN ('baixa','media','alta','urgente')),
    exige_unidade      boolean NOT NULL DEFAULT false,  -- "campo obrigatório pouco óbvio"
    ativo              boolean NOT NULL DEFAULT true,
    UNIQUE (categoria_id, nome)
);

CREATE TABLE chamados (
    id              bigserial PRIMARY KEY,
    protocolo       varchar(20) NOT NULL UNIQUE,
    condominio_id   integer NOT NULL REFERENCES condominios(id),
    unidade_id      integer REFERENCES unidades(id),          -- NULL = área comum
    morador_id      integer REFERENCES moradores(id),         -- solicitante
    subcategoria_id integer NOT NULL REFERENCES subcategorias_chamado(id),
    local_descricao varchar(120),                             -- "Hall do bloco B", "Garagem G2"
    descricao       text NOT NULL CHECK (length(trim(descricao)) >= 20),
    prioridade      varchar(8) NOT NULL CHECK (prioridade IN ('baixa','media','alta','urgente')),
    status          varchar(20) NOT NULL DEFAULT 'aberto',
    canal_origem    varchar(10) NOT NULL CHECK (canal_origem IN ('telefone','whatsapp','email','presencial','interno')),
    prestador_id    integer REFERENCES prestadores(id),
    aberto_por      integer NOT NULL REFERENCES usuarios(id),
    prazo_sla       timestamptz NOT NULL,
    criado_em       timestamptz NOT NULL DEFAULT now(),
    atualizado_em   timestamptz NOT NULL DEFAULT now(),
    resolvido_em    timestamptz,
    fechado_em      timestamptz,
    cancelado_em    timestamptz,
    CHECK (status IN ('aberto','em_triagem','atribuido','em_execucao',
                      'aguardando_morador','resolvido','fechado','cancelado')),
    CHECK (status NOT IN ('atribuido','em_execucao') OR prestador_id IS NOT NULL)
);
CREATE INDEX ix_chamados_condominio_status ON chamados (condominio_id, status);
CREATE INDEX ix_chamados_prestador_ativos ON chamados (prestador_id)
    WHERE status IN ('atribuido','em_execucao','aguardando_morador');
CREATE INDEX ix_chamados_unidade ON chamados (unidade_id);
CREATE INDEX ix_chamados_criado ON chamados (criado_em DESC);

-- Máquina de estados como DADO: a trigger valida, a tela monta os botões a partir daqui.
CREATE TABLE chamado_transicoes (
    de      varchar(20) NOT NULL,
    para    varchar(20) NOT NULL,
    perfis  text[] NOT NULL,
    exige_comentario boolean NOT NULL DEFAULT false,
    PRIMARY KEY (de, para)
);
INSERT INTO chamado_transicoes (de, para, perfis, exige_comentario) VALUES
    ('aberto',             'em_triagem',         '{atendente,gestor}', false),
    ('aberto',             'cancelado',          '{atendente,gestor}', true),
    ('em_triagem',         'atribuido',          '{atendente,gestor}', false),
    ('em_triagem',         'aguardando_morador', '{atendente,gestor}', true),
    ('em_triagem',         'cancelado',          '{atendente,gestor}', true),
    ('atribuido',          'em_execucao',        '{prestador}',        false),
    ('atribuido',          'em_triagem',         '{prestador,gestor}', true),  -- recusa / reatribuição
    ('em_execucao',        'aguardando_morador', '{prestador}',        true),
    ('em_execucao',        'resolvido',          '{prestador}',        true),
    ('aguardando_morador', 'em_triagem',         '{atendente,gestor}', false),
    ('aguardando_morador', 'em_execucao',        '{prestador}',        false),
    ('aguardando_morador', 'cancelado',          '{atendente,gestor}', true),
    ('resolvido',          'fechado',            '{atendente,gestor}', false),
    ('resolvido',          'em_execucao',        '{atendente,gestor}', true);  -- reabertura

CREATE TABLE chamado_historico (
    id               bigserial PRIMARY KEY,
    chamado_id       bigint NOT NULL REFERENCES chamados(id),
    status_anterior  varchar(20),
    status_novo      varchar(20) NOT NULL,
    usuario_id       integer NOT NULL REFERENCES usuarios(id),
    comentario       text,
    criado_em        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_chamado_historico_chamado ON chamado_historico (chamado_id, criado_em);

CREATE OR REPLACE FUNCTION trg_chamados_before() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_sla    integer;
    v_perfil text := nullif(current_setting('condoadmin.perfil', true), '');
    v_perfis text[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'aberto' THEN
            RAISE EXCEPTION 'chamado deve nascer com status aberto' USING ERRCODE = 'check_violation';
        END IF;
        NEW.protocolo := coalesce(NEW.protocolo, gerar_protocolo('CH', NEW.criado_em));
        IF NEW.prazo_sla IS NULL THEN
            SELECT sla_horas INTO v_sla FROM subcategorias_chamado WHERE id = NEW.subcategoria_id;
            NEW.prazo_sla := NEW.criado_em + make_interval(hours => v_sla);
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
        SELECT perfis INTO v_perfis FROM chamado_transicoes WHERE de = OLD.status AND para = NEW.status;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'transição inválida: % -> %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation';
        END IF;
        -- A app define SET LOCAL condoadmin.perfil; sem ele (jobs/seed), só a tabela vale.
        IF v_perfil IS NOT NULL AND NOT v_perfil = ANY (v_perfis) THEN
            RAISE EXCEPTION 'perfil % não pode mover chamado de % para %', v_perfil, OLD.status, NEW.status
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        NEW.resolvido_em := CASE WHEN NEW.status = 'resolvido' THEN now()
                                 WHEN NEW.status = 'em_execucao' AND OLD.status = 'resolvido' THEN NULL
                                 ELSE OLD.resolvido_em END;
        IF NEW.status = 'fechado'   THEN NEW.fechado_em   := now(); END IF;
        IF NEW.status = 'cancelado' THEN NEW.cancelado_em := now(); END IF;
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END $$;

CREATE TRIGGER chamados_before BEFORE INSERT OR UPDATE ON chamados
    FOR EACH ROW EXECUTE FUNCTION trg_chamados_before();

-- -----------------------------------------------------------------------------
-- Espaços comuns, reservas e lista de espera
-- -----------------------------------------------------------------------------
CREATE TABLE espacos_comuns (
    id                         serial PRIMARY KEY,
    condominio_id              integer NOT NULL REFERENCES condominios(id),
    nome                       varchar(60) NOT NULL,      -- Salão de festas, Churrasqueira 1...
    capacidade                 smallint NOT NULL CHECK (capacidade > 0),
    antecedencia_min_horas     integer NOT NULL DEFAULT 48 CHECK (antecedencia_min_horas >= 0),
    antecedencia_max_dias      integer NOT NULL DEFAULT 60 CHECK (antecedencia_max_dias > 0),
    limite_mensal_por_unidade  smallint NOT NULL DEFAULT 2 CHECK (limite_mensal_por_unidade > 0),
    horario_abertura           time NOT NULL DEFAULT '08:00',
    horario_fechamento         time NOT NULL DEFAULT '22:00',
    duracao_max_horas          smallint NOT NULL DEFAULT 6 CHECK (duracao_max_horas > 0),
    cancelamento_min_horas     integer NOT NULL DEFAULT 24,
    taxa_reserva               numeric(8,2) NOT NULL DEFAULT 0 CHECK (taxa_reserva >= 0),
    bloqueia_inadimplente      boolean NOT NULL DEFAULT true,
    ativo                      boolean NOT NULL DEFAULT true,
    UNIQUE (condominio_id, nome),
    CHECK (horario_fechamento > horario_abertura)
);

CREATE TABLE reservas (
    id                   bigserial PRIMARY KEY,
    protocolo            varchar(20) NOT NULL UNIQUE,
    espaco_id            integer NOT NULL REFERENCES espacos_comuns(id),
    unidade_id           integer NOT NULL REFERENCES unidades(id),
    morador_id           integer NOT NULL REFERENCES moradores(id),
    data                 date NOT NULL,
    inicio               time NOT NULL,
    fim                  time NOT NULL,
    periodo              tsrange GENERATED ALWAYS AS (tsrange(data + inicio, data + fim, '[)')) STORED,
    convidados           smallint NOT NULL DEFAULT 0 CHECK (convidados >= 0),
    status               varchar(10) NOT NULL DEFAULT 'confirmada'
                         CHECK (status IN ('pendente','confirmada','cancelada','concluida')),
    criado_por           integer NOT NULL REFERENCES usuarios(id),
    criado_em            timestamptz NOT NULL DEFAULT now(),
    cancelado_em         timestamptz,
    motivo_cancelamento  varchar(200),
    CHECK (fim > inicio),
    CHECK ((status = 'cancelada') = (cancelado_em IS NOT NULL)),
    -- Garantia física contra overbooking, mesmo sob concorrência
    EXCLUDE USING gist (espaco_id WITH =, periodo WITH &&)
        WHERE (status IN ('pendente','confirmada'))
);
CREATE INDEX ix_reservas_unidade_data ON reservas (unidade_id, data);

CREATE TABLE lista_espera (
    id           bigserial PRIMARY KEY,
    espaco_id    integer NOT NULL REFERENCES espacos_comuns(id),
    unidade_id   integer NOT NULL REFERENCES unidades(id),
    morador_id   integer NOT NULL REFERENCES moradores(id),
    data         date NOT NULL,
    inicio       time NOT NULL,
    fim          time NOT NULL,
    status       varchar(10) NOT NULL DEFAULT 'aguardando'
                 CHECK (status IN ('aguardando','promovida','expirada','cancelada')),
    reserva_id   bigint REFERENCES reservas(id),   -- preenchido quando promovida
    criado_por   integer NOT NULL REFERENCES usuarios(id),
    criado_em    timestamptz NOT NULL DEFAULT now(),
    CHECK (fim > inicio),
    CHECK ((status = 'promovida') = (reserva_id IS NOT NULL))
);
-- A posição é derivada de criado_em entre os 'aguardando' do mesmo espaço/data.
CREATE INDEX ix_lista_espera_fila ON lista_espera (espaco_id, data, criado_em) WHERE status = 'aguardando';
CREATE UNIQUE INDEX ux_lista_espera_unidade ON lista_espera (espaco_id, unidade_id, data, inicio)
    WHERE status = 'aguardando';

CREATE OR REPLACE FUNCTION trg_reservas_before_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.protocolo := coalesce(NEW.protocolo, gerar_protocolo('RS', NEW.criado_em));
    RETURN NEW;
END $$;
CREATE TRIGGER reservas_before_insert BEFORE INSERT ON reservas
    FOR EACH ROW EXECUTE FUNCTION trg_reservas_before_insert();

-- -----------------------------------------------------------------------------
-- Auditoria (quem viu/alterou o quê; exigência de LGPD para dados de morador)
-- -----------------------------------------------------------------------------
CREATE TABLE auditoria (
    id           bigserial PRIMARY KEY,
    usuario_id   integer REFERENCES usuarios(id),
    acao         varchar(40) NOT NULL,     -- login_ok, login_falha, ver_morador, emitir_2via...
    entidade     varchar(40),
    entidade_id  bigint,
    detalhes     jsonb,
    ip           inet,
    criado_em    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_auditoria_usuario ON auditoria (usuario_id, criado_em DESC);
CREATE INDEX ix_auditoria_entidade ON auditoria (entidade, entidade_id);
