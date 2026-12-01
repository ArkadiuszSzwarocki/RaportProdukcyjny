"""Repository for MasterAdmin foil loss overrides and notes on pallet production reports."""
from __future__ import annotations

from datetime import datetime

from app.core.database import get_table_name


def _fmt_dt(val) -> str:
    if not val:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d %H:%M')
    return str(val)[:16]


class PalletReportFoilLossRepository:
    """Pure SQL access for raport_palet_strata_folii_korekty and _opisy."""

    @staticmethod
    def ensure_table(cursor) -> None:
        """Create override & notes tables lazily and ensure updated_by_name column exists."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_korekty (
                id INT AUTO_INCREMENT PRIMARY KEY,
                linia VARCHAR(16) NOT NULL,
                plan_id INT NOT NULL,
                strata_szt INT NOT NULL,
                updated_by VARCHAR(100) NOT NULL,
                updated_by_name VARCHAR(150) NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uq_raport_strata_linia_plan (linia, plan_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        try:
            cursor.execute(
                """
                SELECT 1
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'raport_palet_strata_folii_korekty'
                  AND COLUMN_NAME = 'updated_by_name'
                LIMIT 1
                """
            )
            if not cursor.fetchone():
                cursor.execute(
                    "ALTER TABLE raport_palet_strata_folii_korekty "
                    "ADD COLUMN updated_by_name VARCHAR(150) NULL AFTER updated_by"
                )
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_opisy (
                id INT AUTO_INCREMENT PRIMARY KEY,
                linia VARCHAR(16) NOT NULL,
                plan_id INT NOT NULL,
                opis TEXT NOT NULL,
                created_by VARCHAR(100) NOT NULL,
                created_by_name VARCHAR(150) NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_raport_strata_opisy_linia_plan (linia, plan_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

    @staticmethod
    def resolve_user_full_name(cursor, user_login: str, user_id=None) -> str:
        """Resolve logged-in user's full name (imie_nazwisko) from pracownicy."""
        login_clean = str(user_login or '').strip()
        uid_int = None
        if user_id not in (None, ''):
            try:
                uid_int = int(user_id)
            except (TypeError, ValueError):
                uid_int = None

        try:
            if uid_int is not None:
                cursor.execute(
                    """
                    SELECT p.imie_nazwisko
                    FROM uzytkownicy u
                    LEFT JOIN pracownicy p ON p.id = u.pracownik_id
                    WHERE u.id = %s OR LOWER(u.login) = LOWER(%s)
                    ORDER BY (u.id = %s) DESC
                    LIMIT 1
                    """,
                    (uid_int, login_clean, uid_int),
                )
            else:
                cursor.execute(
                    """
                    SELECT p.imie_nazwisko
                    FROM uzytkownicy u
                    LEFT JOIN pracownicy p ON p.id = u.pracownik_id
                    WHERE LOWER(u.login) = LOWER(%s)
                    LIMIT 1
                    """,
                    (login_clean,),
                )
            row = cursor.fetchone()
            if row:
                full_name = (
                    row.get('imie_nazwisko') if isinstance(row, dict) else row[0]
                )
                if full_name and str(full_name).strip():
                    return str(full_name).strip()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        return login_clean or 'MasterAdmin'

    @staticmethod
    def fetch_overrides_for_plans(cursor, linia: str, plan_ids: list[int]) -> dict[int, dict]:
        """Return mapping plan_id -> override + notes metadata for the given production line."""
        if not plan_ids:
            return {}
        line_up = linia.upper()
        clean_ids = [int(pid) for pid in plan_ids]
        placeholders = ', '.join(['%s'] * len(clean_ids))
        result: dict[int, dict] = {}

        try:
            cursor.execute(
                f"""
                SELECT k.plan_id, k.strata_szt, k.updated_by,
                       COALESCE(NULLIF(k.updated_by_name, ''), p.imie_nazwisko, k.updated_by) AS updated_by_name,
                       k.updated_at
                FROM raport_palet_strata_folii_korekty k
                LEFT JOIN uzytkownicy u ON LOWER(u.login) = LOWER(k.updated_by)
                LEFT JOIN pracownicy p ON p.id = u.pracownik_id
                WHERE k.linia = %s AND k.plan_id IN ({placeholders})
                """,
                tuple([line_up, *clean_ids]),
            )
            rows = cursor.fetchall() or []
        except Exception:  # pylint: disable=broad-exception-caught
            cursor.execute(
                f"""
                SELECT plan_id, strata_szt, updated_by, updated_by AS updated_by_name, updated_at
                FROM raport_palet_strata_folii_korekty
                WHERE linia = %s AND plan_id IN ({placeholders})
                """,
                tuple([line_up, *clean_ids]),
            )
            rows = cursor.fetchall() or []

        for row in rows:
            if isinstance(row, dict):
                pid = int(row['plan_id'])
                updated_by = str(row.get('updated_by') or '')
                updated_by_name = str(row.get('updated_by_name') or updated_by)
                updated_at = row.get('updated_at')
                strata_val = int(row['strata_szt'])
            else:
                pid = int(row[0])
                strata_val = int(row[1])
                updated_by = str(row[2] or '')
                updated_by_name = str(row[3] or updated_by)
                updated_at = row[4]
            result[pid] = {
                'has_override': True,
                'strata_szt': strata_val,
                'updated_by': updated_by,
                'updated_by_name': updated_by_name,
                'updated_at': _fmt_dt(updated_at),
                'notes': [],
            }

        try:
            cursor.execute(
                f"""
                SELECT id, plan_id, opis, created_by, created_by_name, created_at
                FROM raport_palet_strata_folii_opisy
                WHERE linia = %s AND plan_id IN ({placeholders})
                ORDER BY created_at ASC, id ASC
                """,
                tuple([line_up, *clean_ids]),
            )
            note_rows = cursor.fetchall() or []
        except Exception:  # pylint: disable=broad-exception-caught
            note_rows = []

        for nrow in note_rows:
            if isinstance(nrow, dict):
                nid = int(nrow['id'])
                pid = int(nrow['plan_id'])
                opis = str(nrow.get('opis') or '')
                created_by = str(nrow.get('created_by') or '')
                created_by_name = str(nrow.get('created_by_name') or created_by)
                created_at = _fmt_dt(nrow.get('created_at'))
            else:
                nid = int(nrow[0])
                pid = int(nrow[1])
                opis = str(nrow[2] or '')
                created_by = str(nrow[3] or '')
                created_by_name = str(nrow[4] or created_by)
                created_at = _fmt_dt(nrow[5])

            entry = result.setdefault(
                pid,
                {
                    'has_override': False,
                    'strata_szt': None,
                    'updated_by': '',
                    'updated_by_name': '',
                    'updated_at': '',
                    'notes': [],
                },
            )
            entry['notes'].append(
                {
                    'id': nid,
                    'opis': opis,
                    'created_by': created_by,
                    'created_by_name': created_by_name,
                    'created_at': created_at,
                }
            )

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
        user_full_name: str,
    ) -> str:
        """Insert or update a MasterAdmin foil loss override and return formatted timestamp."""
        now_dt = datetime.now()
        cursor.execute(
            """
            INSERT INTO raport_palet_strata_folii_korekty
            (linia, plan_id, strata_szt, updated_by, updated_by_name, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                strata_szt = VALUES(strata_szt),
                updated_by = VALUES(updated_by),
                updated_by_name = VALUES(updated_by_name),
                updated_at = VALUES(updated_at)
            """,
            (linia.upper(), int(plan_id), int(strata_szt), user_login, user_full_name, now_dt),
        )
        return _fmt_dt(now_dt)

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

    @staticmethod
    def add_note(
        cursor,
        *,
        linia: str,
        plan_id: int,
        opis: str,
        user_login: str,
        user_full_name: str,
    ) -> dict:
        """Insert a description entry for foil loss and return serialized note."""
        now_dt = datetime.now()
        cursor.execute(
            """
            INSERT INTO raport_palet_strata_folii_opisy
            (linia, plan_id, opis, created_by, created_by_name, created_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (linia.upper(), int(plan_id), opis, user_login, user_full_name, now_dt),
        )
        return {
            'id': int(cursor.lastrowid),
            'opis': opis,
            'created_by': user_login,
            'created_by_name': user_full_name,
            'created_at': _fmt_dt(now_dt),
        }

    @staticmethod
    def delete_note(cursor, note_id: int) -> bool:
        """Delete a single description entry by id."""
        cursor.execute(
            "DELETE FROM raport_palet_strata_folii_opisy WHERE id = %s",
            (int(note_id),),
        )
        return bool(cursor.rowcount)
