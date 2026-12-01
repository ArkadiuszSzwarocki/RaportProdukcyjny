"""CQRS write-side command for persisting live MQTT telemetry snapshots to MySQL."""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time

from app.core.database import get_db_connection
from app.repositories.machine_telemetry_state_repository import (
    MachineTelemetryStateRepository,
)

_MIN_WRITE_INTERVAL_SECONDS = 0.5
_WRITE_LOCK = threading.Lock()
_WRITE_STATE = {"last_monotonic": 0.0, "table_ensured": False}


class MachineTelemetryStateCommand:  # pylint: disable=too-few-public-methods
    """Persist throttled MQTT telemetry snapshots for cross-worker visibility."""

    @staticmethod
    def persist_snapshot(snapshot: dict, *, force: bool = False) -> bool:
        """Persist the latest telemetry snapshot unless throttled or in test mode."""
        if os.getenv("PYTEST_CURRENT_TEST"):
            return False

        now_mono = time.monotonic()
        with _WRITE_LOCK:
            elapsed = now_mono - _WRITE_STATE["last_monotonic"]
            if not force and elapsed < _MIN_WRITE_INTERVAL_SECONDS:
                return False
            _WRITE_STATE["last_monotonic"] = now_mono

        try:
            payload_json = json.dumps(snapshot, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return False

        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            if not _WRITE_STATE["table_ensured"]:
                MachineTelemetryStateRepository.ensure_table(cursor)
                _WRITE_STATE["table_ensured"] = True
            MachineTelemetryStateRepository.upsert_snapshot(
                cursor,
                payload_json=payload_json,
                broker_connected=bool(snapshot.get("broker_connected", False)),
                last_update_ts=float(snapshot.get("last_update") or 0.0),
                writer_pid=f"{os.getpid()}",
            )
            conn.commit()
            return True
        except Exception:  # pylint: disable=broad-exception-caught
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.rollback()
            return False
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()
