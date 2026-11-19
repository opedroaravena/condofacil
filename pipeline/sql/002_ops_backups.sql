-- =============================================================================
-- Analytics — registro de backups (alimenta o alerta "backup ausente" do Grafana)
--
-- Não há métrica de backup no Prometheus (o backup roda no cron do host, fora dos
-- containers). O infra/bootstrap/backup-postgres.sh grava uma linha aqui ao terminar
-- com sucesso; o alerta consulta o datasource `analytics` (grafana_ro).
-- O próprio banco analytics entra no dump ANTES desta linha: num restore, a linha do
-- último backup não existe — esperado (o alerta dispara até o próximo backup).
-- =============================================================================

CREATE TABLE ops_backups (
    id            bigserial PRIMARY KEY,
    concluido_em  timestamptz NOT NULL DEFAULT now(),
    destino       text NOT NULL,              -- ex.: s3://bucket/postgres/2026/11/19
    bytes         bigint NOT NULL CHECK (bytes >= 0),
    bancos        text[] NOT NULL
);
CREATE INDEX ix_ops_backups_concluido ON ops_backups (concluido_em DESC);

CREATE VIEW vw_ultimo_backup AS
SELECT max(concluido_em) AS ultimo_backup_em,
       -- sem nenhuma linha = nunca houve backup: valor alto, o alerta dispara
       coalesce(extract(epoch FROM now() - max(concluido_em)) / 3600.0, 1e6)::float8 AS horas_desde_ultimo
FROM ops_backups;

-- Consultas dos dashboards por data de resolução (tempo médio de resolução)
CREATE INDEX ix_fato_chamados_resolvido ON fato_chamados (resolvido_em) WHERE resolvido_em IS NOT NULL;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'grafana_ro') THEN
        GRANT SELECT ON ops_backups, vw_ultimo_backup TO grafana_ro;
    END IF;
END $$;
