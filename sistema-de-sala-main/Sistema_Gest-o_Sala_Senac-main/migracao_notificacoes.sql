-- Execute uma única vez no banco MySQL/MariaDB já utilizado pelo sistema.
-- Controla os lembretes enviados e evita duplicidade diária.
CREATE TABLE IF NOT EXISTS notificacao_email (
    id_notificacao BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    chave_unica VARCHAR(150) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'processando',
    criado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    enviado_em DATETIME NULL,
    PRIMARY KEY (id_notificacao),
    UNIQUE KEY uq_notificacao_email_chave (chave_unica)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
