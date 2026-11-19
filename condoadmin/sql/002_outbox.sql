-- =============================================================================
-- CondoAdmin — outbox de eventos de domínio (adicionado pela área de operações)
--
-- Padrão transactional outbox: o evento é gravado NA MESMA transação da mudança,
-- por trigger. O relay (pipeline/relay) lê linhas não publicadas, envia ao Kafka
-- e marca publicado_em. Garantia: at-least-once; consumidores deduplicam por event_id.
-- =============================================================================

CREATE TABLE outbox (
    id              bigserial PRIMARY KEY,
    event_id        uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    topic           varchar(60) NOT NULL,
    aggregate_type  varchar(30) NOT NULL,
    aggregate_id    text NOT NULL,           -- vira a key da mensagem (ordem por agregado)
    event_type      varchar(60) NOT NULL,
    payload         jsonb NOT NULL,
    ocorrido_em     timestamptz NOT NULL DEFAULT now(),
    publicado_em    timestamptz,
    tentativas      smallint NOT NULL DEFAULT 0,
    ultimo_erro     text
);
CREATE INDEX ix_outbox_pendentes ON outbox (id) WHERE publicado_em IS NULL;

CREATE OR REPLACE FUNCTION outbox_emit(p_topic text, p_agg_type text, p_agg_id text,
                                       p_type text, p_payload jsonb,
                                       p_em timestamptz DEFAULT now())
RETURNS void LANGUAGE sql AS $$
    INSERT INTO outbox (topic, aggregate_type, aggregate_id, event_type, payload, ocorrido_em)
    VALUES (p_topic, p_agg_type, p_agg_id, p_type, p_payload, p_em);
$$;

-- Acorda o relay sem esperar o próximo poll
CREATE OR REPLACE FUNCTION trg_outbox_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM pg_notify('outbox', NEW.id::text); RETURN NULL; END $$;
CREATE TRIGGER outbox_notify AFTER INSERT ON outbox
    FOR EACH ROW EXECUTE FUNCTION trg_outbox_notify();

-- -----------------------------------------------------------------------------
-- Chamados
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION chamado_snapshot(p_id bigint) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'chamado_id', c.id, 'protocolo', c.protocolo,
        'condominio_id', co.id, 'condominio_codigo', co.codigo, 'condominio_nome', co.nome,
        'unidade_id', c.unidade_id, 'morador_id', c.morador_id,
        'categoria', ca.nome, 'subcategoria', s.nome,
        'prioridade', c.prioridade, 'status', c.status, 'canal_origem', c.canal_origem,
        'prestador_id', c.prestador_id, 'prazo_sla', c.prazo_sla, 'criado_em', c.criado_em)
    FROM chamados c
    JOIN condominios co ON co.id = c.condominio_id
    JOIN subcategorias_chamado s ON s.id = c.subcategoria_id
    JOIN categorias_chamado ca ON ca.id = s.categoria_id
    WHERE c.id = p_id;
$$;

CREATE OR REPLACE FUNCTION trg_chamados_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM outbox_emit('condoadmin.chamados', 'chamado', NEW.id::text, 'chamado.criado',
                            chamado_snapshot(NEW.id), NEW.criado_em);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM outbox_emit('condoadmin.chamados', 'chamado', NEW.id::text, 'chamado.status_alterado',
                            chamado_snapshot(NEW.id) || jsonb_build_object(
                                'status_anterior', OLD.status, 'status_novo', NEW.status,
                                'usuario_id', nullif(current_setting('condoadmin.usuario_id', true), '')::int),
                            NEW.atualizado_em);
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER chamados_outbox AFTER INSERT OR UPDATE OF status ON chamados
    FOR EACH ROW EXECUTE FUNCTION trg_chamados_outbox();

-- -----------------------------------------------------------------------------
-- Boletos: 2ª via emitida
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trg_boleto_emissoes_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM outbox_emit('condoadmin.boletos', 'boleto', NEW.boleto_id::text, 'boleto.segunda_via_emitida',
        (SELECT jsonb_build_object(
            'emissao_id', NEW.id, 'protocolo', NEW.protocolo, 'boleto_id', b.id,
            'condominio_id', co.id, 'condominio_codigo', co.codigo, 'condominio_nome', co.nome,
            'unidade_id', u.id, 'competencia', b.competencia, 'vencimento_original', b.vencimento,
            'vencimento_novo', NEW.vencimento_novo, 'valor_original', b.valor_original,
            'valor_atualizado', NEW.valor_atualizado, 'dias_atraso', NEW.dias_atraso,
            'canal', NEW.canal, 'usuario_id', NEW.usuario_id)
         FROM boletos b JOIN unidades u ON u.id = b.unidade_id
         JOIN condominios co ON co.id = u.condominio_id WHERE b.id = NEW.boleto_id),
        NEW.emitido_em);
    RETURN NULL;
END $$;
CREATE TRIGGER boleto_emissoes_outbox AFTER INSERT ON boleto_emissoes
    FOR EACH ROW EXECUTE FUNCTION trg_boleto_emissoes_outbox();

