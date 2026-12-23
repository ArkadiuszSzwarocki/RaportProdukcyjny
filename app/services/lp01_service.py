from datetime import datetime
from app.core.database import get_db_connection
from app.db import get_table_name
import re
import math

class Lp01Service:
    @staticmethod
    def _categorize_item(nazwa, typ_opakowania='', is_film=False):
        n = str(nazwa or '').lower()
        t = str(typ_opakowania or '').lower()
        if 'etykiet' in n:
            return 'Etykieta', 'badge-warning', 'label'
        if 'kalka' in n:
            return 'Kalka', 'badge-info', 'print'
        if 'włóknina' in n or 'wloknina' in n or 'sms' in n:
            return 'Włóknina SMS', 'badge-success', 'layers'
        if is_film or 'folia' in n or 'kaptur' in n or 'stretch' in n or 'rolka' in t:
            return 'Folia', 'badge-primary', 'album'
        return 'Inny materiał', 'badge-secondary', 'inventory_2'

    @staticmethod
    def get_active_lp01_items(linia='AGRO'):
        """
        Zwraca wszystkie materiały aktualnie znajdujące się na maszynie LP01
        wraz z czasem dostarczenia, operatorem i lokalizacją źródłową.
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_opk = get_table_name('magazyn_opakowania', linia)
            
            # Pobierz aktywne pozycje z magazyn_opakowania na LP01 (oraz Maszyna)
            cursor.execute(f"""
                SELECT id, nr_palety, nazwa, stan_magazynowy, lokalizacja, nr_partii, 
                       typ_opakowania, created_at, updated_at, linia, is_blocked,
                       (SELECT ap.plan_id FROM agro_plan_opakowania ap WHERE ap.opakowanie_id={table_opk}.id AND ap.is_active=TRUE LIMIT 1) AS assigned_plan_id,
                       (EXISTS(SELECT 1 FROM agro_plan_opakowania ap WHERE ap.opakowanie_id={table_opk}.id) OR EXISTS(SELECT 1 FROM magazyn_opakowania_rolki mor WHERE mor.lp01_opakowanie_id={table_opk}.id)) AS is_film
                FROM {table_opk}
                WHERE UPPER(lokalizacja) IN ('LP01', 'MASZYNA')
                  AND stan_magazynowy > 0
                ORDER BY updated_at DESC, id DESC
            """)
            opk_items = cursor.fetchall() or []

            # Sprawdź też magazyn_surowce (na wypadek gdyby tam zarejestrowano np. folię lub surowiec)
            table_sur = get_table_name('magazyn_surowce', linia)
            cursor.execute(f"""
                SELECT id, nr_palety, nazwa, stan_magazynowy, lokalizacja, nr_partii,
                       'Surowiec' as typ_opakowania, created_at, updated_at, linia, is_blocked
                FROM {table_sur}
                WHERE UPPER(lokalizacja) IN ('LP01', 'MASZYNA')
                  AND stan_magazynowy > 0
                ORDER BY updated_at DESC, id DESC
            """)
            sur_items = cursor.fetchall() or []

            all_items = []
            for row in (opk_items + sur_items):
                p_id = row['id']
                sscc = row.get('nr_palety') or ''
                
                # Ustal czas i szczegóły dostarczenia na LP01 z palety_historia
                cursor.execute("""
                    SELECT data_ruchu, user_login, lokalizacja_zrodlowa, akcja, komentarz
                    FROM palety_historia
                    WHERE (paleta_id = %s OR (nr_palety IS NOT NULL AND nr_palety = %s))
                      AND UPPER(COALESCE(lokalizacja_docelowa, '')) IN ('LP01', 'MASZYNA')
                    ORDER BY data_ruchu DESC, id DESC
                    LIMIT 1
                """, (p_id, sscc))
                hist_row = cursor.fetchone()

                dostarczono_at = None
                dostarczyl_user = 'Nieznany'
                zrodlo_loc = 'Magazyn'

                if hist_row:
                    dostarczono_at = hist_row.get('data_ruchu')
                    dostarczyl_user = hist_row.get('user_login') or 'Nieznany'
                    zrodlo_loc = hist_row.get('lokalizacja_zrodlowa') or 'Magazyn'
                else:
                    # Fallback do magazyn_ruch
                    cursor.execute("""
                        SELECT autor_data, autor_login, komentarz
                        FROM magazyn_ruch
                        WHERE (surowiec_id = %s OR surowiec_nazwa = %s)
                          AND UPPER(COALESCE(lokalizacja, '')) IN ('LP01', 'MASZYNA')
                        ORDER BY id DESC
                        LIMIT 1
                    """, (p_id, row.get('nazwa')))
                    ruch_row = cursor.fetchone()
                    if ruch_row:
                        dostarczono_at = ruch_row.get('autor_data')
                        dostarczyl_user = ruch_row.get('autor_login') or 'Nieznany'
                        m = re.search(r'Z\s+([A-Za-z0-9_-]+)\s+do', ruch_row.get('komentarz') or '')
                        if m:
                            zrodlo_loc = m.group(1)
                    else:
                        dostarczono_at = row.get('updated_at') or row.get('created_at')

                kategoria, badge_cls, icon_name = Lp01Service._categorize_item(row.get('nazwa'), row.get('typ_opakowania'), bool(row.get('is_film')))
                origin = {}
                if row in opk_items:
                    from app.services.folio.roll_origin import find_roll_origin
                    origin = find_roll_origin(cursor, p_id)

                all_items.append({
                    'id': p_id,
                    'assigned_plan_id': row.get('assigned_plan_id'),
                    'mother_sscc': origin.get('source_sscc') or '',
                    'unit': 'kg' if row in sur_items else 'szt.',
                    'nr_palety': sscc,
                    'nazwa': row.get('nazwa') or 'Brak nazwy',
                    'stan_magazynowy': float(row.get('stan_magazynowy') or 0),
                    'lokalizacja': row.get('lokalizacja') or 'LP01',
                    'nr_partii': row.get('nr_partii') or '—',
                    'typ': 'Surowiec' if 'Surowiec' in str(row.get('typ_opakowania')) else 'Opakowanie',
                    'kategoria': kategoria,
                    'badge_class': badge_cls,
                    'icon': icon_name,
                    'dostarczono_at': dostarczono_at.strftime('%Y-%m-%d %H:%M:%S') if isinstance(dostarczono_at, datetime) else str(dostarczono_at or '—'),
                    'dostarczyl_user': dostarczyl_user,
                    'lokalizacja_zrodlowa': zrodlo_loc,
                    'is_blocked': bool(row.get('is_blocked'))
                })

            return all_items
        finally:
            conn.close()

    @staticmethod
    def get_lp01_kpis(linia='AGRO'):
        """Zwraca statystyki materiałów na maszynie LP01."""
        items = Lp01Service.get_active_lp01_items(linia=linia)
        
        labels_cnt = sum(1 for it in items if it['kategoria'] == 'Etykieta')
        kalka_cnt = sum(1 for it in items if it['kategoria'] == 'Kalka')
        sms_cnt = sum(1 for it in items if it['kategoria'] == 'Włóknina SMS')
        folia_cnt = sum(1 for it in items if it['kategoria'] == 'Folia')
        other_cnt = sum(1 for it in items if it['kategoria'] == 'Inny materiał')

        last_delivery = items[0] if items else None

        # Ostatnia archiwizacja
        conn = get_db_connection()
        last_arch = None
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute("""
                SELECT nazwa, waga_ostatnia, data_archiwizacji, user_login, komentarz
                FROM magazyn_archiwum
                WHERE UPPER(lokalizacja_ostatnia) IN ('LP01', 'MASZYNA')
                ORDER BY data_archiwizacji DESC, id DESC
                LIMIT 1
            """)
            last_arch = cur.fetchone()
        finally:
            conn.close()

        return {
            'total_active': len(items),
            'labels_count': labels_cnt,
            'kalka_count': kalka_cnt,
            'sms_count': sms_cnt,
            'folia_count': folia_cnt,
            'other_count': other_cnt,
            'last_delivery': last_delivery,
            'last_archived': last_arch
        }

    @staticmethod
    def _is_bagging_film_item(cursor, item: dict) -> bool:
        """Return True when an LP01 packaging item is a bagging film roll settled via /agro/folio."""
        from app.services.folio.stock_guards import _has_reference
        item_id = int(item['id'])
        has_plan_hist = _has_reference(
            cursor,
            "SELECT id AS film_reference FROM agro_plan_opakowania WHERE opakowanie_id = %s LIMIT 1",
            (item_id,),
        )
        has_subroll_hist = _has_reference(
            cursor,
            "SELECT id AS film_reference FROM magazyn_opakowania_rolki WHERE lp01_opakowanie_id = %s LIMIT 1",
            (item_id,),
        )
        pkg_type = str(item.get('typ_opakowania') or '').lower()
        is_tape_type = 'taśm' in pkg_type or 'tasm' in pkg_type or 'folia' in pkg_type
        kat, _, _ = Lp01Service._categorize_item(
            item.get('nazwa'),
            item.get('typ_opakowania'),
            is_film=(has_plan_hist or has_subroll_hist or is_tape_type),
        )
        return kat == 'Folia'

    @staticmethod
    def _is_bag_label_item(item: dict) -> bool:
        """Return True when an LP01 packaging item is a bag label settled 1:1 on order close."""
        from app.utils.label_naming import is_label_packaging
        return is_label_packaging(item.get('nazwa'), item.get('typ_opakowania'))

    @staticmethod
    def archive_lp01_item(item_id, item_type='Opakowanie', user_login='nieznany', consumed_qty=None, linia='AGRO', komentarz=None, allow_override=False):
        """
        Archiwizuje materiał z maszyny LP01 (oznacza jako zużyty, tworzy wpis w magazyn_archiwum,
        wyzerowuje stan na maszynie lub zmniejsza go o consumed_qty, loguje w palety_historia i magazyn_ruch).
        """
        if item_type not in {'Surowiec', 'Opakowanie'}:
            return False, 'Nieprawidłowy typ materiału LP01.'
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table = get_table_name('magazyn_surowce' if item_type == 'Surowiec' else 'magazyn_opakowania', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)

            cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (item_id,))
            item = cursor.fetchone()
            if not item:
                return False, "Nie znaleziono materiału na maszynie LP01."

            if str(item.get('lokalizacja') or '').strip().upper() not in {'LP01', 'MASZYNA'}:
                return False, 'Materiał nie znajduje się na LP01.'
            if item_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_unassigned
                require_unassigned(cursor,item_id)
                if not allow_override and Lp01Service._is_bagging_film_item(cursor, item):
                    return (
                        False,
                        'Rolkę folii należy przypisać i rozliczyć w zleceniu produkcyjnym '
                        '(/agro/folio) lub zwrócić do magazynu. Ręczna archiwizacja folii '
                        'poza zleceniem jest zablokowana.',
                    )
                if not allow_override and Lp01Service._is_bag_label_item(item):
                    return (
                        False,
                        'Etykiety worków są rozliczane automatycznie przy zamknięciu zlecenia '
                        'produkcyjnego (1 worek = 1 etykieta). Aby wycofać nieużyte etykiety '
                        'z LP01, użyj opcji zwrotu do magazynu.',
                    )
            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            if item.get('is_blocked') or PalletLockManager.has_quality_or_manual_block(cursor, item.get('nr_palety')):
                return False, 'Materiał ma blokadę LAB lub ręczną.'
            curr_qty = float(item.get('stan_magazynowy') or 0)
            if curr_qty <= 0:
                return False, "Materiał posiada już stan 0."

            qty_to_archive = float(consumed_qty) if consumed_qty is not None else curr_qty
            if not math.isfinite(qty_to_archive) or qty_to_archive <= 0 or qty_to_archive > curr_qty:
                return False, f"Nieprawidłowa ilość do archiwizacji (dostępne na LP01: {curr_qty})."
            if item_type == 'Opakowanie' and not qty_to_archive.is_integer():
                return False,'Zużycie opakowania musi być całkowitą liczbą sztuk.'

            now = datetime.now()
            mat_name = item.get('nazwa') or item.get('produkt') or 'Materiał'
            sscc = item.get('nr_palety')
            is_partial = (qty_to_archive < curr_qty)
            comm_text = komentarz or (f"Zużycie częściowe na maszynie LP01 ({qty_to_archive} szt/kg)" if is_partial else f"Pełne zużycie materiału na maszynie LP01 ({qty_to_archive} szt/kg)")

            # 1. Zapis do magazyn_archiwum
            cursor.execute("""
                INSERT INTO magazyn_archiwum
                (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii, waga_ostatnia, lokalizacja_ostatnia, data_archiwizacji, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'LP01', %s, %s, %s)
            """, (
                item['id'],
                sscc,
                mat_name,
                item_type,
                item.get('linia', linia),
                item.get('nr_partii'),
                qty_to_archive,
                now,
                user_login,
                comm_text
            ))

            # 2. Aktualizacja w magazyn_opakowania
            if is_partial:
                remaining_qty = curr_qty - qty_to_archive
                cursor.execute(
                    f"UPDATE {table} SET stan_magazynowy = %s, updated_at = %s WHERE id = %s",
                    (remaining_qty, now, item_id)
                )
            else:
                cursor.execute(
                    f"UPDATE {table} SET stan_magazynowy = 0, lokalizacja = 'ZUŻYTE', updated_at = %s WHERE id = %s",
                    (now, item_id)
                )

            # 3. Zapis do palety_historia
            cursor.execute("""
                INSERT INTO palety_historia
                (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                VALUES (%s, %s, %s, %s, 'ARCHIWIZACJA_LP01', 'LP01', 'ZUŻYTE', %s, %s, %s)
            """, (
                item_id,
                sscc,
                linia,
                item_type.lower(),
                comm_text,
                user_login,
                now
            ))

            # 4. Zapis do magazyn_ruch
            try:
                cursor.execute(f"""
                    INSERT INTO {table_ruch}
                    (surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, lokalizacja, status, autor_login, autor_data, komentarz)
                    VALUES (%s, %s, 'ARCHIWIZACJA_LP01', %s, %s, 'ZUŻYTE', 'POTWIERDZONE', %s, %s, %s)
                """, (
                    item_id,
                    mat_name,
                    qty_to_archive,
                    (curr_qty - qty_to_archive),
                    user_login,
                    now,
                    comm_text
                ))
            except Exception as e_ruch:
                print("Lp01Service: Błąd zapisu magazyn_ruch:", e_ruch)

            conn.commit()
            return True, f"Pomyślnie zarchiwizowano zużycie materiału {mat_name} ({qty_to_archive} szt/kg)."
        except Exception as e:
            if conn: conn.rollback()
            return False, f"Błąd archiwizacji: {str(e)}"
        finally:
            conn.close()

    @staticmethod
    def get_lp01_history(linia='AGRO', limit=100):
        """Zwraca pełną historię wydań, zużyć i archiwizacji dla stanowiska LP01."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Pobierz zarchiwizowane zdarzenia z magazyn_archiwum
            cursor.execute(f"""
                SELECT id, original_id as item_id, nr_palety, nazwa, typ_palety, 
                       waga_ostatnia as ilosc, data_archiwizacji as data_zdarzenia, 
                       user_login, komentarz, 'ARCHIWIZACJA' as typ_zdarzenia
                FROM magazyn_archiwum
                WHERE UPPER(COALESCE(lokalizacja_ostatnia, '')) IN ('LP01', 'MASZYNA')
                ORDER BY data_archiwizacji DESC
                LIMIT %s
            """, (limit,))
            arch_rows = cursor.fetchall() or []

            # Pobierz zdarzenia wydań i przesunięć z palety_historia
            cursor.execute(f"""
                SELECT id, paleta_id as item_id, nr_palety, typ_palety,
                       lokalizacja_zrodlowa, lokalizacja_docelowa,
                       data_ruchu as data_zdarzenia, user_login, komentarz, akcja as typ_zdarzenia
                FROM palety_historia
                WHERE UPPER(COALESCE(lokalizacja_docelowa, '')) IN ('LP01', 'MASZYNA')
                   OR UPPER(COALESCE(lokalizacja_zrodlowa, '')) IN ('LP01', 'MASZYNA')
                ORDER BY data_ruchu DESC
                LIMIT %s
            """, (limit,))
            hist_rows = cursor.fetchall() or []

            # Połącz i uporządkuj
            events = []
            for a in arch_rows:
                kategoria, badge_cls, icon_name = Lp01Service._categorize_item(a['nazwa'])
                events.append({
                    'id': a['id'],
                    'item_id': a['item_id'],
                    'nr_palety': a.get('nr_palety') or '—',
                    'nazwa': a['nazwa'],
                    'kategoria': kategoria,
                    'badge_class': badge_cls,
                    'icon': icon_name,
                    'ilosc': float(a.get('ilosc') or 0),
                    'typ_zdarzenia': 'ZUŻYTE / ZARCHIWIZOWANE',
                    'status_badge': 'badge-danger',
                    'data': a['data_zdarzenia'].strftime('%Y-%m-%d %H:%M:%S') if isinstance(a['data_zdarzenia'], datetime) else str(a['data_zdarzenia']),
                    'user': a.get('user_login') or 'Nieznany',
                    'komentarz': a.get('komentarz') or 'Archiwizacja ze stanowiska LP01'
                })

            for h in hist_rows:
                raw_action = str(h.get('typ_zdarzenia') or '').upper()
                is_arrival = str(h.get('lokalizacja_docelowa') or '').upper() in ('LP01', 'MASZYNA')
                if raw_action == 'ZUZYCIE_ETYKIET':
                    action_text = 'ROZLICZENIE ETYKIET (1:1)'
                    badge_style = 'badge-warning'
                    icon_val = 'label'
                elif raw_action == 'ROZLICZENIE_ROLKI':
                    action_text = 'ROZLICZENIE ROLKI FOLII'
                    badge_style = 'badge-warning'
                    icon_val = 'album'
                elif raw_action == 'ARCHIWIZACJA_LP01':
                    action_text = 'ZUŻYTE NA LP01'
                    badge_style = 'badge-danger'
                    icon_val = 'inventory_2'
                else:
                    action_text = 'DOSTARCZENIE NA LP01' if is_arrival else 'ZWROT DO MAGAZYNU'
                    badge_style = 'badge-success' if is_arrival else 'badge-warning'
                    icon_val = 'local_shipping' if is_arrival else 'keyboard_return'
                events.append({
                    'id': h['id'],
                    'item_id': h['item_id'],
                    'nr_palety': h.get('nr_palety') or '—',
                    'nazwa': h.get('komentarz') or 'Materiał',
                    'kategoria': 'Ruch',
                    'badge_class': 'badge-info',
                    'icon': icon_val,
                    'ilosc': 0,
                    'typ_zdarzenia': action_text,
                    'status_badge': badge_style,
                    'data': h['data_zdarzenia'].strftime('%Y-%m-%d %H:%M:%S') if isinstance(h['data_zdarzenia'], datetime) else str(h['data_zdarzenia']),
                    'user': h.get('user_login') or 'Nieznany',
                    'komentarz': h.get('komentarz') or f"{h.get('lokalizacja_zrodlowa')} -> {h.get('lokalizacja_docelowa')}"
                })

            def _sort_dt(x):
                try:
                    return datetime.strptime(x['data'], '%Y-%m-%d %H:%M:%S')
                except Exception:
                    return datetime.min

            events.sort(key=_sort_dt, reverse=True)
            return events[:limit]
        finally:
            conn.close()

    @staticmethod
    def get_available_warehouse_consumables(linia='AGRO'):
        """Zwraca materiały opakowaniowe i eksploatacyjne dostępne w magazynie na regałach do wydania na LP01."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_opk = get_table_name('magazyn_opakowania', linia)
            cursor.execute(f"""
                SELECT id, nr_palety, nazwa, stan_magazynowy, lokalizacja, nr_partii, typ_opakowania
                FROM {table_opk}
                WHERE UPPER(COALESCE(lokalizacja, '')) NOT IN ('LP01', 'MASZYNA', 'ZUŻYTE', 'ARCHIWUM')
                  AND stan_magazynowy > 0
                ORDER BY nazwa ASC, lokalizacja ASC
            """)
            items = cursor.fetchall() or []
            from app.services.scanner.packaging_subroll_queries import PackagingSubrollQueries
            for it in items:
                it.update(PackagingSubrollQueries.get_subrolls_summary_with_cursor(
                    cursor, int(it['id']), float(it['stan_magazynowy'] or 0)))
                kat, b_cls, icn = Lp01Service._categorize_item(it['nazwa'], it.get('typ_opakowania'))
                it['kategoria'] = kat
                it['badge_class'] = b_cls
                it['icon'] = icn
            return items
        finally:
            conn.close()

    @staticmethod
    def cancel_split_and_merge_to_mother(
        item_id: int,
        mother_sscc: str | None = None,
        user_login: str = 'nieznany',
        linia: str = 'AGRO',
        reason: str = '',
    ):
        """Anuluje błędnie utworzoną/nieużytą rolkę z LP01 i scala jej stan z powrotem z paletą matką."""
        import re
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_opk = get_table_name('magazyn_opakowania', linia)

            cursor.execute(f"SELECT * FROM {table_opk} WHERE id = %s FOR UPDATE", (int(item_id),))
            item = cursor.fetchone()
            if not item:
                return False, 'Nie znaleziono rolki na maszynie LP01.'

            item_loc = str(item.get('lokalizacja') or '').strip().upper()
            if item_loc not in {'LP01', 'MASZYNA'}:
                return False, f"Rolka nie znajduje się na LP01 (obecna lokalizacja: {item_loc or 'brak'})."

            qty = round(float(item.get('stan_magazynowy') or 0), 3)
            if qty <= 0:
                return False, 'Rolka ma już stan 0.'

            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            if item.get('is_blocked') or PalletLockManager.has_quality_or_manual_block(cursor, item.get('nr_palety')):
                return False, 'Rolka ma aktywną blokadę LAB lub ręczną.'

            cursor.execute(
                "SELECT id FROM agro_plan_opakowania WHERE opakowanie_id = %s LIMIT 1",
                (int(item_id),),
            )
            if cursor.fetchone():
                return (
                    False,
                    'Ta rolka była już użyta lub przypisana do zlecenia produkcyjnego — nie można anulować podziału. '
                    'Użyj opcji „Zwróć do magazynu”.',
                )

            child_sscc = str(item.get('nr_palety') or '').strip()
            resolved_mother = str(mother_sscc or '').strip().upper()
            if not resolved_mother:
                cursor.execute(
                    """
                    SELECT komentarz FROM palety_historia
                    WHERE paleta_id = %s AND komentarz LIKE '%%palety matki%%'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (int(item_id),),
                )
                hist_row = cursor.fetchone()
                if hist_row and hist_row.get('komentarz'):
                    m = re.search(r'palety\s+matki\s+([A-Z0-9_-]+)', str(hist_row['komentarz']), re.I)
                    if m:
                        resolved_mother = m.group(1).strip().upper()

            if not resolved_mother:
                cursor.execute(
                    """
                    SELECT p.nr_palety FROM magazyn_opakowania_rolki r
                    JOIN magazyn_opakowania p ON p.id = r.parent_opakowanie_id
                    WHERE r.lp01_opakowanie_id = %s
                    ORDER BY r.id DESC LIMIT 1
                    """,
                    (int(item_id),),
                )
                sub_parent = cursor.fetchone()
                if sub_parent and sub_parent.get('nr_palety'):
                    resolved_mother = str(sub_parent['nr_palety']).strip().upper()

            if not resolved_mother:
                return False, 'Nie udało się ustalić numeru SSCC palety matki.'

            cursor.execute(
                f"SELECT * FROM {table_opk} WHERE UPPER(nr_palety) = %s ORDER BY id DESC LIMIT 1 FOR UPDATE",
                (resolved_mother,),
            )
            mother = cursor.fetchone()
            if not mother:
                return False, f"Nie znaleziono palety matki {resolved_mother}."
            if int(mother['id']) == int(item['id']):
                return False, 'Rolka nie może zostać scalona sama ze sobą.'

            child_name = str(item.get('nazwa') or '').strip()
            mother_name = str(mother.get('nazwa') or '').strip()
            if child_name.lower() != mother_name.lower():
                return (
                    False,
                    f"Niezgodność nazw opakowań: rolka '{child_name}' vs paleta matka '{mother_name}'.",
                )

            mother_before = round(float(mother.get('stan_magazynowy') or 0), 3)
            mother_after = round(mother_before + qty, 3)
            mother_loc = str(mother.get('lokalizacja') or '').strip() or 'MAGAZYN'
            clean_reason = str(reason or '').strip() or 'Błędne utworzenie rolki — cofnięcie podziału i scalenie z paletą matką'

            cursor.execute(
                f"UPDATE {table_opk} SET stan_magazynowy = %s, updated_at = NOW() WHERE id = %s",
                (mother_after, int(mother['id'])),
            )
            cursor.execute(
                f"UPDATE {table_opk} SET stan_magazynowy = 0, lokalizacja = 'ARCHIWUM', updated_at = NOW() WHERE id = %s",
                (int(item['id']),),
            )

            try:
                cursor.execute(
                    "UPDATE magazyn_opakowania_rolki SET ilosc_szt = 0, waga_kg = 0, status = 'ZUZYTA', updated_at = NOW() "
                    "WHERE lp01_opakowanie_id = %s",
                    (int(item['id']),),
                )
            except Exception:
                pass

            child_comment = (
                f"Anulowano podział rolki {child_sscc} ({qty:g} szt.) i scalono z paletą matką "
                f"{resolved_mother} ({mother_before:g} -> {mother_after:g} szt.). Powód: {clean_reason}"
            )
            mother_comment = (
                f"Scalono z powrotem anulowaną rolkę {child_sscc} (+{qty:g} szt., "
                f"stan: {mother_before:g} -> {mother_after:g} szt.). Powód: {clean_reason}"
            )
            for pid, p_sscc, akcja, comm, q_before, q_after in (
                (int(item['id']), child_sscc, 'ANULOWANIE_PODZIALU', child_comment, qty, 0.0),
                (int(mother['id']), resolved_mother, 'SCALENIE_Z_ROLKA', mother_comment, mother_before, mother_after),
            ):
                try:
                    cursor.execute(
                        "INSERT INTO palety_historia "
                        "(paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, "
                        "komentarz, user_login, quantity_before, quantity_after) "
                        "VALUES (%s, %s, %s, 'opakowanie', %s, %s, %s, %s, %s, %s, %s)",
                        (pid, p_sscc, linia, akcja, item_loc, mother_loc, comm, user_login, q_before, q_after),
                    )
                except Exception:
                    cursor.execute(
                        "INSERT INTO palety_historia "
                        "(paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, "
                        "komentarz, user_login) "
                        "VALUES (%s, %s, %s, 'opakowanie', %s, %s, %s, %s, %s)",
                        (pid, p_sscc, linia, akcja, item_loc, mother_loc, comm, user_login),
                    )

            conn.commit()
            try:
                from app.core.audit import audit_log
                audit_log(
                    'Anulowanie podziału rolki i scalenie z paletą matką',
                    f"Rolka={child_sscc} ({qty:g} szt.) -> Matka={resolved_mother} ({mother_before:g}->{mother_after:g} szt.), powód={clean_reason}",
                )
            except Exception:
                pass

            return (
                True,
                f"Anulowano rolkę {child_sscc} i scalono {qty:g} szt. z paletą matką {resolved_mother} "
                f"(nowy stan matki: {mother_after:g} szt. na {mother_loc}).",
            )
        except Exception as exc:
            if conn:
                conn.rollback()
            return False, f"Błąd anulowania i scalania rolki: {exc}"
        finally:
            conn.close()
