-- =============================================================================
-- CondoAdmin — tabelas internas do Django (só sessão)
--
-- O papel condoadmin_app não tem DDL, então nada de `manage.py migrate`: a única
-- tabela interna de que a app precisa é a de sessões (django.contrib.sessions,
-- backend "db"). Não usamos django.contrib.auth nem contenttypes: a autenticação
-- é própria, sobre `usuarios`, com os hashers do Django.
-- Estrutura idêntica à migration 0001 de django.contrib.sessions.
-- =============================================================================

CREATE TABLE django_session (
    session_key   varchar(40) PRIMARY KEY,
    session_data  text        NOT NULL,
    expire_date   timestamptz NOT NULL
);
CREATE INDEX django_session_expire_date_idx ON django_session (expire_date);

-- Os privilégios padrão do init já cobrem tabelas novas criadas pelo superusuário;
-- o GRANT explícito garante o acesso mesmo num banco restaurado sem eles.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'condoadmin_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON django_session TO condoadmin_app;
    END IF;
END $$;
