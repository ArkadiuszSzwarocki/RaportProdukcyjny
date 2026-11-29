import logging
from app.db import get_db_connection, get_table_name
import datetime
import os
import re

logger = logging.getLogger(__name__)
_DODATEK_NAME_REGEX = re.compile(r'DODATEK')

def _normalize_tank_code(value):
    normalized = str(value or '').strip().upper()
    return normalized or None

def _classify_tank_zone(tank_code):
    normalized = _normalize_tank_code(tank_code)
    if not normalized:
        return 'BRAK'
    if normalized.startswith('BB'):
        return 'BB'
    if normalized.startswith('MZ'):
        return 'MZ'
    if normalized.startswith('KO'):
        return 'KO'
    return 'INNE'

def _is_additive_material(material_name, material_location=None):
    name = str(material_name or '').upper()
    location = str(material_location or '').upper()
    if location.startswith('DOD'):
        return True
    return bool(_DODATEK_NAME_REGEX.search(name))

def _get_auto_pallet_cooldown_seconds():
    """Return cooldown for auto pallet registration (seconds)."""
    raw_value = os.getenv('AGRO_AUTO_PALLET_COOLDOWN_SECONDS', '0')
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid AGRO_AUTO_PALLET_COOLDOWN_SECONDS=%r. Falling back to 0s.",
            raw_value,
        )
        return 0.0
    return max(0.0, parsed)

def _select_preferred_printer(cursor):
    """Pick production printer first, then fallback to any active printer."""
    cursor.execute(
        """
        SELECT id, nazwa, ip, lokalizacja
        FROM drukarki
        WHERE aktywna = 1
        ORDER BY
            CASE
                WHEN LOWER(COALESCE(nazwa, '')) LIKE '%zebra produkcja%' THEN 0
                WHEN LOWER(COALESCE(lokalizacja, '')) LIKE '%produk%' THEN 1
                ELSE 2
            END,
            id ASC
        LIMIT 1
        """
    )
    return cursor.fetchone()

