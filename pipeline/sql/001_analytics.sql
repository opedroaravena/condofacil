-- =============================================================================
-- Analytics — tabelas alimentadas pelo consumer a partir do Kafka (banco: analytics)
--
-- Regras:
--  * Todo evento cai primeiro em eventos_recebidos (PK = event_id) → idempotência.
--    Se o INSERT conflitar, o evento já foi processado e é ignorado.
--  * Fatos de "estado atual" (chamados, reservas) fazem upsert só se o evento for
--    mais novo que o último aplicado (ultimo_evento_em) → tolera reentrega fora de ordem.
--  * Fatos de "ocorrência" (transições, emissões, interações) são append-only por event_id.
--  * Nada aqui é fonte da verdade: dá para truncar e reprocessar do tópico (retenção 7d)
--    ou via backfill da outbox.
-- =============================================================================

CREATE TABLE eventos_recebidos (
    event_id     uuid PRIMARY KEY,
    topic        varchar(60) NOT NULL,
    particao     integer NOT NULL,
    "offset"     bigint NOT NULL,
    event_type   varchar(60) NOT NULL,
    source       varchar(30) NOT NULL,
    ocorrido_em  timestamptz NOT NULL,
    recebido_em  timestamptz NOT NULL DEFAULT now(),
    payload      jsonb NOT NULL
);
CREATE INDEX ix_eventos_tipo_data ON eventos_recebidos (event_type, ocorrido_em);