-- -----------------------------------------------------------------------------
-- Reservas e lista de espera
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION reserva_snapshot(p_id bigint) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'reserva_id', r.id, 'protocolo', r.protocolo, 'espaco_id', e.id, 'espaco_nome', e.nome,
        'condominio_id', co.id, 'condominio_codigo', co.codigo, 'condominio_nome', co.nome,
        'unidade_id', r.unidade_id, 'morador_id', r.morador_id,
        'data', r.data, 'inicio', r.inicio, 'fim', r.fim, 'convidados', r.convidados,
        'status', r.status, 'criado_em', r.criado_em)
    FROM reservas r JOIN espacos_comuns e ON e.id = r.espaco_id
    JOIN condominios co ON co.id = e.condominio_id WHERE r.id = p_id;
$$;

CREATE OR REPLACE FUNCTION trg_reservas_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM outbox_emit('condoadmin.reservas', 'reserva', NEW.id::text, 'reserva.criada',
                            reserva_snapshot(NEW.id), NEW.criado_em);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        PERFORM outbox_emit('condoadmin.reservas', 'reserva', NEW.id::text, 'reserva.status_alterado',
                            reserva_snapshot(NEW.id) || jsonb_build_object(
                                'status_anterior', OLD.status, 'status_novo', NEW.status,
                                'motivo', NEW.motivo_cancelamento));
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER reservas_outbox AFTER INSERT OR UPDATE OF status ON reservas
    FOR EACH ROW EXECUTE FUNCTION trg_reservas_outbox();

CREATE OR REPLACE FUNCTION trg_lista_espera_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM outbox_emit('condoadmin.reservas', 'espaco', NEW.espaco_id::text,
        CASE WHEN TG_OP = 'INSERT' THEN 'reserva.lista_espera_entrada'
             ELSE 'reserva.lista_espera_' || NEW.status END,
        jsonb_build_object('lista_espera_id', NEW.id, 'espaco_id', NEW.espaco_id,
                           'unidade_id', NEW.unidade_id, 'data', NEW.data,
                           'inicio', NEW.inicio, 'fim', NEW.fim, 'status', NEW.status,
                           'reserva_id', NEW.reserva_id));
    RETURN NULL;
END $$;
CREATE TRIGGER lista_espera_outbox AFTER INSERT OR UPDATE OF status ON lista_espera
    FOR EACH ROW EXECUTE FUNCTION trg_lista_espera_outbox();

-- -----------------------------------------------------------------------------
-- Moradores (o CRM consome para manter sua cópia do cadastro)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION morador_snapshot(p_id integer) RETURNS jsonb
LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'morador_id', m.id, 'nome', m.nome, 'cpf', m.cpf, 'email', m.email,
        'telefones', coalesce((SELECT jsonb_agg(jsonb_build_object(
                         'numero', t.numero, 'tipo', t.tipo, 'whatsapp', t.whatsapp, 'principal', t.principal))
                       FROM morador_telefones t WHERE t.morador_id = m.id), '[]'::jsonb),
        'unidades', coalesce((SELECT jsonb_agg(jsonb_build_object(
                         'unidade_id', u.id, 'condominio_codigo', co.codigo,
                         'descricao', concat_ws(' ', b.nome, u.numero), 'vinculo', v.tipo))
                       FROM vinculos v JOIN unidades u ON u.id = v.unidade_id
                       JOIN condominios co ON co.id = u.condominio_id
                       LEFT JOIN blocos b ON b.id = u.bloco_id
                       WHERE v.morador_id = m.id AND v.fim IS NULL), '[]'::jsonb))
    FROM moradores m WHERE m.id = p_id;
$$;

CREATE OR REPLACE FUNCTION trg_morador_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_id integer;
BEGIN
    -- IF em vez de CASE: o PL/pgSQL resolve todos os campos de NEW citados na
    -- expressão, e 'moradores' não tem morador_id.
    IF TG_TABLE_NAME = 'moradores' THEN v_id := NEW.id; ELSE v_id := NEW.morador_id; END IF;
    PERFORM outbox_emit('condoadmin.moradores', 'morador', v_id::text, 'morador.atualizado',
                        morador_snapshot(v_id));
    RETURN NULL;
END $$;
CREATE TRIGGER moradores_outbox AFTER INSERT OR UPDATE ON moradores
    FOR EACH ROW EXECUTE FUNCTION trg_morador_outbox();
CREATE TRIGGER morador_telefones_outbox AFTER INSERT OR UPDATE ON morador_telefones
    FOR EACH ROW EXECUTE FUNCTION trg_morador_outbox();
CREATE TRIGGER vinculos_outbox AFTER INSERT OR UPDATE ON vinculos
    FOR EACH ROW EXECUTE FUNCTION trg_morador_outbox();

-- Relay: só lê e marca a outbox
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'outbox_relay') THEN
        GRANT SELECT ON outbox TO outbox_relay;
        GRANT UPDATE (publicado_em, tentativas, ultimo_erro) ON outbox TO outbox_relay;
    END IF;
END $$;
