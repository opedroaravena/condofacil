-- =============================================================================
-- usuarios.totp_secret: varchar(64) não comporta um token Fernet.
--
-- O contrato (docs/contratos.md) manda guardar o segredo base32 cifrado com
-- Fernet. Um token Fernet tem 57 bytes fixos (versão, timestamp, IV, HMAC) mais o
-- texto cifrado em blocos de 16 e sai em base64url: para um segredo de 32
-- caracteres são 140 caracteres; nunca cabe em 64. Sem esta migration a app não
-- consegue ativar o TOTP do gestor.
-- =============================================================================
ALTER TABLE usuarios ALTER COLUMN totp_secret TYPE varchar(255);
COMMENT ON COLUMN usuarios.totp_secret IS
    'Segredo TOTP base32 cifrado com Fernet (TOTP_ENCRYPTION_KEY); token base64url';
