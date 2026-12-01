import re

from app.db import get_db_connection

DEFAULT_RACK_DIMENSIONS: dict[str, tuple[int, int]] = {
    'R01': (10, 3),
    'R02': (10, 3),
    'R03': (10, 3),
    'R04': (6, 3),
    'R05': (4, 4),
    'R06': (5, 5),
    'R07': (11, 4),
    'R09': (4, 6),
}

_RACK_PREFIX_RE = re.compile(r'^R\d{2,3}$')


def _parse_optional_dim(val, min_val: int = 1, max_val: int = 99) -> int | None:
    if val in (None, ''):
        return None
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        raise ValueError('Wymiary regału muszą być liczbami całkowitymi.') from None
    if parsed < min_val or parsed > max_val:
        raise ValueError(f'Wymiary regału muszą mieścić się w zakresie {min_val}–{max_val}.')
    return parsed


class SettingsRepository:
    @staticmethod
    def ensure_rack_dimension_columns(cur) -> None:
        """Idempotently ensure kolumny/poziomy columns exist and seed default rack dimensions."""
        try:
            cur.execute(
                """
                SELECT COLUMN_NAME
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'magazyn_dozwolone_lokalizacje'
                  AND COLUMN_NAME IN ('kolumny', 'poziomy')
                """
            )
            existing = {
                (r['COLUMN_NAME'] if isinstance(r, dict) else r[0]).lower()
                for r in (cur.fetchall() or [])
            }
            if 'kolumny' not in existing:
                cur.execute(
                    "ALTER TABLE magazyn_dozwolone_lokalizacje "
                    "ADD COLUMN kolumny INT NULL DEFAULT NULL AFTER opis"
                )
            if 'poziomy' not in existing:
                cur.execute(
                    "ALTER TABLE magazyn_dozwolone_lokalizacje "
                    "ADD COLUMN poziomy INT NULL DEFAULT NULL AFTER kolumny"
                )
            for rack_code, (cols, rows) in DEFAULT_RACK_DIMENSIONS.items():
                cur.execute(
                    """
                    UPDATE magazyn_dozwolone_lokalizacje
                    SET kolumny = COALESCE(kolumny, %s),
                        poziomy = COALESCE(poziomy, %s)
                    WHERE UPPER(nazwa) = %s AND (kolumny IS NULL OR poziomy IS NULL)
                    """,
                    (cols, rows, rack_code),
                )
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    @staticmethod
    def get_allowed_locations():
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            SettingsRepository.ensure_rack_dimension_columns(cur)
            conn.commit()
            cur.execute("SELECT * FROM magazyn_dozwolone_lokalizacje ORDER BY nazwa ASC")
            rows = cur.fetchall() or []
            for row in rows:
                nazwa_up = str(row.get('nazwa') or '').strip().upper()
                row['is_rack'] = bool(
                    _RACK_PREFIX_RE.match(nazwa_up)
                    or (row.get('kolumny') is not None and row.get('poziomy') is not None)
                )
            return rows
        finally:
            conn.close()

    @staticmethod
    def get_rack_dimensions_map() -> dict[str, list[int]]:
        """Return {rack_prefix: [kolumny, poziomy]} from DB, falling back to defaults."""
        result = {k: [v[0], v[1]] for k, v in DEFAULT_RACK_DIMENSIONS.items()}
        try:
            conn = get_db_connection()
        except Exception:  # pylint: disable=broad-exception-caught
            return result
        try:
            cur = conn.cursor(dictionary=True)
            SettingsRepository.ensure_rack_dimension_columns(cur)
            conn.commit()
            cur.execute(
                """
                SELECT nazwa, kolumny, poziomy
                FROM magazyn_dozwolone_lokalizacje
                WHERE kolumny IS NOT NULL AND poziomy IS NOT NULL
                """
            )
            for row in cur.fetchall() or []:
                code = str(row.get('nazwa') or '').strip().upper()
                if not code:
                    continue
                cols = int(row['kolumny'])
                rows = int(row['poziomy'])
                if cols >= 1 and rows >= 1:
                    result[code] = [cols, rows]
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        finally:
            conn.close()
        return result

    @staticmethod
    def add_allowed_location(nazwa: str, opis: str, kolumny=None, poziomy=None):
        cols = _parse_optional_dim(kolumny)
        rows = _parse_optional_dim(poziomy)
        nazwa_up = str(nazwa or '').strip().upper()
        if _RACK_PREFIX_RE.match(nazwa_up) and (cols is None or rows is None):
            default_cols, default_rows = DEFAULT_RACK_DIMENSIONS.get(nazwa_up, (10, 3))
            cols = cols if cols is not None else default_cols
            rows = rows if rows is not None else default_rows

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            SettingsRepository.ensure_rack_dimension_columns(cur)
            cur.execute(
                "INSERT INTO magazyn_dozwolone_lokalizacje (nazwa, opis, kolumny, poziomy) "
                "VALUES (%s, %s, %s, %s)",
                (nazwa_up, opis, cols, rows),
            )
            conn.commit()
            return True, "Lokalizacja dodana pomyślnie."
        except Exception as e:
            conn.rollback()
            if 'Duplicate entry' in str(e):
                return False, "Taka lokalizacja już istnieje."
            raise e
        finally:
            conn.close()

    @staticmethod
    def update_allowed_location(loc_id: int, opis=None, kolumny=None, poziomy=None):
        cols = _parse_optional_dim(kolumny)
        rows = _parse_optional_dim(poziomy)
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            SettingsRepository.ensure_rack_dimension_columns(cur)
            cur.execute("SELECT id, nazwa, opis FROM magazyn_dozwolone_lokalizacje WHERE id = %s", (int(loc_id),))
            existing = cur.fetchone()
            if not existing:
                return False, "Nie znaleziono wskazanej lokalizacji."
            new_opis = str(opis).strip() if opis is not None else (existing.get('opis') or '')
            cur.execute(
                "UPDATE magazyn_dozwolone_lokalizacje SET opis = %s, kolumny = %s, poziomy = %s WHERE id = %s",
                (new_opis, cols, rows, int(loc_id)),
            )
            conn.commit()
            return True, "Zapisano ustawienia lokalizacji."
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def delete_allowed_location(loc_id: int):
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute("DELETE FROM magazyn_dozwolone_lokalizacje WHERE id = %s", (loc_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_active_printers():
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute("SELECT id, nazwa, ip, lokalizacja, typ_drukarki FROM drukarki WHERE aktywna = 1 ORDER BY id ASC")
            return cur.fetchall() or []
        finally:
            conn.close()

    @staticmethod
    def get_printer_by_id(printer_id: int):
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute("SELECT id, nazwa, ip, lokalizacja, typ_drukarki FROM drukarki WHERE id = %s AND aktywna = 1", (printer_id,))
            return cur.fetchone()
        finally:
            conn.close()

    @staticmethod
    def get_default_printer_for_line(linia: str = 'AGRO'):
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            linia_clean = str(linia or '').strip().upper()
            if linia_clean == 'AGRO':
                cur.execute("""
                    SELECT id, nazwa, ip, lokalizacja, typ_drukarki
                    FROM drukarki
                    WHERE aktywna = 1
                    ORDER BY
                        CASE
                            WHEN LOWER(COALESCE(lokalizacja, '')) LIKE '%agro%' THEN 0
                            WHEN LOWER(COALESCE(nazwa, '')) LIKE '%agro%' THEN 1
                            WHEN LOWER(COALESCE(nazwa, '')) LIKE '%produkcja%' THEN 2
                            ELSE 3
                        END,
                        id ASC
                    LIMIT 1
                """)
            else:
                cur.execute("""
                    SELECT id, nazwa, ip, lokalizacja, typ_drukarki
                    FROM drukarki
                    WHERE aktywna = 1
                    ORDER BY
                        CASE
                            WHEN LOWER(COALESCE(lokalizacja, '')) LIKE '%psd%' THEN 0
                            WHEN LOWER(COALESCE(nazwa, '')) LIKE '%magazyn%' THEN 1
                            ELSE 2
                        END,
                        id ASC
                    LIMIT 1
                """)
            row = cur.fetchone()
            if not row:
                cur.execute("SELECT id, nazwa, ip, lokalizacja, typ_drukarki FROM drukarki WHERE aktywna = 1 ORDER BY id ASC LIMIT 1")
                row = cur.fetchone()
            return row
        finally:
            conn.close()
