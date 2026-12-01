"""CQRS read-side query for loading shared MQTT telemetry snapshots across workers."""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from copy import deepcopy

from app.core.database import get_db_connection
from app.repositories.machine_telemetry_state_repository import (
    MachineTelemetryStateRepository,
)

_DEFAULT_CACHE_TTL_SECONDS = 0.75
_CACHE_LOCK = threading.Lock()
_CACHE_STATE: dict = {"snapshot": None, "cached_at": 0.0}


class MachineTelemetryStateQueries:  # pylint: disable=too-few-public-methods
    """Read-only cached access to the shared MySQL machine telemetry snapshot."""

    @staticmethod
    def get_shared_snapshot(max_cache_age_sec: float = _DEFAULT_CACHE_TTL_SECONDS) -> dict | None:
        """Return the latest shared telemetry snapshot using a short per-worker TTL cache."""
        if os.getenv("PYTEST_CURRENT_TEST"):
            return None

        now_mono = time.monotonic()
        with _CACHE_LOCK:
            cached = _CACHE_STATE["snapshot"]
            age = now_mono - _CACHE_STATE["cached_at"]
            if cached is not None and age < max_cache_age_sec:
                return deepcopy(cached)

        conn = None
        parsed: dict | None = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            row = MachineTelemetryStateRepository.fetch_snapshot(cursor)
            if row and row.get("payload_json"):
                candidate = json.loads(row["payload_json"])
                if isinstance(candidate, dict):
                    parsed = candidate
        except Exception:  # pylint: disable=broad-exception-caught
            return None
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()

        with _CACHE_LOCK:
            _CACHE_STATE["snapshot"] = deepcopy(parsed) if parsed is not None else None
            _CACHE_STATE["cached_at"] = time.monotonic()

        return parsed
