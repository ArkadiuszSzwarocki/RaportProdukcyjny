"""Repository for MasterAdmin foil loss overrides on pallet production reports."""
from __future__ import annotations

from app.core.database import get_table_name


class PalletReportFoilLossRepository:
    """Pure SQL access for raport_palet_strata_folii_korekty."""

    @staticmethod
    def ensure_table(cursor) -> None:
        """Create override table lazily if migration has not run yet."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_korekty (
                id INT AUTO_INCREMENT PRIMARY KEY,
                linia VARCHAR(16) NOT NULL,
                plan_id INT NOT NULL,
                strata_szt INT NOT NULL,
                updated_by VARCHAR(100) NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uq_raport_strata_linia_plan (linia, plan_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

    @staticmethod
    def fetch_overrides_for_plans(cursor, linia: str, plan_ids: list[int]) -> dict[int, dict]:
        """Return mapping plan_id -> override metadata for the given production line."""
        if not plan_ids:
            return {}
        placeholders = ', '.join(['%s'] * len(plan_ids))
        cursor.execute(
            f"""
            SELECT plan_id, strata_szt, updated_by, updated_at
            FROM raport_palet_strata_folii_korekty
            WHERE linia = %s AND plan_id IN ({placeholders})
            """,
            tuple([linia.upper(), *[int(pid) for pid in plan_ids]]),
        )
        rows = cursor.fetchall() or []
        result: dict[int, dict] = {}
        for row in rows:
            if isinstance(row, dict):
                pid = int(row['plan_id'])
                result[pid] = {
                    'strata_szt': int(row['strata_szt']),
                    'updated_by': str(row.get('updated_by') or ''),
                    'updated_at': row.get('updated_at'),
                }
            else:
                pid = int(row[0])
                result[pid] = {
                    'strata_szt': int(row[1]),
                    'updated_by': str(row[2] or ''),
                    'updated_at': row[3],
                }
        return result

    @staticmethod
    def plan_exists(cursor, linia: str, plan_id: int) -> bool:
        """Return True when plan_id exists in the line's production plan table."""
        table_plan = get_table_name('plan_produkcji', linia)
        cursor.execute(f"SELECT 1 FROM {table_plan} WHERE id = %s LIMIT 1", (int(plan_id),))
        return cursor.fetchone() is not None

    @staticmethod
    def upsert_override(
        cursor,
        *,
        linia: str,
        plan_id: int,
        strata_szt: int,
        user_login: str,
    ) -> None:
        """Insert or update a MasterAdmin foil loss override."""
        cursor.execute(
            """
            INSERT INTO raport_palet_strata_folii_korekty
            (linia, plan_id, strata_szt, updated_by, updated_at)
            VALUES (%s, %s, %s, %s, NOW())
            ON DUPLICATE KEY UPDATE
                strata_szt = VALUES(strata_szt),
                updated_by = VALUES(updated_by),
                updated_at = NOW()
            """,
            (linia.upper(), int(plan_id), int(strata_szt), user_login),
        )

    @staticmethod
    def delete_override(cursor, *, linia: str, plan_id: int) -> None:
        """Remove manual override so report falls back to automatic loss calculation."""
        cursor.execute(
            """
            DELETE FROM raport_palet_strata_folii_korekty
            WHERE linia = %s AND plan_id = %s
            """,
            (linia.upper(), int(plan_id)),
        )
