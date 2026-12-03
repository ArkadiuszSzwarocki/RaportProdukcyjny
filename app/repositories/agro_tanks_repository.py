# cspell:words TIMESTAMPDIFF
import logging

logger = logging.getLogger(__name__)
from app.db import get_db_connection, get_table_name
import datetime
import os
import re

_DODATEK_NAME_REGEX = re.compile(r'DODATEK')

BB_TANK_CODES = [f"BB{i:02d}" for i in range(1, 25) if i not in (7, 8, 9, 10, 23, 24)]

MZ_TANK_CODES = ["MZ07", "MZ08", "MZ09", "MZ10", "MZ23", "MZ24"]
KO_TANK_CODES = [f"KO{i:02d}" for i in range(1, 41)]
PRODUCTION_TANK_CODES = BB_TANK_CODES + MZ_TANK_CODES + KO_TANK_CODES + ["WZ04"]

from app.utils.location_validator import normalize_production_tank_code

def _normalize_tank_code(value):
    if not value:
        return None
    normalized = normalize_production_tank_code(value)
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
    if normalized.startswith('K'):
        return 'K'
    return 'INNE'

def _is_additive_material(material_name, material_location=None):
    name = str(material_name or '').upper()
    location = str(material_location or '').upper()
    if location.startswith('DOD'):
        return True
    return bool(_DODATEK_NAME_REGEX.search(name))

def _get_auto_pallet_cooldown_seconds():
    """Return cooldown for auto pallet registration (seconds). Defaults to 60s to prevent duplicates."""
    raw_value = os.getenv('AGRO_AUTO_PALLET_COOLDOWN_SECONDS', '60')
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid AGRO_AUTO_PALLET_COOLDOWN_SECONDS=%r. Falling back to 60s.",
            raw_value,
        )
        return 60.0
    return max(30.0, parsed)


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

