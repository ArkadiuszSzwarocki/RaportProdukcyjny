from datetime import datetime
import logging
import math
from flask import g, has_request_context
from app.db import get_db_connection, get_table_name
from app.services.warehouse_v2.pallet_status_service import PalletStatusService

logger = logging.getLogger(__name__)


def _parse_strict_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if text.isdigit():
        parsed = int(text)
        return parsed if parsed > 0 else None
    return None


def _find_locked_pallet(cursor, table, qty_col, pallet_id, target_sscc):
    """Fetch `(id, qty, nr_palety)` with `FOR UPDATE` without unsafe `INT = VARCHAR` OR coercion."""
    strict_id = _parse_strict_int(pallet_id)
    if strict_id is not None:
        cursor.execute(
            f"SELECT id, {qty_col}, nr_palety FROM {table} WHERE id = %s FOR UPDATE",
            (strict_id,),
        )
        row = cursor.fetchone()
        if row:
            return row

    lookup_code = (str(target_sscc).strip() if target_sscc else str(pallet_id or '').strip())
    if lookup_code:
        cursor.execute(
            f"SELECT id, {qty_col}, nr_palety FROM {table} WHERE nr_palety = %s FOR UPDATE",
            (lookup_code,),
        )
        return cursor.fetchone()
    return None


