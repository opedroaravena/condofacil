-- =============================================================================
-- Idempotency-Key: para distinguir "mesma chave, mesmo corpo" (devolve a
-- resposta gravada) de "mesma chave, corpo diferente" (422), guarda-se o
-- SHA-256 do corpo canônico (JSON com chaves ordenadas) da requisição original.
-- =============================================================================

ALTER TABLE idempotencia ADD COLUMN corpo_hash char(64);

-- Linhas antigas (se houver) não têm hash; a app trata NULL como "não comparável"
-- e devolve 422 para qualquer corpo, o que é o comportamento seguro.
COMMENT ON COLUMN idempotencia.corpo_hash IS 'sha256 hex do corpo canônico da requisição original';
