CREATE TABLE IF NOT EXISTS stores (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_code VARCHAR(32) NOT NULL,
    name VARCHAR(128) NOT NULL,
    region VARCHAR(64) NOT NULL,
    city VARCHAR(64) NOT NULL,
    address VARCHAR(255) NOT NULL DEFAULT '',
    manager_name VARCHAR(64) NOT NULL,
    manager_open_id VARCHAR(128) NOT NULL DEFAULT '',
    supervisor_name VARCHAR(64) NOT NULL,
    supervisor_open_id VARCHAR(128) NOT NULL DEFAULT '',
    status ENUM('active', 'inactive') NOT NULL DEFAULT 'active',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_stores_code (store_code),
    KEY idx_stores_region (region)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS iot_readings (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    recorded_at DATETIME NOT NULL,
    temperature_c DECIMAL(4, 1) NOT NULL,
    status ENUM('online', 'alarm', 'offline') NOT NULL DEFAULT 'online',
    PRIMARY KEY (id),
    UNIQUE KEY uk_iot_store_device_time (store_id, device_id, recorded_at),
    KEY idx_iot_store_time (store_id, recorded_at),
    CONSTRAINT fk_iot_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS inventory_batches (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    batch_id VARCHAR(64) NOT NULL,
    sku VARCHAR(64) NOT NULL,
    product_name VARCHAR(128) NOT NULL,
    supplier VARCHAR(128) NOT NULL,
    received_at DATETIME NOT NULL,
    expiry_at DATETIME NOT NULL,
    stock_qty DECIMAL(10, 2) NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL DEFAULT '箱',
    status ENUM('in_stock', 'consumed', 'discarded') NOT NULL DEFAULT 'in_stock',
    PRIMARY KEY (id),
    UNIQUE KEY uk_inventory_batch (batch_id),
    KEY idx_inventory_store_expiry (store_id, expiry_at),
    CONSTRAINT fk_inventory_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS store_checks (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    check_date DATE NOT NULL,
    check_item VARCHAR(64) NOT NULL,
    completed TINYINT(1) NOT NULL DEFAULT 0,
    checked_at DATETIME NULL,
    note VARCHAR(255) NOT NULL DEFAULT '',
    PRIMARY KEY (id),
    UNIQUE KEY uk_store_check (store_id, check_date, check_item),
    KEY idx_store_checks_date (check_date),
    CONSTRAINT fk_checks_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS after_sales (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    complaint_date DATE NOT NULL,
    complaint_type VARCHAR(64) NOT NULL,
    count INT NOT NULL DEFAULT 1,
    refund_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    batch_id VARCHAR(64) NULL,
    summary VARCHAR(255) NOT NULL DEFAULT '',
    PRIMARY KEY (id),
    KEY idx_after_sales_store_date (store_id, complaint_date),
    KEY idx_after_sales_batch (batch_id),
    CONSTRAINT fk_after_sales_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS risk_handling (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    handling_date DATE NOT NULL,
    status ENUM('pending', 'processing', 'resolved', 'verified') NOT NULL DEFAULT 'pending',
    handler_name VARCHAR(64) NOT NULL DEFAULT '',
    handler_open_id VARCHAR(128) NOT NULL DEFAULT '',
    note VARCHAR(500) NOT NULL DEFAULT '',
    handled_at DATETIME NULL,
    verified_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_risk_handling_store_date (store_id, handling_date),
    KEY idx_risk_handling_date_status (handling_date, status),
    CONSTRAINT fk_risk_handling_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS risk_scores (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    store_id BIGINT UNSIGNED NOT NULL,
    score_date DATE NOT NULL,
    level ENUM('normal', 'low', 'medium', 'high', 'severe') NOT NULL,
    score INT NOT NULL,
    reasons JSON NOT NULL,
    evidence JSON NOT NULL,
    suggestions JSON NOT NULL,
    ai_suggestions JSON NULL,
    ai_analysis TEXT NULL,
    ai_summary TEXT NULL,
    ai_source VARCHAR(32) NOT NULL DEFAULT '',
    ai_kind VARCHAR(16) NOT NULL DEFAULT '',
    ai_level VARCHAR(16) NOT NULL DEFAULT '',
    ai_score INT NULL,
    ai_updated_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_risk_store_date (store_id, score_date),
    KEY idx_risk_date_score (score_date, score),
    CONSTRAINT fk_risk_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS push_schedules (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    name VARCHAR(128) NOT NULL,
    time_of_day TIME NOT NULL,
    enabled TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_push_schedule_time (time_of_day)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS push_recipients (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    prefix VARCHAR(64) NOT NULL,
    display_name VARCHAR(64) NOT NULL,
    match_field ENUM('region', 'manager', 'supervisor', 'store_code', 'any') NOT NULL DEFAULT 'region',
    open_id VARCHAR(128) NOT NULL DEFAULT '',
    enabled TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_push_recipient_match (match_field, prefix),
    KEY idx_push_recipient_enabled (enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS feishu_group_members (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    chat_id VARCHAR(128) NOT NULL,
    member_key VARCHAR(191) NOT NULL,
    id_type VARCHAR(16) NOT NULL DEFAULT 'open_id',
    member_id VARCHAR(128) NOT NULL,
    open_id VARCHAR(128) NOT NULL DEFAULT '',
    user_id VARCHAR(128) NOT NULL DEFAULT '',
    name VARCHAR(255) NOT NULL DEFAULT '',
    raw_json LONGTEXT NULL,
    synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_feishu_group_member (chat_id, member_key),
    KEY idx_feishu_group_member_open_id (chat_id, open_id),
    KEY idx_feishu_group_member_name (chat_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS push_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    schedule_id INT UNSIGNED NULL,
    run_date DATE NOT NULL,
    slot TIME NULL,
    trigger_type ENUM('scheduled', 'manual', 'startup') NOT NULL,
    status ENUM('running', 'success', 'preview', 'failed') NOT NULL,
    attempts INT NOT NULL DEFAULT 1,
    report_date DATE NULL,
    message TEXT NULL,
    payload_json LONGTEXT NULL,
    error TEXT NULL,
    started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_push_runs_schedule_slot (schedule_id, run_date, slot),
    KEY idx_push_runs_started (started_at),
    CONSTRAINT fk_push_runs_schedule FOREIGN KEY (schedule_id) REFERENCES push_schedules (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS realtime_alerts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    alert_key VARCHAR(191) NOT NULL,
    store_id BIGINT UNSIGNED NOT NULL,
    alert_date DATE NOT NULL,
    level ENUM('low', 'medium', 'high', 'severe') NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    status ENUM('sending', 'success', 'failed') NOT NULL DEFAULT 'sending',
    attempts INT NOT NULL DEFAULT 1,
    message TEXT NULL,
    payload_json LONGTEXT NULL,
    error TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_attempt_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at DATETIME NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_realtime_alert_key (alert_key),
    KEY idx_realtime_alert_date (alert_date, level),
    CONSTRAINT fk_realtime_alert_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS realtime_quiet_alerts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    window_key VARCHAR(64) NOT NULL,
    store_id BIGINT UNSIGNED NOT NULL,
    alert_date DATE NOT NULL,
    level ENUM('low', 'medium', 'high', 'severe') NOT NULL,
    score INT NOT NULL DEFAULT 0,
    fingerprint VARCHAR(64) NOT NULL,
    status ENUM('pending', 'sending', 'success') NOT NULL DEFAULT 'pending',
    attempts INT NOT NULL DEFAULT 0,
    risk_json LONGTEXT NOT NULL,
    message TEXT NULL,
    payload_json LONGTEXT NULL,
    error TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_attempt_at DATETIME NULL,
    sent_at DATETIME NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_quiet_window_alert (window_key, store_id, alert_date, fingerprint),
    KEY idx_quiet_pending (status, id),
    KEY idx_quiet_window (window_key),
    CONSTRAINT fk_quiet_alert_store FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS chat_archive_runs (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    run_key VARCHAR(128) NOT NULL,
    run_date DATE NOT NULL,
    trigger_type ENUM('scheduled', 'manual') NOT NULL,
    chat_id VARCHAR(128) NOT NULL DEFAULT '',
    window_start DATETIME NOT NULL,
    window_end DATETIME NOT NULL,
    status ENUM('running', 'success', 'failed') NOT NULL DEFAULT 'running',
    attempts INT NOT NULL DEFAULT 1,
    message_count INT NOT NULL DEFAULT 0,
    category_counts_json LONGTEXT NULL,
    doc_token VARCHAR(128) NOT NULL DEFAULT '',
    doc_url VARCHAR(500) NOT NULL DEFAULT '',
    bitable_app_token VARCHAR(128) NOT NULL DEFAULT '',
    bitable_table_id VARCHAR(128) NOT NULL DEFAULT '',
    bitable_url VARCHAR(500) NOT NULL DEFAULT '',
    error TEXT NULL,
    started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_chat_archive_run_key (run_key),
    KEY idx_chat_archive_run_date (run_date, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS app_settings (
    setting_key VARCHAR(64) NOT NULL,
    setting_value TEXT NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (setting_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS simulation_ticks (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tick_at DATETIME(3) NOT NULL,
    stores_count INT NOT NULL DEFAULT 0,
    readings_count INT NOT NULL DEFAULT 0,
    alarm_count INT NOT NULL DEFAULT 0,
    complaint_count INT NOT NULL DEFAULT 0,
    check_count INT NOT NULL DEFAULT 0,
    status ENUM('success', 'failed') NOT NULL DEFAULT 'success',
    message VARCHAR(500) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_simulation_ticks_at (tick_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
