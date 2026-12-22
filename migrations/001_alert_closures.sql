CREATE TABLE IF NOT EXISTS alert_closures (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    closure_key VARCHAR(191) NOT NULL,
    alert_id BIGINT UNSIGNED NULL,
    alert_key VARCHAR(191) NOT NULL,
    store_id BIGINT UNSIGNED NOT NULL,
    device_id VARCHAR(64) NULL,
    alert_type ENUM('cold_chain_temperature','expiry','store_check','complaint','other')
        NOT NULL DEFAULT 'other',
    alert_level ENUM('medium','high','severe') NOT NULL,
    detected_at DATETIME NOT NULL,
    assigned_at DATETIME NULL,
    handled_at DATETIME NULL,
    closed_at DATETIME NULL,
    handler_name VARCHAR(64) NULL,
    handler_open_id VARCHAR(128) NULL,
    handler_role VARCHAR(64) NULL,
    action_taken VARCHAR(512) NULL,
    action_category ENUM('inspection','repair','replacement','process_fix','training','other') NULL,
    root_cause VARCHAR(512) NULL,
    closure_status ENUM('open','assigned','handling','pending_review','closed','cancelled')
        NOT NULL DEFAULT 'open',
    closure_duration_minutes INT UNSIGNED
        GENERATED ALWAYS AS (
            CASE WHEN closed_at IS NULL THEN NULL
                 ELSE TIMESTAMPDIFF(MINUTE, detected_at, closed_at) END
        ) STORED,
    reviewer_name VARCHAR(64) NULL,
    reviewed_at DATETIME NULL,
    review_result ENUM('accepted','rejected','rework') NULL,
    evidence_ref VARCHAR(255) NULL,
    evidence_json JSON NULL,
    data_source ENUM('mock','real') NOT NULL DEFAULT 'mock',
    quality_flags JSON NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_alert_closures_key (closure_key),
    KEY idx_alert_closures_alert (alert_key),
    KEY idx_alert_closures_store_time (store_id, detected_at),
    KEY idx_alert_closures_status_time (closure_status, detected_at),
    KEY idx_alert_closures_type_level (alert_type, alert_level),
    CONSTRAINT fk_alert_closures_store
        FOREIGN KEY (store_id) REFERENCES stores (id) ON DELETE CASCADE,
    CONSTRAINT fk_alert_closures_alert
        FOREIGN KEY (alert_id) REFERENCES realtime_alerts (id) ON DELETE SET NULL,
    CONSTRAINT chk_alert_closures_time_order CHECK (
        (assigned_at IS NULL OR assigned_at >= detected_at)
        AND (handled_at IS NULL OR assigned_at IS NOT NULL)
        AND (handled_at IS NULL OR handled_at >= assigned_at)
        AND (closed_at IS NULL OR handled_at IS NOT NULL)
        AND (closed_at IS NULL OR closed_at >= handled_at)
    ),
    CONSTRAINT chk_alert_closures_closed_complete CHECK (
        closure_status <> 'closed' OR (
            closed_at IS NOT NULL
            AND handler_name IS NOT NULL
            AND action_taken IS NOT NULL
            AND reviewed_at IS NOT NULL
            AND review_result IS NOT NULL
            AND review_result = 'accepted'
        )
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER
VIEW v_alert_closure_evidence AS
SELECT
    closure_key,
    alert_id,
    alert_key,
    store_id,
    device_id,
    alert_type,
    alert_level,
    detected_at,
    assigned_at,
    handled_at,
    closed_at,
    handler_role,
    CONCAT('handler:', SHA2(COALESCE(handler_open_id, handler_name, ''), 256)) AS handler_ref,
    action_taken,
    action_category,
    root_cause,
    closure_status,
    closure_duration_minutes,
    reviewed_at,
    review_result,
    CONCAT('reviewer:', SHA2(COALESCE(reviewer_name, ''), 256)) AS reviewer_ref,
    evidence_ref,
    evidence_json,
    data_source,
    quality_flags,
    created_at,
    updated_at
FROM alert_closures;

INSERT INTO alert_closures (
    closure_key, alert_id, alert_key, store_id, alert_type, alert_level,
    detected_at, closure_status, evidence_ref, data_source
)
SELECT
    SHA2(CONCAT('backfill:', ra.alert_key), 256),
    ra.id,
    ra.alert_key,
    ra.store_id,
    'other',
    CASE WHEN ra.level = 'low' THEN 'medium' ELSE ra.level END,
    ra.created_at,
    'open',
    CONCAT('realtime_alerts:', ra.id),
    'real'
FROM realtime_alerts ra
LEFT JOIN alert_closures ac ON ac.alert_key = ra.alert_key
WHERE ac.id IS NULL;