class PalletModificationService:
    @staticmethod
    def rename_pallet(pallet_id, pallet_type, new_name, worker_login, linia='PSD'):
        """Rename product on a raw material or packaging pallet."""
        clean_name = str(new_name or '').strip()
        if not clean_name:
            return False, "Podaj niepustą nazwę produktu."

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
            else:
                return False, "Nie można zmienić nazwy wyrobu gotowego."

            cursor.execute(f"SELECT id, nazwa FROM {table} WHERE id = %s FOR UPDATE", (pallet_id,))
            current = cursor.fetchone()
            if not current:
                conn.rollback()
                return False, "Paleta nie istnieje."

            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                require_no_history(cursor, pallet_id)

            cursor.execute(f"UPDATE {table} SET nazwa = %s WHERE id = %s", (clean_name, pallet_id))
            cursor.execute(
                """
                INSERT INTO palety_historia (paleta_id, linia, typ_palety, akcja, komentarz, user_login)
                VALUES (%s, %s, %s, 'ZMIANA_NAZWY', %s, %s)
                """,
                (pallet_id, linia, pallet_type.lower(), f"Zmiana nazwy: {current[1]} -> {clean_name}", worker_login),
            )
            conn.commit()
            return True, "Nazwa zaktualizowana."
        except Exception as exc:
            conn.rollback()
            logger.exception("Error in rename_pallet(%s): %s", pallet_id, exc)
            return False, str(exc)
        finally:
            conn.close()

    @staticmethod
    def update_weight(pallet_id, pallet_type, new_weight, worker_login, linia='PSD', sscc=None):
        """Update pallet weight or amount safely under row lock. If 0 or less, pallet is archived."""
        try:
            new_weight = float(new_weight)
        except (TypeError, ValueError):
            return False, 'Podaj prawidłową wartość liczbową.'

        if not math.isfinite(new_weight) or new_weight < 0:
            return False, 'Podaj nieujemną, skończoną ilość.'
        if new_weight <= 0:
            return PalletStatusService.archive_pallet(pallet_id, pallet_type, worker_login, linia)

        new_weight = round(new_weight, 3)
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            p_type_norm = str(pallet_type or '').strip().lower()
            if 'surow' in p_type_norm:
                table = get_table_name('magazyn_surowce', linia)
                col = 'stan_magazynowy'
            elif 'opakow' in p_type_norm:
                table = get_table_name('magazyn_opakowania', linia)
                col = 'stan_magazynowy'
            elif 'dodat' in p_type_norm:
                table = 'magazyn_dodatki'
                col = 'stan_magazynowy'
            else:
                table = get_table_name('magazyn_palety', linia)
                col = 'waga_netto'

            target_sscc = str(sscc).strip() if sscc else None
            locked = _find_locked_pallet(cursor, table, col, pallet_id, target_sscc)

            if locked and 'opakow' in p_type_norm:
                from app.services.folio.stock_guards import require_unassigned, require_nested_balance
                require_unassigned(cursor, locked[0])
                require_nested_balance(cursor, locked[0], new_weight)

            if not locked and has_request_context() and getattr(g, 'warehouse_resource', None):
                conn.rollback()
                return False, 'Paleta nie istnieje w zweryfikowanym magazynie.'

            if not locked and not any(k in p_type_norm for k in ('surow', 'opakow', 'dodat')):
                buf_tbl = 'palety_workowanie' if str(linia).upper() == 'PSD' else 'palety_agro'
                b_row = _find_locked_pallet(cursor, buf_tbl, 'waga', pallet_id, target_sscc)
                if not b_row:
                    alt_buf = 'palety_agro' if buf_tbl == 'palety_workowanie' else 'palety_workowanie'
                    b_row = _find_locked_pallet(cursor, alt_buf, 'waga', pallet_id, target_sscc)
                    if b_row:
                        buf_tbl = alt_buf
                        linia = 'AGRO' if alt_buf == 'palety_agro' else 'PSD'
                if b_row:
                    p_real_id, raw_old_w, p_nr = b_row[0], b_row[1], b_row[2]
                    old_weight = float(raw_old_w or 0.0)
                    cursor.execute(
                        f"UPDATE {buf_tbl} SET waga = %s, waga_brutto = %s + COALESCE(tara, 0) WHERE id = %s",
                        (new_weight, new_weight, p_real_id),
                    )
                    cursor.execute(
                        """
                        INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login)
                        VALUES (%s, %s, %s, 'wyrob_gotowy', 'KOREKTA_WAGI', %s, %s)
                        """,
                        (p_real_id, p_nr, linia, f"Ręczna zmiana wagi w buforze: {old_weight} -> {new_weight} kg", worker_login),
                    )
                    conn.commit()
                    return True, f"Waga została zaktualizowana ({old_weight} -> {new_weight} kg)."

            if not locked:
                conn.rollback()
                return False, f"Błąd: Paleta o ID {pallet_id} nie istnieje."

            real_id = locked[0]
            old_weight = float(locked[1]) if locked[1] is not None else 0.0
            nr_p = locked[2] or target_sscc

            cursor.execute(f"UPDATE {table} SET {col} = %s WHERE id = %s", (new_weight, real_id))
            cursor.execute(
                """
                INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login)
                VALUES (%s, %s, %s, %s, 'KOREKTA_WAGI', %s, %s)
                """,
                (real_id, nr_p, linia, pallet_type.lower(), f"Ręczna zmiana wagi: {old_weight} -> {new_weight}", worker_login),
            )

            conn.commit()
            return True, f"Waga zaktualizowana pomyślnie na {new_weight}."
        except Exception as exc:
            conn.rollback()
            logger.exception("Error in update_weight(%s): %s", pallet_id, exc)
            return False, str(exc)
        finally:
            conn.close()

    @staticmethod
    def return_pallet_to_raw(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Return a finished good pallet back to raw materials (OSIP) preserving SSCC and batch traceability."""
        if pallet_type != 'Wyrób Gotowy':
            return False, "Tylko wyroby gotowe można zwrócić jako surowiec."

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_pal = get_table_name('magazyn_palety', linia)
            table_sur = get_table_name('magazyn_surowce', linia)

            cursor.execute(
                f"""
                SELECT id, produkt, waga_netto, nr_palety, nr_partii,
                       data_produkcji, data_przydatnosci, typ_opakowania, lokalizacja
                FROM {table_pal}
                WHERE id = %s
                FOR UPDATE
                """,
                (pallet_id,),
            )
            pal = cursor.fetchone()
            if not pal:
                conn.rollback()
                return False, "Paleta nie znaleziona."

            waga = round(float(pal.get('waga_netto') or 0.0), 3)
            if waga <= 0:
                conn.rollback()
                return False, "Paleta ma zerową wagę i została już rozchodowana."

            nazwa = pal.get('produkt') or 'Surowiec ze zwrotu'
            nr_pal = pal.get('nr_palety')
            source_loc = pal.get('lokalizacja') or 'MGW01'
            lokalizacja = 'OSIP'

            cursor.execute(f"UPDATE {table_pal} SET waga_netto = 0 WHERE id = %s", (pallet_id,))

            cursor.execute(
                f"""
                INSERT INTO {table_sur} (
                    nazwa, stan_magazynowy, lokalizacja, nr_palety,
                    nr_partii, data_produkcji, data_przydatnosci, typ_opakowania
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    nazwa,
                    waga,
                    lokalizacja,
                    nr_pal,
                    pal.get('nr_partii'),
                    pal.get('data_produkcji'),
                    pal.get('data_przydatnosci'),
                    pal.get('typ_opakowania') or 'bags',
                ),
            )
            new_sur_id = cursor.lastrowid

            table_ruch = get_table_name('magazyn_ruch', linia)
            now_dt = datetime.now()
            comment = f"Zwrot palety {nr_pal or pallet_id} ({nazwa}) jako surowiec do {lokalizacja}"
            cursor.execute(
                f"""
                INSERT INTO {table_ruch}
                (surowiec_id, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, komentarz)
                VALUES (%s, 'ZWROT_Z_CZYSZCZENIA', %s, %s, 'POTWIERDZONE', %s, %s, %s)
                """,
                (new_sur_id, waga, waga, worker_login, now_dt, comment),
            )
            cursor.execute(
                """
                INSERT INTO palety_historia (
                    paleta_id, nr_palety, linia, typ_palety, akcja,
                    lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login
                ) VALUES (%s, %s, %s, 'surowiec', 'ZWROT_Z_WYROBU', %s, %s, %s, %s)
                """,
                (new_sur_id, nr_pal, linia, source_loc, lokalizacja, comment, worker_login),
            )

            conn.commit()
            return True, f"Paleta {nr_pal or ''} zwrócona jako surowiec ({waga} kg) do {lokalizacja}."
        except Exception as exc:
            conn.rollback()
            logger.exception("Error in return_pallet_to_raw(%s): %s", pallet_id, exc)
            return False, str(exc)
        finally:
            conn.close()
