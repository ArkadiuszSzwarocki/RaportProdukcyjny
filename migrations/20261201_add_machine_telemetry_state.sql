-- Shared real-time MQTT machine telemetry state across Gunicorn workers and daemon processes
CREATE TABLE IF NOT EXISTS machine_telemetry_state (
    id INT PRIMARY KEY,
    payload_json LONGTEXT NOT NULL,
    broker_connected BOOLEAN NOT NULL DEFAULT 0,
    last_update_ts DOUBLE NOT NULL DEFAULT 0,
    writer_pid VARCHAR(64) NOT NULL DEFAULT '',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
