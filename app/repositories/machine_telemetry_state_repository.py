"""Repository for shared real-time machine telemetry snapshots stored in MySQL."""
from __future__ import annotations


class MachineTelemetryStateRepository:
    """Data-access layer for the single-row shared MQTT telemetry state table."""

    TABLE_NAME = "machine_telemetry_state"
    SINGLETON_ROW_ID = 1

    @staticmethod
    def ensure_table(cursor) -> None:
        """Create the shared telemetry state table if it does not exist yet."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS machine_telemetry_state (
                id INT PRIMARY KEY,
                payload_json LONGTEXT NOT NULL,
                broker_connected BOOLEAN NOT NULL DEFAULT 0,
                last_update_ts DOUBLE NOT NULL DEFAULT 0,
                writer_pid VARCHAR(64) NOT NULL DEFAULT '',
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

    @staticmethod
    def upsert_snapshot(
        cursor,
        *,
        payload_json: str,
        broker_connected: bool,
        last_update_ts: float,
        writer_pid: str,
    ) -> None:
        """Insert or update the singleton shared telemetry snapshot row."""
        cursor.execute(
            """
            INSERT INTO machine_telemetry_state (
                id, payload_json, broker_connected, last_update_ts, writer_pid
            )
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                payload_json = VALUES(payload_json),
                broker_connected = VALUES(broker_connected),
                last_update_ts = VALUES(last_update_ts),
                writer_pid = VALUES(writer_pid)
            """,
            (
                MachineTelemetryStateRepository.SINGLETON_ROW_ID,
                payload_json,
                1 if broker_connected else 0,
                float(last_update_ts or 0.0),
                str(writer_pid or "")[:64],
            ),
        )

    @staticmethod
    def fetch_snapshot(cursor) -> dict | None:
        """Fetch the latest persisted telemetry snapshot row."""
        cursor.execute(
            """
            SELECT payload_json, broker_connected, last_update_ts, writer_pid, updated_at
            FROM machine_telemetry_state
            WHERE id = %s
            LIMIT 1
            """,
            (MachineTelemetryStateRepository.SINGLETON_ROW_ID,),
        )
        return cursor.fetchone()