class AgroTanksRepository:
    @staticmethod
    def get_production_tanks():
            return {
                'BB': list(BB_TANK_CODES),
                'MZ': list(MZ_TANK_CODES),
                'KO': list(KO_TANK_CODES),
                'ALL': list(PRODUCTION_TANK_CODES),
            }

    @staticmethod
    def normalize_production_tank(tank_code):
            normalized = _normalize_tank_code(tank_code)
            if not normalized:
                return None
            return normalized if normalized in PRODUCTION_TANK_CODES else None

    @staticmethod
    def get_production_moves(limit=100, linia='Agro'):
            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                # include plan name via join if available
                try:
                    table_plan = get_table_name('plan_produkcji', linia)
                    plan_join = f" LEFT JOIN {table_plan} p ON r.plan_id = p.id "
                    plan_select = ", p.produkt as plan_name"
                except Exception:
                    plan_join = ""
                    plan_select = ", NULL as plan_name"

                q = (
                    f"SELECT r.*, COALESCE(s.nazwa, r.surowiec_nazwa) as surowiec_nazwa, s.lokalizacja as lokalizacja{plan_select} "
                    f"FROM {table_ruch} r LEFT JOIN {table_surowce} s ON r.surowiec_id = s.id {plan_join} "
                    "WHERE r.typ_ruchu = 'PRODUKCJA' "
                    "ORDER BY r.autor_data DESC, r.id DESC LIMIT %s"
                )
                cursor.execute(q, (limit,))
                return cursor.fetchall()
            finally:
                conn.close()

    @staticmethod
    def return_from_production(surowiec_id, ilosc, worker_login, plan_id=None, linia='Agro', komentarz=None, ruch_produkcja_id=None, lokalizacja=None):
            """Zwrot surowca ze stacji produkcyjnej na magazyn.
            
            Tworzy nowy numer SSCC dla zwróconej palety, kopiuje pełną historię palety matki
            oraz przekazuje nową paletę do kolejki 'Oczekujące na przyjęcie' (magazyn_dostawy ze statusem OCZEKUJE).
            """
            from app.utils.pallet_id import generate_pallet_id
            import json
            import time

            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)

                # 1. Pobierz dane palety matki ze stacji
                cursor.execute(f"SELECT * FROM {table_surowce} WHERE id = %s", (surowiec_id,))
                mother = cursor.fetchone()
                if not mother:
                    raise ValueError(f"Nie znaleziono surowca o ID {surowiec_id}")

                mother_id = mother['id']
                mother_sscc = mother.get('nr_palety') or f"SUR-{mother_id}"
                mother_nazwa = mother.get('nazwa') or 'Surowiec'
                stacja = mother.get('lokalizacja') or 'PRODUKCJA'
                
                # Zmniejsz stan palety matki na stacji o zwracaną ilość
                mother_current_qty = float(mother.get('stan_magazynowy') or 0)
                new_mother_qty = max(0.0, round(mother_current_qty - ilosc, 3))
                cursor.execute(f"UPDATE {table_surowce} SET stan_magazynowy = %s, updated_at = NOW() WHERE id = %s", (new_mother_qty, mother_id))

                # 2. Generuj nowy unikalny numer SSCC dla nowej palety
                new_sscc = generate_pallet_id(linia, 'surowiec')

                # Docelowa lokalizacja techniczna: 'ZWROT' jeśli brak innej (czeka na przyjęcie w magazynie)
                target_loc = lokalizacja.strip().upper() if lokalizacja and str(lokalizacja).strip() else 'ZWROT'

                # 3. Utwórz nową paletę w magazyn_surowce ze zwróconą ilością
                insert_new_pallet_sql = f"""
                    INSERT INTO {table_surowce}
                    (nr_palety, nazwa, stan_magazynowy, lokalizacja, nr_partii, data_produkcji, data_przydatnosci,
                     typ_opakowania, is_blocked, linia, jednostka, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, NOW(), NOW())
                """
                cursor.execute(insert_new_pallet_sql, (
                    new_sscc,
                    mother_nazwa,
                    ilosc,
                    target_loc,
                    mother.get('nr_partii'),
                    mother.get('data_produkcji'),
                    mother.get('data_przydatnosci'),
                    mother.get('typ_opakowania'),
                    linia,
                    mother.get('jednostka') or 'kg'
                ))
                new_pallet_id = cursor.lastrowid

                # 4. Kopiowanie historii z palety matki do nowej palety
                cursor.execute("""
                    SELECT linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu
                    FROM palety_historia
                    WHERE (paleta_id = %s OR (nr_palety IS NOT NULL AND nr_palety = %s))
                    ORDER BY data_ruchu ASC, id ASC
                """, (mother_id, mother_sscc))
                mother_history = cursor.fetchall() or []

                for h in mother_history:
                    cursor.execute("""
                        INSERT INTO palety_historia
                        (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        new_pallet_id,
                        new_sscc,
                        h.get('linia') or linia,
                        h.get('typ_palety') or 'surowiec',
                        h.get('akcja'),
                        h.get('lokalizacja_zrodlowa'),
                        h.get('lokalizacja_docelowa'),
                        h.get('komentarz'),
                        h.get('user_login'),
                        h.get('data_ruchu') or datetime.datetime.now()
                    ))

                # 5. Dodaj wpisy zdarzenia zwrotu dla obu palet
                now_dt = datetime.datetime.now()
                # Dla nowej palety:
                cursor.execute("""
                    INSERT INTO palety_historia
                    (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                    VALUES (%s, %s, %s, 'surowiec', 'ZWROT_PRODUKCJA', %s, %s, %s, %s, %s)
                """, (
                    new_pallet_id,
                    new_sscc,
                    linia,
                    stacja,
                    target_loc,
                    f"Zdjęto ze stacji {stacja} ({ilosc} kg). Paleta matka: {mother_sscc}",
                    worker_login,
                    now_dt
                ))

                # Dla palety matki:
                cursor.execute("""
                    INSERT INTO palety_historia
                    (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                    VALUES (%s, %s, %s, 'surowiec', 'ZWROT_ZE_STACJI', %s, %s, %s, %s, %s)
                """, (
                    mother_id,
                    mother_sscc,
                    linia,
                    stacja,
                    stacja,
                    f"Zdjęto ze stacji {stacja} {ilosc} kg do nowej palety {new_sscc}",
                    worker_login,
                    now_dt
                ))

                # 6. Wpis w magazyn_ruch
                plan_id_val = int(plan_id) if plan_id not in (None, '', 0, '0') else None
                ruch_ref = int(ruch_produkcja_id) if ruch_produkcja_id not in (None, '', 0, '0') else None
                if not ruch_ref:
                    cursor.execute(f"SELECT id FROM {table_ruch} WHERE surowiec_id = %s AND typ_ruchu = 'PRODUKCJA' ORDER BY id DESC LIMIT 1", (mother_id,))
                    last_prod_mov = cursor.fetchone()
                    if last_prod_mov:
                        ruch_ref = last_prod_mov['id']

                cursor.execute(f"""
                    INSERT INTO {table_ruch}
                    (surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data,
                     potwierdzil_login, potwierdzil_data, plan_id, komentarz, ruch_zrodlowy_id, lokalizacja, zbiornik)
                    VALUES (%s, %s, 'ZWROT', %s, %s, 'POTWIERDZONE', %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    new_pallet_id,
                    mother_nazwa,
                    ilosc,
                    ilosc,
                    worker_login,
                    now_dt,
                    worker_login,
                    now_dt,
                    plan_id_val,
                    komentarz or f"Zwrot ze stacji {stacja} do nowej palety {new_sscc}",
                    ruch_ref,
                    target_loc,
                    stacja
                ))

                # 7. Utwórz wpis w magazyn_dostawy (kolejka OCZEKUJĄCE NA PRZYJĘCIE)
                dostawa_id = f"ZWROT-{new_pallet_id}-{int(time.time())}"
                dostawa_item = [{
                    "id": str(new_pallet_id),
                    "pallet_id": str(new_pallet_id),
                    "productName": mother_nazwa,
                    "netWeight": ilosc,
                    "quantity": ilosc,
                    "unit": mother.get('jednostka') or 'kg',
                    "confirmed": False,
                    "nr_palety": new_sscc,
                    "sourcePalletNo": mother_sscc,
                    "sourcePalletId": mother_id,
                    "nr_partii": mother.get('nr_partii') or '',
                    "data_produkcji": str(mother.get('data_produkcji') or ''),
                    "data_przydatnosci": str(mother.get('data_przydatnosci') or ''),
                    "typ_opakowania": mother.get('typ_opakowania') or 'bags',
                    "sourceSpot": stacja,
                    "lokalizacja_z": stacja,
                    "is_return": True
                }]

                cursor.execute("""
                    INSERT INTO magazyn_dostawy
                    (id, order_ref, supplier, delivery_date, status, items, created_by, created_at, requires_lab, linia, lokalizacja_z, lokalizacja_do)
                    VALUES (%s, %s, %s, %s, 'OCZEKUJE', %s, %s, %s, 0, %s, %s, 'MAGAZYN')
                """, (
                    dostawa_id,
                    f"Zwrot ze stacji {stacja}",
                    "PRODUKCJA",
                    now_dt.strftime('%Y-%m-%d'),
                    json.dumps(dostawa_item),
                    worker_login,
                    now_dt,
                    linia,
                    stacja
                ))

                conn.commit()
                return True, new_pallet_id, new_sscc
            finally:
                conn.close()

    @staticmethod
    def get_production_items_for_return(linia='Agro', limit=200):
            """Zwraca listę ruchów PRODUKCJA z informacją ile jeszcze nie zwrócono.
            
            Każdy wiersz: ruch_id, surowiec_id, nazwa, lokalizacja, ilosc_pobrana, ilosc_zwrocona,
            ilosc_korekta, do_zwrotu, plan_id, plan_name, data, zbiornik.
            """
            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                try:
                    table_plan = get_table_name('plan_produkcji', linia)
                    plan_join = f" LEFT JOIN {table_plan} p ON r.plan_id = p.id "
                    plan_select = ", p.produkt as plan_name"
                except Exception:
                    plan_join = ""
                    plan_select = ", NULL as plan_name"

                q = (
                    f"SELECT r.id as ruch_id, r.surowiec_id, COALESCE(s.nazwa, r.surowiec_nazwa) as nazwa, "
                    f"s.lokalizacja, ABS(r.ilosc) as ilosc_pobrana, "
                    f"r.plan_id, r.autor_login, r.autor_data, r.zbiornik{plan_select} "
                    f"FROM {table_ruch} r LEFT JOIN {table_surowce} s ON r.surowiec_id = s.id {plan_join} "
                    "WHERE r.typ_ruchu = 'PRODUKCJA' AND r.status = 'POTWIERDZONE' "
                    "ORDER BY r.autor_data DESC, r.id DESC LIMIT %s"
                )
                cursor.execute(q, (limit,))
                rows = cursor.fetchall() or []
                ruch_ids = [r['ruch_id'] for r in rows if r.get('ruch_id')]
                zwrot_map = {}
                korekta_map = {}
                if ruch_ids:
                    for i in range(0, len(ruch_ids), 500):
                        chunk = ruch_ids[i:i+500]
                        fmt = ','.join(['%s'] * len(chunk))
                        cursor.execute(
                            f"SELECT ruch_zrodlowy_id, typ_ruchu, SUM(ilosc) as suma "
                            f"FROM {table_ruch} "
                            f"WHERE ruch_zrodlowy_id IN ({fmt}) AND typ_ruchu IN ('ZWROT', 'INWENTARYZACJA_PROD') "
                            f"GROUP BY ruch_zrodlowy_id, typ_ruchu",
                            chunk
                        )
                        for adjustment_row in cursor.fetchall() or []:
                            source_id = adjustment_row.get('ruch_zrodlowy_id')
                            movement_type = adjustment_row.get('typ_ruchu')
                            adjustment_total = float(adjustment_row.get('suma') or 0.0)
                            if movement_type == 'ZWROT':
                                zwrot_map[source_id] = zwrot_map.get(source_id, 0.0) + adjustment_total
                            elif movement_type == 'INWENTARYZACJA_PROD':
                                korekta_map[source_id] = korekta_map.get(source_id, 0.0) + adjustment_total
                for r in rows:
                    rid = r.get('ruch_id')
                    r['ilosc_zwrocona'] = zwrot_map.get(rid, 0.0)
                    r['ilosc_korekta'] = korekta_map.get(rid, 0.0)
                result = []
                for r in rows:
                    pobrana = float(r.get('ilosc_pobrana') or 0)
                    zwrocona = float(r.get('ilosc_zwrocona') or 0)
                    korekta = float(r.get('ilosc_korekta') or 0)
                    do_zwrotu = round(pobrana - zwrocona + korekta, 2)
                    if do_zwrotu <= 0:
                        continue  # w pełni zwrócone
                    result.append({
                        'ruch_id': r['ruch_id'],
                        'surowiec_id': r.get('surowiec_id'),
                        'nazwa': r.get('nazwa') or '',
                        'lokalizacja': r.get('lokalizacja') or '',
                        'ilosc_pobrana': pobrana,
                        'ilosc_zwrocona': zwrocona,
                        'ilosc_korekta': korekta,
                        'do_zwrotu': do_zwrotu,
                        'plan_id': r.get('plan_id'),
                        'plan_name': r.get('plan_name') or '',
                        'autor_login': r.get('autor_login') or '',
                        'data': r['autor_data'].strftime('%d.%m.%Y %H:%M') if r.get('autor_data') else '',
                        'zbiornik': r.get('zbiornik') or '',
                    })
                return result
            finally:
                conn.close()

    @staticmethod
    def get_production_inventory(limit=500, linia='Agro'):
            """Zwraca bieżące stany surowców pozostających w produkcji (BB/MZ/KO)."""
            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            table_palety = 'magazyn_surowce'
            
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                try:
                    table_plan = get_table_name('plan_produkcji', linia)
                    plan_join = f" LEFT JOIN {table_plan} p ON r.plan_id = p.id "
                    plan_select = ", p.produkt as plan_name"
                except Exception:
                    plan_join = ""
                    plan_select = ", NULL as plan_name"

                def _fetch_from_ruch_table(ruch_tbl):
                    q = (
                        f"SELECT r.id as ruch_id, r.surowiec_id, COALESCE(s.nazwa, r.surowiec_nazwa) as nazwa, "
                        f"s.lokalizacja, ABS(r.ilosc) as ilosc_pobrana, pal.nr_palety, pal.nr_partii, "
                        f"r.plan_id, r.autor_login, r.autor_data, r.zbiornik{plan_select} "
                        f"FROM {ruch_tbl} r "
                        f"LEFT JOIN {table_surowce} s ON r.surowiec_id = s.id "
                        f"LEFT JOIN {table_palety} pal ON r.surowiec_id = pal.id "
                        f"{plan_join} "
                        "WHERE r.typ_ruchu = 'PRODUKCJA' AND r.status = 'POTWIERDZONE' "
                        "AND COALESCE(NULLIF(TRIM(r.zbiornik), ''), '') <> '' "
                        "ORDER BY r.autor_data DESC, r.id DESC LIMIT %s"
                    )
                    cursor.execute(q, (limit,))
                    base_rows = cursor.fetchall() or []
                    if not base_rows:
                        return []

                    ruch_ids = [r['ruch_id'] for r in base_rows if r.get('ruch_id')]
                    zwrot_map = {}
                    korekta_map = {}
                    if ruch_ids:
                        for i in range(0, len(ruch_ids), 500):
                            chunk = ruch_ids[i:i+500]
                            fmt = ','.join(['%s'] * len(chunk))
                            cursor.execute(
                                f"SELECT ruch_zrodlowy_id, typ_ruchu, SUM(ilosc) as suma "
                                f"FROM {ruch_tbl} "
                                f"WHERE ruch_zrodlowy_id IN ({fmt}) AND typ_ruchu IN ('ZWROT', 'INWENTARYZACJA_PROD') "
                                f"GROUP BY ruch_zrodlowy_id, typ_ruchu",
                                chunk
                            )
                            for adjustment_row in cursor.fetchall() or []:
                                source_id = adjustment_row.get('ruch_zrodlowy_id')
                                movement_type = adjustment_row.get('typ_ruchu')
                                adjustment_total = float(adjustment_row.get('suma') or 0.0)
                                if movement_type == 'ZWROT':
                                    zwrot_map[source_id] = zwrot_map.get(source_id, 0.0) + adjustment_total
                                elif movement_type == 'INWENTARYZACJA_PROD':
                                    korekta_map[source_id] = korekta_map.get(source_id, 0.0) + adjustment_total

                    for r in base_rows:
                        rid = r.get('ruch_id')
                        r['ilosc_zwrocona'] = zwrot_map.get(rid, 0.0)
                        r['ilosc_korekta'] = korekta_map.get(rid, 0.0)

                    return base_rows

                rows = list(_fetch_from_ruch_table(table_ruch))
                if table_ruch == 'magazyn_agro_ruch':
                    try:
                        psd_rows = _fetch_from_ruch_table('magazyn_ruch')
                        for pr in psd_rows:
                            if _normalize_tank_code(pr.get('zbiornik')) in PRODUCTION_TANK_CODES:
                                rows.append(pr)
                        rows.sort(
                            key=lambda x: (
                                x.get('autor_data') or datetime.datetime.min,
                                int(x.get('ruch_id') or 0),
                            ),
                            reverse=True,
                        )
                    except Exception:
                        pass

                result = []
                for r in rows:
                    pobrana = float(r.get('ilosc_pobrana') or 0)
                    zwrocona = float(r.get('ilosc_zwrocona') or 0)
                    korekta = float(r.get('ilosc_korekta') or 0)
                    stan_systemowy = round(pobrana - zwrocona + korekta, 2)
                    if stan_systemowy <= 0:
                        continue

                    zbiornik = _normalize_tank_code(r.get('zbiornik'))
                    strefa = _classify_tank_zone(zbiornik)
                    rodzaj = 'DODATKI' if _is_additive_material(r.get('nazwa'), r.get('lokalizacja')) else 'SUROWCE'

                    result.append({
                        'ruch_id': r['ruch_id'],
                        'surowiec_id': r.get('surowiec_id'),
                        'nr_palety': r.get('nr_palety') or '',
                        'nr_partii': r.get('nr_partii') or '',
                        'nazwa': r.get('nazwa') or '',
                        'lokalizacja': r.get('lokalizacja') or '',
                        'zbiornik': zbiornik or '',
                        'strefa': strefa,
                        'rodzaj': rodzaj,
                        'ilosc_pobrana': pobrana,
                        'ilosc_zwrocona': zwrocona,
                        'ilosc_korekta': korekta,
                        'stan_systemowy': stan_systemowy,
                        'plan_id': r.get('plan_id'),
                        'plan_name': r.get('plan_name') or '',
                        'autor_login': r.get('autor_login') or '',
                        'data': r['autor_data'].strftime('%d.%m.%Y %H:%M') if r.get('autor_data') else '',
                    })

                return result
            finally:
                conn.close()

    @staticmethod
    def get_production_inventory_snapshot(limit=1000, linia='Agro', show_empty=False):
            """Zwraca aktualny snapshot produkcji: maksymalnie 1 surowiec na zbiornik.

            Snapshot wybiera najnowszy aktywny wpis (stan_systemowy > 0) dla każdego zbiornika.
            Gdy show_empty=True, zwraca również puste zdefiniowane zbiorniki.
            """
            rows = AgroTanksRepository.get_production_inventory(limit=limit, linia=linia)
            by_tank = {}

            for row in rows:
                tank_code = _normalize_tank_code(row.get('zbiornik'))
                if not tank_code or tank_code not in PRODUCTION_TANK_CODES:
                    continue
                if tank_code in by_tank:
                    continue

                item = dict(row)
                item['zbiornik'] = tank_code
                item['surowiec_nazwa'] = item.get('nazwa') or ''
                item['plan_nazwa'] = item.get('plan_name') or ''
                item['is_empty'] = False
                by_tank[tank_code] = item

            if show_empty:
                for tank_code in AgroTanksRepository.get_production_tanks().get('ALL', []):
                    if tank_code in by_tank:
                        continue
                    by_tank[tank_code] = {
                        'ruch_id': None,
                        'surowiec_id': None,
                        'nr_palety': '',
                        'nr_partii': '',
                        'nazwa': '',
                        'surowiec_nazwa': '',
                        'lokalizacja': '',
                        'zbiornik': tank_code,
                        'strefa': _classify_tank_zone(tank_code),
                        'rodzaj': '',
                        'ilosc_pobrana': 0.0,
                        'ilosc_zwrocona': 0.0,
                        'ilosc_korekta': 0.0,
                        'stan_systemowy': 0.0,
                        'plan_id': None,
                        'plan_name': '',
                        'plan_nazwa': '',
                        'autor_login': '',
                        'data': '',
                        'is_empty': True,
                    }

            def _tank_sort_key(item):
                tank = item.get('zbiornik') or ''
                zone = _classify_tank_zone(tank)
                zone_rank = {'BB': 0, 'MZ': 1, 'KO': 2, 'K': 3, 'INNE': 4, 'BRAK': 5}.get(zone, 9)
                return (zone_rank, tank)

            return sorted(by_tank.values(), key=_tank_sort_key)

    @staticmethod
    def get_production_tank_history(tank_code, limit=300, linia='Agro'):
            """Zwraca historię ruchów dla wskazanego zbiornika produkcyjnego."""
            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            normalized_tank = _normalize_tank_code(tank_code)
            if not normalized_tank:
                return []

            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                try:
                    table_plan = get_table_name('plan_produkcji', linia)
                    plan_join = f" LEFT JOIN {table_plan} p ON r.plan_id = p.id "
                    plan_select = ", p.produkt as plan_name"
                except Exception:
                    plan_join = ""
                    plan_select = ", NULL as plan_name"

                q = (
                    f"SELECT r.id, r.typ_ruchu, r.ilosc, r.ilosc_po, r.status, r.autor_login, r.autor_data, r.komentarz, "
                    f"COALESCE(s.nazwa, r.surowiec_nazwa) as surowiec_nazwa, r.plan_id, r.zbiornik{plan_select} "
                    f"FROM {table_ruch} r "
                    f"LEFT JOIN {table_surowce} s ON r.surowiec_id = s.id "
                    f"{plan_join} "
                    "WHERE UPPER(TRIM(COALESCE(r.zbiornik, ''))) = %s "
                    "AND r.typ_ruchu IN ('PRODUKCJA', 'ZWROT', 'INWENTARYZACJA_PROD') "
                    "ORDER BY r.autor_data DESC, r.id DESC LIMIT %s"
                )
                cursor.execute(q, (normalized_tank, limit))
                rows = cursor.fetchall()

                result = []
                for r in rows:
                    result.append({
                        'id': r.get('id'),
                        'typ_ruchu': r.get('typ_ruchu') or '',
                        'ilosc': float(r.get('ilosc') or 0),
                        'ilosc_po': float(r.get('ilosc_po') or 0),
                        'status': r.get('status') or '',
                        'autor_login': r.get('autor_login') or '',
                        'autor_data': r['autor_data'].strftime('%d.%m.%Y %H:%M') if r.get('autor_data') else '',
                        'komentarz': r.get('komentarz') or '',
                        'surowiec_nazwa': r.get('surowiec_nazwa') or '',
                        'plan_id': r.get('plan_id'),
                        'plan_name': r.get('plan_name') or '',
                        'zbiornik': _normalize_tank_code(r.get('zbiornik')) or normalized_tank,
                    })

                return result
            finally:
                conn.close()

    @staticmethod
    def adjust_production_inventory(ruch_id, actual_qty, worker_login, linia='Agro', komentarz=None):
            """Korekta stanu surowca będącego w produkcji (BB/MZ/KO) dla wskazanego ruchu PRODUKCJA."""
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute(
                    f"SELECT id, surowiec_id, COALESCE(surowiec_nazwa, '') as surowiec_nazwa, plan_id, zbiornik "
                    f"FROM {table_ruch} WHERE id = %s AND typ_ruchu = 'PRODUKCJA' AND status = 'POTWIERDZONE'",
                    (ruch_id,)
                )
                base_move = cursor.fetchone()
                if not base_move:
                    return False, 'Nie znaleziono ruchu PRODUKCJA do korekty.'

                cursor.execute(
                    f"SELECT ABS(COALESCE(ilosc, 0)) as ilosc_pobrana FROM {table_ruch} WHERE id = %s",
                    (ruch_id,)
                )
                pobrana_row = cursor.fetchone() or {}
                pobrana = float(pobrana_row.get('ilosc_pobrana') or 0)

                cursor.execute(
                    f"SELECT COALESCE(SUM(ilosc), 0) as ilosc_zwrocona FROM {table_ruch} "
                    "WHERE ruch_zrodlowy_id = %s AND typ_ruchu = 'ZWROT'",
                    (ruch_id,)
                )
                zwrot_row = cursor.fetchone() or {}
                zwrocona = float(zwrot_row.get('ilosc_zwrocona') or 0)

                cursor.execute(
                    f"SELECT COALESCE(SUM(ilosc), 0) as ilosc_korekta FROM {table_ruch} "
                    "WHERE ruch_zrodlowy_id = %s AND typ_ruchu = 'INWENTARYZACJA_PROD'",
                    (ruch_id,)
                )
                korekta_row = cursor.fetchone() or {}
                korekta = float(korekta_row.get('ilosc_korekta') or 0)

                current_qty = round(pobrana - zwrocona + korekta, 3)
                delta = round(float(actual_qty) - current_qty, 3)
                if abs(delta) < 0.001:
                    return True, None

                zbiornik_val = _normalize_tank_code(base_move.get('zbiornik'))
                opis = (komentarz or 'Inwentaryzacja produkcji').strip()
                if zbiornik_val:
                    opis = f"{opis} ({zbiornik_val})"

                cursor.execute(
                    f"INSERT INTO {table_ruch} "
                    "(surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, potwierdzil_login, potwierdzil_data, plan_id, komentarz, ruch_zrodlowy_id, zbiornik) "
                    "VALUES (%s, %s, 'INWENTARYZACJA_PROD', %s, %s, 'POTWIERDZONE', %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        base_move.get('surowiec_id'),
                        base_move.get('surowiec_nazwa') or None,
                        delta,
                        float(actual_qty),
                        worker_login,
                        datetime.datetime.now(),
                        worker_login,
                        datetime.datetime.now(),
                        base_move.get('plan_id'),
                        opis,
                        ruch_id,
                        zbiornik_val,
                    )
                )
                conn.commit()
                return True, None
            except Exception as e:
                conn.rollback()
                return False, str(e)
            finally:
                conn.close()

    @staticmethod
    def get_current_running_plan(linia='Agro'):
            """Return current running production plan info for given line or None.

            Returns dict: {'id': <int>, 'produkt': <str>} or None.
            """
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                try:
                    table_plan = get_table_name('plan_produkcji', linia)
                except Exception:
                    table_plan = get_table_name('plan_produkcji', None)
                cursor.execute(f"SELECT id, produkt FROM {table_plan} WHERE status='w toku' ORDER BY real_start DESC LIMIT 1")
                row = cursor.fetchone()
                if not row:
                    return None
                return { 'id': int(row[0]), 'produkt': row[1] }
            finally:
                conn.close()

    @staticmethod
    def get_active_workowanie_plan(linia='Agro', target_date=None, plan_id=None, conn=None):
            """Helper to find specifically an active Workowanie plan."""
            own_conn = conn is None
            if own_conn:
                conn = get_db_connection()
            cursor = None
            try:
                cursor = conn.cursor(dictionary=True)
                table_plan = get_table_name('plan_produkcji', linia)

                if plan_id:
                    cursor.execute(
                        f"SELECT id, produkt, data_planu, typ_produkcji, start_machine_counter, "
                        f"start_pallet_counter, opakowanie_id, status "
                        f"FROM {table_plan} WHERE id = %s",
                        (plan_id,)
                    )
                    return cursor.fetchone()

                base_query = (
                    f"SELECT id, produkt, data_planu, typ_produkcji, start_machine_counter, "
                    f"start_pallet_counter, opakowanie_id, status "
                    f"FROM {table_plan} WHERE status IN ('w toku', 'zawieszone') AND sekcja IN ('Workowanie', 'Czyszczenie')"
                )

                if target_date:
                    query = f"{base_query} AND DATE(data_planu) = %s ORDER BY FIELD(status, 'w toku', 'zawieszone') ASC, real_start DESC LIMIT 1"
                    cursor.execute(query, (target_date,))
                    return cursor.fetchone()

                # Prefer today's 'w toku' plan
                todays_query = f"{base_query} AND DATE(data_planu) = CURDATE() ORDER BY FIELD(status, 'w toku', 'zawieszone') ASC, real_start DESC LIMIT 1"
                cursor.execute(todays_query)
                plan = cursor.fetchone()
                if plan and plan.get('status') == 'w toku':
                    return plan

                # Check if ANY plan across all dates is 'w toku'
                in_progress_query = f"{base_query} AND status = 'w toku' ORDER BY real_start DESC LIMIT 1"
                cursor.execute(in_progress_query)
                in_prog = cursor.fetchone()
                if in_prog:
                    return in_prog

                if plan:
                    return plan

                fallback_query = f"{base_query} ORDER BY FIELD(status, 'w toku', 'zawieszone') ASC, real_start DESC LIMIT 1"
                cursor.execute(fallback_query)
                return cursor.fetchone()
            finally:
                if cursor is not None:
                    cursor.close()
                if own_conn:
                    conn.close()

    @staticmethod
    def get_finished_plans_of_day(linia='Agro', target_date=None, conn=None):
            """Helper to find finished Workowanie plans for a specific day."""
            own_conn = conn is None
            if own_conn:
                conn = get_db_connection()
            cursor = None
            try:
                cursor = conn.cursor(dictionary=True)
                table_plan = get_table_name('plan_produkcji', linia)
                
                query = f"SELECT id, produkt, data_planu, typ_produkcji, opakowanie_id FROM {table_plan} WHERE status='zakonczone' AND sekcja IN ('Workowanie', 'Czyszczenie')"
                params = []
                
                if target_date:
                    query += " AND DATE(data_planu) = %s"
                    params.append(target_date)
                else:
                    query += " AND DATE(data_planu) = CURDATE()"
                    
                query += " ORDER BY real_stop DESC"
                cursor.execute(query, params)
                return cursor.fetchall()
            finally:
                if cursor is not None:
                    cursor.close()
                if own_conn:
                    conn.close()

    @staticmethod
    def auto_register_pallet(plan_id, linia='AGRO', source_instance=None):
            """Automatically registers a 1000kg pallet for a given plan."""
            from app.utils.pallet_id import generate_pallet_id
            from app.core.audit import audit_log
            
            table_plan = get_table_name('plan_produkcji', linia)
            table_pal = get_table_name('palety_workowanie', linia)
            
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                
                from app.services.auto_label_service import AutoLabelService
                if not AutoLabelService.schema_ready(conn, cursor, linia):
                    return False

                # Acquire database-level lock to prevent concurrency race conditions
                cursor.execute("SELECT GET_LOCK('agro_pallet_register', 10)")
                lock_res = cursor.fetchone()
                if not lock_res or lock_res[0] != 1:
                    return False
                
                try:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                except Exception:
                    pass
                conn.commit()
                
                # Fetch plan info
                cursor.execute(f"SELECT produkt, sekcja FROM {table_plan} WHERE id=%s", (plan_id,))
                plan_row = cursor.fetchone()
                if not plan_row:
                    return False
                
                plan_produkt, plan_sekcja = plan_row
                if plan_sekcja not in ('Workowanie', 'Czyszczenie'):
                    return False

                # Blokada auto-rejestracji palety podczas lub po opróżnianiu paletyzatora
                try:
                    import time as _py_time
                    from app.services.mqtt_service import get_latest_data
                    m_data = get_latest_data()
                    is_emptying = bool(m_data.get('oproznianie') or m_data.get('is_emptying'))
                    last_empty_ts = float(m_data.get('last_oproznianie_ts') or 0)

                    # Sprawdź czy w bazie nie ma już palety z opróżniania dla tego planu
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {table_pal} WHERE plan_id = %s AND (waga < 1000) AND (status IS NULL OR status != 'rezerwacja')",
                        (plan_id,)
                    )
                    empty_row = cursor.fetchone()
                    has_emptying_pallet = bool(empty_row and empty_row[0] > 0)

                    if is_emptying or (_py_time.time() - last_empty_ts < 300 if last_empty_ts > 0 else False) or has_emptying_pallet:
                        logger.warning(
                            "[OPRÓŻNIANIE BLOKADA] Zablokowano automatyczną rejestrację pełnej palety dla plan_id=%s. "
                            "Trwa/odbyło się opróżnianie paletyzatora (oproznianie=%s, delta=%.1fs, has_emptying_pallet=%s). Priorytet: ręczne potwierdzenie operatora.",
                            plan_id, is_emptying, _py_time.time() - last_empty_ts if last_empty_ts else 0, has_emptying_pallet
                        )
                        return False
                except Exception as empty_chk_err:
                    logger.warning("[OPRÓŻNIANIE BLOKADA] Błąd sprawdzania statusu opróżniania: %s", empty_chk_err)

                waga_input = 1000
                user_login = 'System'
                source_instance = str(source_instance or 'unknown')[:120]
                cooldown_seconds = max(60.0, _get_auto_pallet_cooldown_seconds())
                
                # 1. Check DB-level time difference on active pallets in palety_agro using MySQL server time
                cursor.execute(
                    f"SELECT id, data_dodania, nr_palety, nr_palety_lp FROM {table_pal} "
                    f"WHERE plan_id = %s AND (status IS NULL OR status != 'rezerwacja') "
                    f"ORDER BY id DESC LIMIT 1 FOR UPDATE",
                    (plan_id,)
                )
                last_pallet_row = cursor.fetchone()
                if last_pallet_row and last_pallet_row[1] is not None:
                    last_pal_id, last_data_dodania, last_nr_pal, last_lp = last_pallet_row
                    cursor.execute("SELECT ABS(TIMESTAMPDIFF(SECOND, %s, NOW()))", (last_data_dodania,))
                    diff_res = cursor.fetchone()
                    if diff_res and diff_res[0] is not None:
                        time_diff = float(diff_res[0])
                        if time_diff < cooldown_seconds:
                            logger.warning(
                                "[COOLDOWN / TRAP] Skipped auto-registering pallet for plan_id=%s (source=%s). "
                                "Last pallet #%s (%s) added %.1fs ago (min cooldown %.1fs).",
                                plan_id,
                                source_instance,
                                last_lp or last_pal_id,
                                last_nr_pal,
                                time_diff,
                                cooldown_seconds,
                            )
                            try:
                                from app.services.pakowaczka_signal_trap_service import PakowaczkaSignalTrapService
                                PakowaczkaSignalTrapService.log_signal(
                                    decision='TRAPPED_COOLDOWN',
                                    source_machine='PAKOWACZKA',
                                    plan_id=plan_id,
                                    produkt=plan_produkt,
                                    details=f"Zablokowano duplikat: ostatnia paleta #{last_lp or last_pal_id} dodana {time_diff:.1f}s temu (wymagane min. {cooldown_seconds:.0f}s)",
                                    instance_id=source_instance,
                                )
                            except Exception:
                                pass
                            return False

                # 2. Check palety_historia for recent USUNIECIE or UTWORZENIE on this plan
                #    so deleting the latest pallet from palety_agro does not erase the cooldown anchor!
                try:
                    cursor.execute(
                        "SELECT id, akcja, nr_palety, ABS(TIMESTAMPDIFF(SECOND, data_operacji, NOW())) "
                        "FROM palety_historia "
                        "WHERE linia = %s AND akcja IN ('USUNIECIE', 'UTWORZENIE') "
                        "AND (lokalizacja_zrodlowa LIKE %s OR lokalizacja_docelowa LIKE %s) "
                        "ORDER BY id DESC LIMIT 1",
                        (str(linia).upper(), f"Zlecenie #{plan_id}%", f"Zlecenie #{plan_id}%"),
                    )
                    hist_row = cursor.fetchone()
                    if hist_row and hist_row[3] is not None:
                        hist_id, hist_akcja, hist_nr_pal, hist_diff = hist_row[0], hist_row[1], hist_row[2], float(hist_row[3])
                        if hist_diff < cooldown_seconds:
                            logger.warning(
                                "[COOLDOWN / HISTORIA] Skipped auto-registering pallet for plan_id=%s (source=%s). "
                                "Recent %s of pallet %s (hist_id=%s) %.1fs ago (min cooldown %.1fs).",
                                plan_id,
                                source_instance,
                                hist_akcja,
                                hist_nr_pal,
                                hist_id,
                                hist_diff,
                                cooldown_seconds,
                            )
                            try:
                                from app.services.pakowaczka_signal_trap_service import PakowaczkaSignalTrapService
                                PakowaczkaSignalTrapService.log_signal(
                                    decision='TRAPPED_COOLDOWN',
                                    source_machine='PAKOWACZKA',
                                    plan_id=plan_id,
                                    produkt=plan_produkt,
                                    details=f"Zablokowano auto-dodanie po {hist_akcja} palety ({hist_nr_pal or hist_id}) {hist_diff:.1f}s temu (wymagane min. {cooldown_seconds:.0f}s)",
                                    instance_id=source_instance,
                                )
                            except Exception:
                                pass
                            return False
                except Exception as hist_chk_err:
                    logger.debug("History cooldown check skipped: %s", hist_chk_err)
                
                nr_palety_czyszczenie = None
                is_czyszczenie = (plan_sekcja == 'Czyszczenie' or (plan_produkt and 'czyszczenie' in plan_produkt.lower()))
                if is_czyszczenie:
                    cursor.execute(
                        f"SELECT skan_sscc FROM {table_plan} WHERE (id = %s OR id = (SELECT COALESCE(zasyp_id, -1) FROM {table_plan} WHERE id = %s)) AND skan_sscc IS NOT NULL AND skan_sscc <> '' LIMIT 1",
                        (plan_id, plan_id)
                    )
                    sscc_row = cursor.fetchone()
                    if sscc_row and sscc_row[0]:
                        nr_palety_czyszczenie = sscc_row[0].strip()
                    if plan_produkt and 'czyszczenie' in plan_produkt.lower():
                        nazwa_czyszczenie = "Mąka mix do Lnu"
                        cursor.execute(f"UPDATE {table_plan} SET produkt = %s WHERE id = %s", (nazwa_czyszczenie, plan_id))
                        plan_produkt = nazwa_czyszczenie

                nr_palety = None
                paleta_id = None
                nr_palety_lp = None

                pallet_type = 'surowiec' if is_czyszczenie else 'wyrób gotowy'

                # Consume the oldest reserved label first, if available.
                cursor.execute(
                    f"SELECT id, nr_palety FROM {table_pal} WHERE plan_id = %s AND COALESCE(status, '') = 'rezerwacja' ORDER BY id ASC LIMIT 1",
                    (plan_id,),
                )
                reserved_row = cursor.fetchone()

                if reserved_row:
                    paleta_id = reserved_row[0]
                    nr_palety = reserved_row[1]
                    if not nr_palety or (is_czyszczenie and (nr_palety == nr_palety_czyszczenie or not nr_palety.startswith('SUR'))):
                        nr_palety = generate_pallet_id(linia, pallet_type)
                    cursor.execute(
                        f"UPDATE {table_pal} SET waga = %s, tara = 25, waga_brutto = 0, data_dodania = NOW(), status = 'do_przyjecia', dodal_login = %s, nr_palety = %s, auto_label_state = 'pending' WHERE id = %s",
                        (waga_input, user_login, nr_palety, paleta_id),
                    )
                else:
                    nr_palety = generate_pallet_id(linia, pallet_type)
                    cursor.execute(
                        f"INSERT INTO {table_pal} (plan_id, waga, tara, waga_brutto, data_dodania, status, dodal_login, nr_palety, auto_label_state) VALUES (%s, %s, 25, 0, NOW(), 'do_przyjecia', %s, %s, 'pending')",
                        (plan_id, waga_input, user_login, nr_palety),
                    )
                    paleta_id = cursor.lastrowid if hasattr(cursor, 'lastrowid') else None

                if is_czyszczenie and paleta_id:
                    try:
                        from app.services.warehouse_pallet_service import WarehousePalletService
                        from flask import current_app
                        app_ctx = current_app._get_current_object() if current_app else None
                        WarehousePalletService.potwierdz_palete(
                            paleta_id=paleta_id,
                            linia=linia,
                            user_login=user_login,
                            app_obj=app_ctx,
                            update_paleta_workowanie=None,
                            update_paleta_magazyn=None,
                            is_ajax=True,
                            safe_return_url=None
                        )
                    except Exception as auto_zatw_err:
                        logger.warning("Auto-confirmation of czyszczenie pallet %s failed: %s", paleta_id, auto_zatw_err)
                
                # Update plan tonnage
                cursor.execute(
                    f"UPDATE {table_plan} SET tonaz_rzeczywisty = COALESCE(tonaz_rzeczywisty, 0) + %s WHERE id = %s",
                    (waga_input, plan_id),
                )
                
                # Compute sequential pallet number (nr_palety_lp) for this plan and store it if column exists
                try:
                    if paleta_id:
                        cursor.execute(f"SHOW COLUMNS FROM {table_pal} LIKE 'nr_palety_lp'")
                        if cursor.fetchone():
                            cursor.execute(f"SELECT nr_palety_lp FROM {table_pal} WHERE id = %s", (paleta_id,))
                            cur_lp = cursor.fetchone()
                            cur_lp_val = None
                            if cur_lp and cur_lp[0] is not None:
                                try:
                                    cur_lp_val = int(cur_lp[0])
                                except (ValueError, TypeError):
                                    cur_lp_val = None

                            if cur_lp_val is not None and cur_lp_val > 0:
                                nr_palety_lp = cur_lp_val
                            else:
                                cursor.execute(
                                    f"SELECT COALESCE(MAX(nr_palety_lp), 0) FROM {table_pal} WHERE plan_id = %s AND id != %s",
                                    (plan_id, paleta_id),
                                )
                                max_res = cursor.fetchone()
                                max_lp = 0
                                if max_res and max_res[0] is not None:
                                    try:
                                        max_lp = int(max_res[0])
                                    except (ValueError, TypeError):
                                        max_lp = 0

                                if max_lp == 0:
                                    cursor.execute(f"SELECT COUNT(*) FROM {table_pal} WHERE plan_id = %s AND id <= %s", (plan_id, paleta_id))
                                    res_lp = cursor.fetchone()
                                    try:
                                        nr_palety_lp = int(res_lp[0]) if (res_lp and res_lp[0]) else 1
                                    except (ValueError, TypeError):
                                        nr_palety_lp = 1
                                else:
                                    nr_palety_lp = max_lp + 1
                                cursor.execute(f"UPDATE {table_pal} SET nr_palety_lp = %s WHERE id = %s", (nr_palety_lp, paleta_id))
                except Exception as lp_err:
                    logger.warning("Failed to compute nr_palety_lp: %s", lp_err)

                conn.commit()
                
                # Ensure status is updated (e.g. from 'w toku' to 'zakonczone' if target reached, though usually stays 'w toku')
                from app.services.planning.status import PlanningStatusService
                try:
                    PlanningStatusService.ensure_status_after_tonaz_update(plan_id, linia=linia)
                except Exception:
                    pass

                if paleta_id:
                    try:
                        from app.services.auto_label_service import AutoLabelService
                        AutoLabelService.queue_for_pallet(conn, cursor, paleta_id, linia)
                    except Exception:
                        conn.rollback()
                        logger.exception('Auto-label remains pending for pallet %s, plan %s', paleta_id, plan_id)
                try:
                    from app.services.pakowaczka_signal_trap_service import PakowaczkaSignalTrapService
                    PakowaczkaSignalTrapService.log_signal(
                        decision='REGISTERED_PALLET',
                        source_machine='PAKOWACZKA',
                        plan_id=plan_id,
                        produkt=plan_produkt,
                        pallet_id=paleta_id,
                        nr_palety=nr_palety,
                        nr_palety_lp=nr_palety_lp,
                        details=f"Pomyślnie zarejestrowano paletę #{nr_palety_lp} ({nr_palety}) 1000kg",
                        instance_id=source_instance,
                    )
                except Exception:
                    pass

                audit_log(
                    'System: Automatycznie dodano paletę',
                    f'plan_id={plan_id}, produkt={plan_produkt}, waga={waga_input} kg, source_instance={source_instance}',
                )
                return True
            finally:
                try:
                    cursor.execute("SELECT RELEASE_LOCK('agro_pallet_register')")
                    cursor.fetchone()
                except Exception:
                    pass
                conn.close()

    @staticmethod
    def rename_pallet(surowiec_id, new_name, worker_login, linia='Agro'):
            table_surowce = get_table_name('magazyn_surowce', linia)
            table_ruch = get_table_name('magazyn_ruch', linia)
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                # get current qty
                cursor.execute(f"SELECT stan_magazynowy FROM {table_surowce} WHERE id = %s", (surowiec_id,))
                row = cursor.fetchone()
                if not row:
                    return False
                stan = row[0]

                # update name
                cursor.execute(f"UPDATE {table_surowce} SET nazwa = %s WHERE id = %s", (new_name, surowiec_id))

                # insert history record for audit
                cursor.execute(
                    f"INSERT INTO {table_ruch} (surowiec_id, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, potwierdzil_login, potwierdzil_data, komentarz) "
                    "VALUES (%s, 'KOREKTA', %s, %s, 'POTWIERDZONE', %s, %s, %s, %s, %s)",
                    (surowiec_id, 0, stan, worker_login, datetime.datetime.now(), worker_login, datetime.datetime.now(), f'Zmiana nazwy na: {new_name}')
                )
                conn.commit()
                return True
            finally:
                conn.close()