def _sanitize_zpl_text(value, max_length=64):
    text = str(value or '')
    text = text.replace('^', ' ').replace('~', ' ')
    text = text.replace('\r', ' ').replace('\n', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    if max_length and len(text) > max_length:
        return text[:max_length]
    return text

def _format_quantity_label(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return '0'

    if abs(numeric - round(numeric)) < 1e-6:
        return str(int(round(numeric)))
    return f"{numeric:.2f}".rstrip('0').rstrip('.')

class AgroOpakowaniaRepository:
    @staticmethod
    def get_packaging_inventory(linia='Agro', conn=None):
            """Return packaging inventory rows from magazyn_opakowania."""
            table_opak = get_table_name('magazyn_opakowania', linia)
            own_conn = conn is None
            if own_conn:
                conn = get_db_connection()
            cursor = None
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute(
                    f"SELECT * FROM {table_opak} "
                    f"WHERE UPPER(COALESCE(lokalizacja, '')) NOT IN ('ZUZYTE', 'ZUŻYTE', 'ARCHIWUM', 'DO_ZWROTU') "
                    f"AND COALESCE(is_blocked, 0) = 0 AND stan_magazynowy > 0 "
                    f"ORDER BY CASE WHEN UPPER(COALESCE(lokalizacja, '')) IN ('LP01', 'MASZYNA') THEN 0 ELSE 1 END ASC, nazwa, id"
                )
                return cursor.fetchall()
            finally:
                if cursor is not None:
                    cursor.close()
                if own_conn:
                    conn.close()

    @staticmethod
    def create_packaging(nazwa, ilosc, lokalizacja=None, linia='Agro'):
            table_opak = get_table_name('magazyn_opakowania', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(f"INSERT INTO {table_opak} (nazwa, stan_magazynowy, lokalizacja) VALUES (%s, %s, %s)", (nazwa, ilosc, lokalizacja))
                conn.commit()
                return cursor.lastrowid
            finally:
                conn.close()

    @staticmethod
    def edit_packaging(record_id, nazwa=None, ilosc=None, lokalizacja=None, linia='Agro'):
            table_opak = get_table_name('magazyn_opakowania', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(f'SELECT nazwa,stan_magazynowy,lokalizacja FROM {table_opak} WHERE id=%s FOR UPDATE',(record_id,))
                current=cursor.fetchone()
                if not current:
                    return False
                from app.services.folio.stock_guards import require_unassigned,require_no_history
                require_unassigned(cursor,record_id)
                if ilosc is not None and float(ilosc) != float(current[1]):
                    raise ValueError('Zmianę ilości wykonaj przez inwentaryzację, aby zachować zapis korekty i autora.')
                if ((nazwa is not None and nazwa != current[0])
                        or (lokalizacja is not None and lokalizacja != current[2])):
                    require_no_history(cursor,record_id)
                updates = []
                params = []
                if nazwa is not None:
                    updates.append('nazwa = %s')
                    params.append(nazwa)
                if ilosc is not None:
                    updates.append('stan_magazynowy = %s')
                    params.append(ilosc)
                if lokalizacja is not None:
                    updates.append('lokalizacja = %s')
                    params.append(lokalizacja)
                if not updates:
                    return True
                params.append(record_id)
                q = f"UPDATE {table_opak} SET " + ', '.join(updates) + " WHERE id = %s"
                cursor.execute(q, tuple(params))
                conn.commit()
                return True
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    @staticmethod
    def delete_packaging(record_id, linia='Agro'):
            table_opak = get_table_name('magazyn_opakowania', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(f"SELECT id FROM {table_opak} WHERE id=%s FOR UPDATE", (record_id,))
                if not cursor.fetchone():
                    return False
                # Keep identities used by production history and nested roll barcodes.
                for query, params in (
                    ("SELECT id FROM agro_plan_opakowania WHERE opakowanie_id=%s LIMIT 1 FOR UPDATE", (record_id,)),
                    ("SELECT id FROM agro_workowanie_rozliczenie WHERE opakowanie_id=%s LIMIT 1 FOR UPDATE", (record_id,)),
                    ("SELECT id FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s OR lp01_opakowanie_id=%s LIMIT 1 FOR UPDATE", (record_id, record_id)),
                ):
                    cursor.execute(query, params)
                    if cursor.fetchone():
                        return False
                cursor.execute(f"DELETE FROM {table_opak} WHERE id = %s", (record_id,))
                conn.commit()
                return True
            finally:
                conn.close()

    @staticmethod
    def adjust_packaging_inventory(record_id, actual_qty, worker_login=None, linia='Agro'):
            from app.services.folio.stock_guards import require_unassigned,require_nested_balance,validate_packaging_quantity
            actual_qty=validate_packaging_quantity(actual_qty)
            table_opak = get_table_name('magazyn_opakowania', linia)
            # We will reuse magazyn_ruch for audit if available
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(f"SELECT stan_magazynowy FROM {table_opak} WHERE id = %s FOR UPDATE", (record_id,))
                row = cursor.fetchone()
                if not row:
                    return False
                old_qty = row[0]
                require_unassigned(cursor,record_id)
                require_nested_balance(cursor,record_id,actual_qty)
                delta = actual_qty - float(old_qty)
                cursor.execute(f"UPDATE {table_opak} SET stan_magazynowy = %s WHERE id = %s", (actual_qty, record_id))
                cursor.execute(
                    f"INSERT INTO {table_ruch} (surowiec_id, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, komentarz) VALUES (%s, 'INWENTARYZACJA', %s, %s, 'POTWIERDZONE', %s, %s, %s)",
                    (record_id, delta, actual_qty, worker_login, datetime.datetime.now(), f'Inwentaryzacja opakowania: {old_qty} -> {actual_qty}')
                )
                conn.commit()
                return True
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

