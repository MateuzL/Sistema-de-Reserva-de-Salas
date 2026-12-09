-- Execute manualmente no banco somente após revisar e aprovar.
-- Mantém controle de lembretes para evitar envios duplicados.
CREATE TABLE IF NOT EXISTS notificacao_email_reserva (
    id_notificacao BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    id_reserva INT NOT NULL,
    tipo VARCHAR(40) NOT NULL,
    status ENUM('pendente', 'enviando', 'enviado', 'erro') NOT NULL DEFAULT 'pendente',
    enviado_em DATETIME NULL,
    erro TEXT NULL,
    criado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id_notificacao),
    UNIQUE KEY uq_notificacao_reserva_tipo (id_reserva, tipo),
    KEY idx_notificacao_status (tipo, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