-- Mensagens que falharam no processamento (também vão para o tópico dlq.analytics)
CREATE TABLE eventos_rejeitados (
    id           bigserial PRIMARY KEY,
    topic        varchar(60) NOT NULL,
    particao     integer NOT NULL,
    "offset"     bigint NOT NULL,
    erro         text NOT NULL,
    mensagem     text NOT NULL,
    rejeitado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dim_condominio (
    condominio_id  integer PRIMARY KEY,
    codigo         varchar(6) NOT NULL UNIQUE,
    nome           varchar(120) NOT NULL,
    atualizado_em  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE fato_chamados (
    chamado_id        bigint PRIMARY KEY,
    protocolo         varchar(20) NOT NULL,
    condominio_id     integer NOT NULL,
    categoria         varchar(60) NOT NULL,
    subcategoria      varchar(80) NOT NULL,
    prioridade        varchar(8) NOT NULL,
    canal_origem      varchar(10) NOT NULL,
    status_atual      varchar(20) NOT NULL,
    prestador_id      integer,
    criado_em         timestamptz NOT NULL,
    prazo_sla         timestamptz NOT NULL,
    triado_em         timestamptz,       -- primeira saída de 'aberto'
    resolvido_em      timestamptz,
    fechado_em        timestamptz,
    cancelado_em      timestamptz,
    reaberturas       smallint NOT NULL DEFAULT 0,
    ultimo_evento_em  timestamptz NOT NULL
);
CREATE INDEX ix_fato_chamados_cond_status ON fato_chamados (condominio_id, status_atual);
CREATE INDEX ix_fato_chamados_criado ON fato_chamados (criado_em);

CREATE TABLE fato_chamado_transicoes (
    event_id         uuid PRIMARY KEY,
    chamado_id       bigint NOT NULL,
    condominio_id    integer NOT NULL,
    status_anterior  varchar(20) NOT NULL,
    status_novo      varchar(20) NOT NULL,
    ocorrido_em      timestamptz NOT NULL
);
CREATE INDEX ix_fato_transicoes_chamado ON fato_chamado_transicoes (chamado_id, ocorrido_em);

CREATE TABLE fato_segundas_vias (
    event_id          uuid PRIMARY KEY,
    boleto_id         bigint NOT NULL,
    condominio_id     integer NOT NULL,
    unidade_id        integer NOT NULL,
    competencia       date NOT NULL,
    valor_original    numeric(10,2) NOT NULL,
    valor_atualizado  numeric(10,2) NOT NULL,
    dias_atraso       integer NOT NULL,
    canal             varchar(10) NOT NULL,
    ocorrido_em       timestamptz NOT NULL
);
CREATE INDEX ix_fato_2vias_data ON fato_segundas_vias (ocorrido_em);

CREATE TABLE fato_reservas (
    reserva_id        bigint PRIMARY KEY,
    protocolo         varchar(20) NOT NULL,
    condominio_id     integer NOT NULL,
    espaco_id         integer NOT NULL,
    espaco_nome       varchar(60) NOT NULL,
    unidade_id        integer NOT NULL,
    data              date NOT NULL,
    inicio            time NOT NULL,
    fim               time NOT NULL,
    status_atual      varchar(10) NOT NULL,
    criado_em         timestamptz NOT NULL,
    ultimo_evento_em  timestamptz NOT NULL
);
CREATE INDEX ix_fato_reservas_espaco ON fato_reservas (espaco_id, data);

CREATE TABLE fato_lista_espera (
    event_id       uuid PRIMARY KEY,
    espaco_id      integer NOT NULL,
    unidade_id     integer NOT NULL,
    data           date NOT NULL,
    status         varchar(10) NOT NULL,
    ocorrido_em    timestamptz NOT NULL
);

CREATE TABLE fato_interacoes (
    interacao_id        uuid PRIMARY KEY,
    protocolo           varchar(20) NOT NULL,
    morador_identificado boolean NOT NULL,
    canal               varchar(10) NOT NULL,
    motivo_codigo       varchar(40) NOT NULL,
    motivo_grupo        varchar(30) NOT NULL,
    resultado           varchar(12) NOT NULL,
    atendente           varchar(120) NOT NULL,
    condominio_codigo   varchar(6),
    referencia_externa  varchar(20),
    iniciado_em         timestamptz NOT NULL,
    duracao_seg         integer NOT NULL
);
CREATE INDEX ix_fato_interacoes_data ON fato_interacoes (iniciado_em);

-- -----------------------------------------------------------------------------
-- Views para os dashboards do Grafana (datasource PostgreSQL, usuário grafana_ro)
-- -----------------------------------------------------------------------------
CREATE VIEW vw_contatos_por_motivo_dia AS
SELECT date_trunc('day', iniciado_em AT TIME ZONE 'America/Sao_Paulo')::date AS dia,
       motivo_codigo, canal, count(*) AS contatos,
       avg(duracao_seg)::int AS duracao_media_seg
FROM fato_interacoes GROUP BY 1, 2, 3;

CREATE VIEW vw_tempo_resolucao AS
SELECT f.chamado_id, f.condominio_id, d.codigo AS condominio_codigo, f.categoria, f.prioridade,
       f.criado_em, f.resolvido_em,
       extract(epoch FROM f.resolvido_em - f.criado_em) / 3600.0 AS horas_ate_resolver,
       f.resolvido_em > f.prazo_sla AS estourou_sla
FROM fato_chamados f LEFT JOIN dim_condominio d USING (condominio_id)
WHERE f.resolvido_em IS NOT NULL;

CREATE VIEW vw_chamados_abertos_por_condominio AS
SELECT d.codigo, d.nome, f.status_atual, f.prioridade, count(*) AS chamados,
       count(*) FILTER (WHERE now() > f.prazo_sla) AS fora_do_sla
FROM fato_chamados f LEFT JOIN dim_condominio d USING (condominio_id)
WHERE f.status_atual NOT IN ('resolvido','fechado','cancelado')
GROUP BY 1, 2, 3, 4;

CREATE VIEW vw_reservas_por_espaco AS
SELECT d.codigo AS condominio_codigo, r.espaco_nome, date_trunc('month', r.data)::date AS mes,
       count(*) FILTER (WHERE r.status_atual IN ('confirmada','concluida')) AS reservas_efetivas,
       count(*) FILTER (WHERE r.status_atual = 'cancelada') AS canceladas
FROM fato_reservas r LEFT JOIN dim_condominio d USING (condominio_id)
GROUP BY 1, 2, 3;

-- Permissões (roles criadas em deploy/postgres/init)
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'grafana_ro') THEN
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO grafana_ro;
    END IF;
END $$;
