"""Service for the virtual inventory missing-pallets buffer (INW_BRAKI)."""
from __future__ import annotations

from datetime import datetime

from app.db import get_db_connection, get_table_name
from app.services.warehouse_history.movement_recorder import MovementRecorder

MISSING_BUFFER_LOCATION = 'INW_BRAKI'


def _fmt_dt(val) -> str:
    if not val:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d %H:%M')
    return str(val)[:16]


def _resolve_target_table(typ_palety: str, linia: str) -> tuple[str, str, str]:
    typ_low = str(typ_palety or '').strip().lower()
    linia_up = str(linia or 'PSD').strip().upper()
    if 'opakow' in typ_low:
        return get_table_name('magazyn_opakowania', linia_up), 'stan_magazynowy', 'nazwa'
    if 'gotow' in typ_low or typ_low in ('pal', 'wg'):
        return get_table_name('magazyn_palety', linia_up), 'waga_netto', 'produkt'
    return get_table_name('magazyn_surowce', linia_up), 'stan_magazynowy', 'nazwa'


class InventoryMissingBufferService:
    """Manage pallets quarantined in INW_BRAKI pending operator confirmation or archiving."""

    @staticmethod
    def count_missing_pallets() -> int:
        """Return total number of pallets currently sitting in INW_BRAKI."""
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            total = 0
            for table in ('magazyn_surowce', 'magazyn_opakowania', 'magazyn_palety', 'magazyn_palety_agro'):
                try:
                    cur.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE UPPER(COALESCE(lokalizacja, '')) = %s",
                        (MISSING_BUFFER_LOCATION,),
                    )
                    row = cur.fetchone()
                    total += int(row[0] or 0) if row else 0
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
            return total
        finally:
            conn.close()

    @staticmethod
    def _lookup_last_known_meta(cur, nr_palety: str, paleta_id: int) -> dict:
        """Find last known location, session, date, and operator before moving to INW_BRAKI."""
        clean_sscc = str(nr_palety or '').strip().upper()
        try:
            cur.execute(
                """
                SELECT lokalizacja_zrodlowa, data_ruchu, user_login, komentarz
                FROM palety_historia
                WHERE (UPPER(COALESCE(nr_palety, '')) = %s OR paleta_id = %s)
                  AND UPPER(COALESCE(lokalizacja_docelowa, '')) = %s
                  AND UPPER(COALESCE(lokalizacja_zrodlowa, '')) != %s
                ORDER BY id DESC
                LIMIT 1
                """,
                (clean_sscc, int(paleta_id), MISSING_BUFFER_LOCATION, MISSING_BUFFER_LOCATION),
            )
            hrow = cur.fetchone()
            if hrow:
                return {
                    'ostatnia_lokalizacja': str(hrow.get('lokalizacja_zrodlowa') or '').strip() or '—',
                    'data_przeniesienia': _fmt_dt(hrow.get('data_ruchu')),
                    'operator': str(hrow.get('user_login') or '').strip(),
                    'komentarz': str(hrow.get('komentarz') or '').strip(),
                }
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            cur.execute(
                """
                SELECT lokalizacja, data_wpisu, user_login, sesja_id
                FROM magazyn_inwentaryzacja_wpisy
                WHERE (UPPER(COALESCE(nr_palety, '')) = %s OR paleta_id = %s)
                  AND waga_faktyczna <= 0
                ORDER BY id DESC
                LIMIT 1
                """,
                (clean_sscc, int(paleta_id)),
            )
            wrow = cur.fetchone()
            if wrow:
                return {
                    'ostatnia_lokalizacja': str(wrow.get('lokalizacja') or '').strip() or '—',
                    'data_przeniesienia': _fmt_dt(wrow.get('data_wpisu')),
                    'operator': str(wrow.get('user_login') or '').strip(),
                    'komentarz': f"Sesja #{wrow.get('sesja_id')}",
                }
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        return {
            'ostatnia_lokalizacja': '—',
            'data_przeniesienia': '',
            'operator': '',
            'komentarz': '',
        }

    @staticmethod
    def list_missing_pallets() -> list[dict]:
        """List all pallets currently quarantined in INW_BRAKI with their last known location."""
        conn = get_db_connection()
        items: list[dict] = []
        try:
            cur = conn.cursor(dictionary=True)
            queries = [
                (
                    'surowiec',
                    'Surowiec',
                    "SELECT id, nr_palety, nazwa, stan_magazynowy AS ilosc, nr_partii, "
                    "COALESCE(linia, 'PSD') AS linia, COALESCE(jednostka, 'kg') AS jednostka "
                    "FROM magazyn_surowce WHERE UPPER(COALESCE(lokalizacja, '')) = %s ORDER BY id DESC",
                ),
                (
                    'opakowanie',
                    'Opakowanie',
                    "SELECT id, nr_palety, nazwa, stan_magazynowy AS ilosc, nr_partii, "
                    "COALESCE(linia, 'AGRO') AS linia, 'szt' AS jednostka "
                    "FROM magazyn_opakowania WHERE UPPER(COALESCE(lokalizacja, '')) = %s ORDER BY id DESC",
                ),
                (
                    'wyrób gotowy',
                    'Wyrób gotowy',
                    "SELECT id, nr_palety, produkt AS nazwa, waga_netto AS ilosc, nr_partii, "
                    "COALESCE(linia, 'PSD') AS linia, 'kg' AS jednostka "
                    "FROM magazyn_palety WHERE UPPER(COALESCE(lokalizacja, '')) = %s ORDER BY id DESC",
                ),
                (
                    'wyrób gotowy',
                    'Wyrób gotowy',
                    "SELECT id, nr_palety, produkt AS nazwa, waga_netto AS ilosc, nr_partii, "
                    "COALESCE(linia, 'AGRO') AS linia, 'kg' AS jednostka "
                    "FROM magazyn_palety_agro WHERE UPPER(COALESCE(lokalizacja, '')) = %s ORDER BY id DESC",
                ),
            ]
            for typ_key, typ_label, sql in queries:
                try:
                    cur.execute(sql, (MISSING_BUFFER_LOCATION,))
                    rows = cur.fetchall() or []
                except Exception:  # pylint: disable=broad-exception-caught
                    continue
                for row in rows:
                    meta = InventoryMissingBufferService._lookup_last_known_meta(
                        cur, row.get('nr_palety') or '', int(row['id'])
                    )
                    items.append(
                        {
                            'id': int(row['id']),
                            'typ_palety': typ_key,
                            'typ_label': typ_label,
                            'linia': str(row.get('linia') or 'PSD').upper(),
                            'nr_palety': str(row.get('nr_palety') or '').strip(),
                            'nazwa': str(row.get('nazwa') or '').strip(),
                            'nr_partii': str(row.get('nr_partii') or '—').strip(),
                            'ilosc': float(row.get('ilosc') or 0),
                            'jednostka': str(row.get('jednostka') or 'kg'),
                            **meta,
                        }
                    )
            return items
        finally:
            conn.close()

    @staticmethod
    def archive_pallets(items: list[dict], user_login: str) -> tuple[bool, str, int]:
        """Confirm archival of selected pallets currently in INW_BRAKI."""
        if not items:
            return False, 'Wybierz co najmniej jedną paletę do archiwizacji.', 0

        conn = get_db_connection()
        archived = 0
        try:
            cur = conn.cursor(dictionary=True)
            for item in items:
                pal_id = int(item.get('id') or 0)
                typ_palety = str(item.get('typ_palety') or 'surowiec')
                linia = str(item.get('linia') or 'PSD').upper()
                if pal_id <= 0:
                    continue
                table, col_amount, col_name = _resolve_target_table(typ_palety, linia)
                cur.execute(
                    f"SELECT id, nr_palety, {col_name} AS nazwa, {col_amount} AS ilosc, "
                    f"nr_partii, lokalizacja FROM {table} WHERE id = %s FOR UPDATE",
                    (pal_id,),
                )
                row = cur.fetchone()
                if not row or str(row.get('lokalizacja') or '').strip().upper() != MISSING_BUFFER_LOCATION:
                    continue

                meta = InventoryMissingBufferService._lookup_last_known_meta(
                    cur, row.get('nr_palety') or '', pal_id
                )
                last_loc = meta.get('ostatnia_lokalizacja') or MISSING_BUFFER_LOCATION
                cur.execute(
                    """
                    INSERT INTO magazyn_archiwum
                    (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii,
                     waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        pal_id,
                        row.get('nr_palety'),
                        row.get('nazwa'),
                        typ_palety,
                        linia,
                        row.get('nr_partii'),
                        float(row.get('ilosc') or 0),
                        last_loc,
                        user_login,
                        f"Potwierdzona archiwizacja z bufora INW_BRAKI (ostatnia lok.: {last_loc})",
                    ),
                )
                cur.execute(f"DELETE FROM {table} WHERE id = %s", (pal_id,))
                MovementRecorder.record_movement(
                    pal_id,
                    linia,
                    typ_palety,
                    'INWENTARYZACJA_ARCHIWIZACJA',
                    MISSING_BUFFER_LOCATION,
                    'ARCHIWUM',
                    f"Zarchiwizowano z bufora INW_BRAKI (ostatnia lok.: {last_loc})",
                    user_login,
                    row.get('nr_palety'),
                    cursor=cur,
                    connection=conn,
                    quantity_before=float(row.get('ilosc') or 0),
                    quantity_after=0.0,
                )
                archived += 1

            conn.commit()
            if archived == 0:
                return False, 'Żadna ze wskazanych palet nie znajduje się już w buforze INW_BRAKI.', 0
            return True, f'Zarchiwizowano palet: {archived}.', archived
        except Exception as err:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, f'Błąd archiwizacji: {err}', 0
        finally:
            conn.close()

    @staticmethod
    def restore_pallet(
        *,
        paleta_id: int,
        typ_palety: str,
        linia: str,
        target_lokalizacja: str,
        user_login: str,
    ) -> tuple[bool, str]:
        """Restore a pallet from INW_BRAKI back to target_lokalizacja."""
        target_loc = str(target_lokalizacja or '').strip().upper()
        if not target_loc or target_loc in ('—', '-', MISSING_BUFFER_LOCATION):
            return False, 'Podaj docelową lokalizację przywrócenia.'

        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            table, col_amount, col_name = _resolve_target_table(typ_palety, linia)
            cur.execute(
                f"SELECT id, nr_palety, {col_name} AS nazwa, {col_amount} AS ilosc, lokalizacja "
                f"FROM {table} WHERE id = %s FOR UPDATE",
                (int(paleta_id),),
            )
            row = cur.fetchone()
            if not row or str(row.get('lokalizacja') or '').strip().upper() != MISSING_BUFFER_LOCATION:
                conn.rollback()
                return False, 'Paleta nie znajduje się już w buforze INW_BRAKI.'

            cur.execute(
                f"UPDATE {table} SET lokalizacja = %s WHERE id = %s",
                (target_loc, int(paleta_id)),
            )
            MovementRecorder.record_movement(
                int(paleta_id),
                str(linia or 'PSD').upper(),
                typ_palety,
                'INWENTARYZACJA_PRZYWROCENIE',
                MISSING_BUFFER_LOCATION,
                target_loc,
                f"Przywrócono paletę z bufora INW_BRAKI na {target_loc}",
                user_login,
                row.get('nr_palety'),
                cursor=cur,
                connection=conn,
                quantity_before=float(row.get('ilosc') or 0),
                quantity_after=float(row.get('ilosc') or 0),
            )
            conn.commit()
            return True, f"Przywrócono paletę {row.get('nr_palety') or paleta_id} na {target_loc}."
        except Exception as err:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, f'Błąd przywracania palety: {err}'
        finally:
            conn.close()

    @staticmethod
    def consume_retroactively(
        *,
        paleta_id: int,
        typ_palety: str,
        linia: str,
        zbiornik: str,
        data_zasypu: str,
        plan_id=None,
        user_login: str,
    ) -> tuple[bool, str]:
        """Record retroactive production consumption without touching live tank stock."""
        from app.utils.location_validator import normalize_production_tank_code

        tank_code = normalize_production_tank_code(zbiornik)
        if not tank_code:
            return False, 'Podaj kod zbiornika / stanowiska (np. BB01, MZ08, LP01).'

        raw_dt = str(data_zasypu or '').strip().replace('T', ' ')
        parsed_dt = None
        if raw_dt:
            for length, fmt in ((19, '%Y-%m-%d %H:%M:%S'), (16, '%Y-%m-%d %H:%M'), (10, '%Y-%m-%d')):
                if len(raw_dt) >= length:
                    try:
                        parsed_dt = datetime.strptime(raw_dt[:length], fmt)
                        break
                    except ValueError:
                        continue
            if parsed_dt is None:
                return False, 'Nieprawidłowy format daty i godziny zasypu.'
        else:
            parsed_dt = datetime.now()

        plan_txt = ''
        if plan_id not in (None, ''):
            plan_txt = f' (zlecenie #{str(plan_id).strip()})'

        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            table, col_amount, col_name = _resolve_target_table(typ_palety, linia)
            cur.execute(
                f"SELECT id, nr_palety, {col_name} AS nazwa, {col_amount} AS ilosc, "
                f"nr_partii, lokalizacja FROM {table} WHERE id = %s FOR UPDATE",
                (int(paleta_id),),
            )
            row = cur.fetchone()
            if not row or str(row.get('lokalizacja') or '').strip().upper() != MISSING_BUFFER_LOCATION:
                conn.rollback()
                return False, 'Paleta nie znajduje się już w buforze INW_BRAKI.'

            meta = InventoryMissingBufferService._lookup_last_known_meta(
                cur, row.get('nr_palety') or '', int(paleta_id)
            )
            last_loc = meta.get('ostatnia_lokalizacja') or MISSING_BUFFER_LOCATION
            qty = float(row.get('ilosc') or 0)
            comment = (
                f"Dopisano wstecznie z INW_BRAKI — zużyto bez skanu na {tank_code}{plan_txt} "
                f"(ostatnia lok.: {last_loc})"
            )

            # Insert backdated movement into palety_historia so Quick Traceability finds it in the order window
            cur.execute(
                """
                INSERT INTO palety_historia
                (paleta_id, nr_palety, linia, typ_palety, akcja,
                 lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz,
                 user_login, data_ruchu, quantity_before, quantity_after)
                VALUES (%s, %s, %s, %s, 'ZASYP_WSTECZNY', %s, %s, %s, %s, %s, %s, 0)
                """,
                (
                    int(paleta_id),
                    row.get('nr_palety'),
                    str(linia or 'PSD').upper(),
                    typ_palety,
                    last_loc,
                    tank_code,
                    comment,
                    user_login,
                    parsed_dt,
                    qty,
                ),
            )
            cur.execute(
                """
                INSERT INTO magazyn_archiwum
                (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii,
                 waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    int(paleta_id),
                    row.get('nr_palety'),
                    row.get('nazwa'),
                    typ_palety,
                    str(linia or 'PSD').upper(),
                    row.get('nr_partii'),
                    qty,
                    tank_code,
                    user_login,
                    comment,
                ),
            )
            cur.execute(f"DELETE FROM {table} WHERE id = %s", (int(paleta_id),))
            conn.commit()
            return (
                True,
                f"Dopisano wstecznie zużycie {row.get('nr_palety') or paleta_id} na {tank_code} ({_fmt_dt(parsed_dt)}).",
            )
        except Exception as err:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, f'Błąd zapisu zużycia wstecznego: {err}'
        finally:
            conn.close()

