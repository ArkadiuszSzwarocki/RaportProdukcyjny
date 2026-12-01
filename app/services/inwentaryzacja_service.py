
from app.db import get_db_connection, get_table_name
from datetime import datetime
import json
import re
from app.services.warehouse_history.movement_recorder import MovementRecorder

class InwentaryzacjaService:
    ID_PREFIX_MAP = {
        'surowiec': 'SUR',
        'opakowanie': 'OPK',
        'dodatek': 'DOD',
        'wyrób gotowy': 'PAL',
        'wyrob gotowy': 'PAL',
    }

    @staticmethod
    def normalize_loc_key(loc_str):
        if not loc_str:
            return ''
        l = re.sub(r'[^A-Z0-9]', '', str(loc_str).strip().upper())
        if l and l[0].isdigit() and len(l) == 6:
            l = 'R' + l
        match = re.match(r'^R?(\d{1,2})(\d{2})(\d{2})$', l)
        if match:
            rack = match.group(1).zfill(2)
            col = match.group(2)
            row = match.group(3)
            return f"R{rack}{col}{row}"
        return l


    @staticmethod
    def _build_display_id(typ_palety, item_id, nr_palety=None):
        if nr_palety:
            return nr_palety

        pallet_type = str(typ_palety or '').strip().lower()
        prefix = InwentaryzacjaService.ID_PREFIX_MAP.get(pallet_type)
        if not prefix:
            # Fallback keeps legacy behavior only for unknown types.
            prefix = (pallet_type[:3].upper() if pallet_type else 'ID')

        return f"{prefix}-{item_id}"

    @staticmethod
    def szukaj_globalnie_palety(sscc_lub_id: str, sesja_id=None):
        """
        Przeszukuje całą bazę (magazyn_palety, magazyn_palety_agro, magazyn_surowce, magazyn_opakowania, magazyn_dodatki)
        w poszukiwaniu palety po nr_palety (SSCC), prefiksie ID (np. SUR-1357) lub ID.
        Zwraca dict z danymi palety lub None.
        """
        raw_code = str(sscc_lub_id or '').strip().upper()
        if not raw_code:
            return None
            
        clean_code = raw_code.replace('(00)', '').replace(']C1', '').strip()
        
        # Check if ID passed directly or with prefix like SUR-1357, PAL-123, etc.
        extracted_id = None
        if clean_code.isdigit():
            extracted_id = int(clean_code)
        else:
            match = re.search(r'^[A-Z]+-(\d+)$', clean_code)
            if match:
                extracted_id = int(match.group(1))

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            found_row = None
            
            # 1. Surowce
            if extracted_id is not None:
                cursor.execute(
                    "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Surowiec' as typ, linia, COALESCE(jednostka, 'kg') as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_surowce WHERE id = %s OR UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                    (extracted_id, raw_code, clean_code)
                )
            else:
                cursor.execute(
                    "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Surowiec' as typ, linia, COALESCE(jednostka, 'kg') as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_surowce WHERE UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                    (raw_code, clean_code)
                )
            found_row = cursor.fetchone()

            # 2. Opakowania (w tym podrolki ROL... -> zawsze rozwiązuj do palety matki)
            scanned_subroll = None
            if not found_row and clean_code.startswith('ROL'):
                try:
                    from app.repositories.packaging_subroll_repository import PackagingSubrollRepository
                    sub_row = PackagingSubrollRepository.find_by_roll_code(cursor, clean_code)
                    if sub_row and str(sub_row.get('status') or '').upper() == 'NA_PALECIE':
                        cursor.execute(
                            "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Opakowanie' as typ, linia, 'szt' as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_opakowania WHERE id = %s LIMIT 1",
                            (int(sub_row['parent_opakowanie_id']),),
                        )
                        found_row = cursor.fetchone()
                        if found_row:
                            scanned_subroll = {
                                'id': int(sub_row['id']),
                                'kod_rolki': str(sub_row['kod_rolki']).strip().upper(),
                                'nr_rolki': int(sub_row.get('nr_rolki') or 1),
                                'ilosc_szt': int(sub_row.get('ilosc_szt') or 0),
                                'waga_kg': float(sub_row['waga_kg']) if sub_row.get('waga_kg') is not None else None,
                            }
                except Exception:
                    pass

            if not found_row:
                if extracted_id is not None:
                    cursor.execute(
                        "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Opakowanie' as typ, linia, 'szt' as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_opakowania WHERE id = %s OR UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                        (extracted_id, raw_code, clean_code)
                    )
                else:
                    cursor.execute(
                        "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Opakowanie' as typ, linia, 'szt' as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_opakowania WHERE UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                        (raw_code, clean_code)
                    )
                found_row = cursor.fetchone()

            # Dołącz aktywne podrolki do palety matki opakowań
            if found_row and (found_row.get('typ') or '').lower() == 'opakowanie':
                try:
                    from app.repositories.packaging_subroll_repository import PackagingSubrollRepository
                    raw_subs = PackagingSubrollRepository.list_active_by_parent(cursor, int(found_row['id']))
                    if raw_subs:
                        subrolls_list = [
                            {
                                'id': int(r['id']),
                                'kod_rolki': str(r['kod_rolki']).strip().upper(),
                                'nr_rolki': int(r.get('nr_rolki') or 1),
                                'ilosc_szt': int(r.get('ilosc_szt') or 0),
                                'waga_kg': float(r['waga_kg']) if r.get('waga_kg') is not None else None,
                            }
                            for r in raw_subs
                        ]
                        assigned_sum = sum(s['ilosc_szt'] for s in subrolls_list)
                        total_stock = int(round(float(found_row.get('waga') or 0)))
                        found_row['subrolls'] = subrolls_list
                        found_row['unassigned_szt'] = max(0, total_stock - assigned_sum)
                        if scanned_subroll:
                            found_row['scanned_subroll'] = scanned_subroll
                except Exception:
                    pass

            # 3. Dodatki
            if not found_row:
                if extracted_id is not None:
                    cursor.execute(
                        "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Dodatek' as typ, linia, COALESCE(jednostka, 'kg') as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_dodatki WHERE id = %s OR UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                        (extracted_id, raw_code, clean_code)
                    )
                else:
                    cursor.execute(
                        "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy as waga, lokalizacja, 'Dodatek' as typ, linia, COALESCE(jednostka, 'kg') as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_dodatki WHERE UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (stan_magazynowy > 0) DESC, id DESC LIMIT 1",
                        (raw_code, clean_code)
                    )
                found_row = cursor.fetchone()

            # 4. Wyroby gotowe (PSD i AGRO)
            if not found_row:
                wg_tables = ['magazyn_palety_agro', 'magazyn_palety'] if clean_code.startswith('AGR') else ['magazyn_palety', 'magazyn_palety_agro']
                for table in wg_tables:
                    line_default = 'AGRO' if table == 'magazyn_palety_agro' else 'PSD'
                    if extracted_id is not None:
                        cursor.execute(
                            f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as waga, lokalizacja, 'Wyrób gotowy' as typ, COALESCE(linia, %s) as linia, 'kg' as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM {table} WHERE id = %s OR UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (waga_netto > 0) DESC, id DESC LIMIT 1",
                            (line_default, extracted_id, raw_code, clean_code)
                        )
                    else:
                        cursor.execute(
                            f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as waga, lokalizacja, 'Wyrób gotowy' as typ, COALESCE(linia, %s) as linia, 'kg' as jednostka, data_produkcji, data_przydatnosci, typ_opakowania FROM {table} WHERE UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s ORDER BY (lokalizacja NOT LIKE '%%OCZEK%%') DESC, (waga_netto > 0) DESC, id DESC LIMIT 1",
                            (line_default, raw_code, clean_code)
                        )
                    found_row = cursor.fetchone()
                    if found_row:
                        break



            # 5. Sprawdź czy paleta została już zeskanowana w bieżącej sesji
            if found_row and sesja_id:
                typ_map = 'PAL'
                t_low = (found_row.get('typ') or '').lower()
                if 'surowiec' in t_low: typ_map = 'surowiec'
                elif 'opakowanie' in t_low: typ_map = 'opakowanie'
                elif 'dodatek' in t_low: typ_map = 'dodatek'
                
                cursor.execute(
                    "SELECT id, waga_faktyczna, lokalizacja, data_wpisu FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND (UPPER(nr_palety) = %s OR UPPER(nr_palety) = %s OR (paleta_id = %s AND typ_palety = %s)) ORDER BY id DESC LIMIT 1",
                    (sesja_id, raw_code, clean_code, found_row['id'], typ_map)
                )
                counted_row = cursor.fetchone()
                if counted_row:
                    found_row['already_counted'] = True
                    found_row['previous_weight'] = counted_row['waga_faktyczna']
                    found_row['previous_location'] = counted_row['lokalizacja']
                    found_row['counted_at'] = str(counted_row['data_wpisu'])

            return found_row
        except Exception as e:
            print(f"Error szukaj_globalnie_palety: {e}")
            return None
        finally:
            conn.close()



    @staticmethod
    def get_active_session(linia=None):
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT * FROM magazyn_inwentaryzacja_sesje WHERE status = 'OPEN' LIMIT 1"
            )
            return cursor.fetchone()
        finally:
            conn.close()

    @staticmethod
    def get_active_sessions():
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT * FROM magazyn_inwentaryzacja_sesje WHERE status = 'OPEN' ORDER BY created_at DESC"
            )
            return cursor.fetchall()
        finally:
            conn.close()

    @staticmethod
    def start_session(linia, user_login, comment='', lokalizacja='Wszystko'):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT GET_LOCK(CONCAT('warehouse-inventory:', LEFT(SHA2(DATABASE(), 256), 32)), 10)")
            if cursor.fetchone()[0] != 1:
                return False, 'Trwa otwieranie inwentaryzacji. Spróbuj ponownie.'
            try:
                cursor.execute(
                    "SELECT 1 FROM magazyn_dozwolone_lokalizacje WHERE UPPER(TRIM(nazwa)) = %s LIMIT 1",
                    (lokalizacja,),
                )
                if not cursor.fetchone():
                    return False, 'Wybierz lokalizację z listy.'
                cursor.execute(
                    "SELECT 1 FROM magazyn_inwentaryzacja_sesje "
                    "WHERE status IN ('OPEN', 'CLOSED') AND UPPER(TRIM(lokalizacja)) = %s LIMIT 1",
                    (lokalizacja,),
                )
                if cursor.fetchone():
                    return False, 'Dla tej lokalizacji istnieje niezatwierdzona inwentaryzacja.'
                cursor.execute(
                    "INSERT INTO magazyn_inwentaryzacja_sesje (linia, created_by, comment, lokalizacja) VALUES (%s, %s, %s, %s)",
                    ('GLOBAL', user_login, comment, lokalizacja),
                )
                session_id = cursor.lastrowid
                conn.commit()
                return True, session_id
            finally:
                conn.rollback()
                cursor.execute("SELECT RELEASE_LOCK(CONCAT('warehouse-inventory:', LEFT(SHA2(DATABASE(), 256), 32)))")
                cursor.fetchone()
        finally:
            conn.close()

    @staticmethod
    def get_rack_data(rack_prefix, sesja_id=None):
        """Fetch all items for all locations starting with rack_prefix (e.g. 'R01')."""
        conn = get_db_connection()
        all_items = {} # Map location -> [items]
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Fetch all entries in this session for this rack
            counted_map = {} # Key: f"{typ_palety}_{paleta_id}" -> row
            new_items_list = [] # List of new items (paleta_id is None)
            
            # Prepare LIKE patterns for robust matching
            clean_prefix = re.sub(r'[^A-Z0-9]', '', str(rack_prefix).strip().upper())
            if clean_prefix.startswith('R'):
                clean_prefix = clean_prefix[1:]
            num = clean_prefix.lstrip('0')
            p_01 = clean_prefix.zfill(2)
            p_1 = num or "0"

            p_list = list(dict.fromkeys([
                f"{p_01}%",
                f"R{p_01}%",
                f"R-{p_01}%",
                f"R{p_1}%",
                f"R-{p_1}%",
            ]))
            like_conditions = " OR ".join(["UPPER(TRIM(lokalizacja)) LIKE %s"] * len(p_list))
            like_clause = f"({like_conditions})"
            params = tuple(p_list)

            if sesja_id:
                cursor.execute(
                    f"SELECT id, paleta_id, nr_palety, typ_palety, nazwa, nr_partii, waga_systemowa, waga_faktyczna, lokalizacja, data_produkcji, data_przydatnosci, typ_opakowania, linia, jednostka FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND {like_clause}",
                    (sesja_id, *params)
                )
                for row in cursor.fetchall():
                    if row['paleta_id']:
                        counted_map[f"{row['typ_palety']}_{row['paleta_id']}"] = row
                    else:
                        new_items_list.append(row)

            hall_contexts = ['PSD', 'AGRO']

            matched_keys = set()
            # Helper to add items to map
            def add_to_map(rows, source_table=None):
                for r in rows:
                    if source_table:
                        r['source_table'] = source_table
                    clean_sscc = str(r.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
                    t_norm = (r.get('typ_palety') or '').lower()
                    key = f"{t_norm}_{r['id']}"
                    
                    matched_entry = None
                    if key in counted_map:
                        matched_entry = counted_map[key]
                        matched_keys.add(key)
                    elif clean_sscc and clean_sscc in counted_map:
                        matched_entry = counted_map[clean_sscc]
                        matched_keys.add(clean_sscc)
                        
                    if matched_entry:
                        raw_loc = matched_entry['lokalizacja']
                        r['counted'] = True
                        r['waga_faktyczna'] = matched_entry['waga_faktyczna']
                        r['jednostka'] = matched_entry['jednostka'] or 'kg'
                    else:
                        raw_loc = r['lokalizacja']
                        r['counted'] = False
                        r['waga_faktyczna'] = None
                        r['jednostka'] = r.get('jednostka') or 'kg'
                        
                    loc = InwentaryzacjaService.normalize_loc_key(raw_loc)
                    r['lokalizacja'] = loc # update it so frontend gets consistent value
                    
                    if loc not in all_items: all_items[loc] = []
                    r['displayId'] = InwentaryzacjaService._build_display_id(
                        r.get('typ_palety'),
                        r.get('id'),
                        r.get('nr_palety')
                    )
                    
                    # Deduplicate in this location by SSCC
                    if clean_sscc:
                        existing_idx = next((i for i, it in enumerate(all_items[loc]) if str(it.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper() == clean_sscc), None)
                        if existing_idx is not None:
                            existing = all_items[loc][existing_idx]
                            p_is_agro = str(r.get('linia') or '').upper() == 'AGRO' or clean_sscc.startswith('AGR')
                            if (p_is_agro and source_table == 'magazyn_palety_agro') or (not existing.get('counted') and r.get('counted')):
                                if existing.get('counted'):
                                    r['counted'] = True
                                    r['waga_faktyczna'] = existing.get('waga_faktyczna')
                                    r['jednostka'] = existing.get('jednostka') or r.get('jednostka')
                                all_items[loc][existing_idx] = r
                            continue
                    
                    all_items[loc].append(r)


            # LIKE patterns were already defined above in this function.

            # 1. Surowce
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'surowiec' as typ_palety, linia, jednostka, typ_opakowania FROM magazyn_surowce WHERE {like_clause} AND stan_magazynowy > 0", 
                params
            )
            add_to_map(cursor.fetchall(), source_table='magazyn_surowce')
            
            # 2. Opakowania
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'opakowanie' as typ_palety, linia, 'szt' as jednostka, typ_opakowania FROM magazyn_opakowania WHERE {like_clause} AND stan_magazynowy > 0", 
                params
            )
            add_to_map(cursor.fetchall(), source_table='magazyn_opakowania')

            # 2.5 Dodatki
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'dodatek' as typ_palety, linia, 'kg' as jednostka, typ_opakowania FROM magazyn_dodatki WHERE {like_clause} AND stan_magazynowy > 0", 
                params
            )
            add_to_map(cursor.fetchall(), source_table='magazyn_dodatki')

            # 3. Wyroby Gotowe
            for hall in hall_contexts:
                table = get_table_name('magazyn_palety', hall)
                cursor.execute(
                    f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'wyrób gotowy' as typ_palety, linia, 'kg' as jednostka, typ_opakowania FROM {table} WHERE {like_clause} AND waga_netto > 0", 
                    params
                )
                add_to_map(cursor.fetchall(), source_table=table)
            
            # 4. Add newly created items (paleta_id is None)
            for new_p in new_items_list:
                if new_p['nazwa'] != 'PUSTE GNIAZDO' and (new_p['waga_faktyczna'] is not None and new_p['waga_faktyczna'] <= 0):
                    continue
                loc = InwentaryzacjaService.normalize_loc_key(new_p['lokalizacja'])
                if loc not in all_items: all_items[loc] = []
                
                # Build synthetic pallet object
                synthetic = {
                    "id": None,
                    "nr_palety": new_p['nr_palety'],
                    "nazwa": new_p['nazwa'],
                    "nr_partii": new_p['nr_partii'],
                    "stan_magazynowy": 0,
                    "lokalizacja": loc,
                    "data_produkcji": new_p['data_produkcji'].strftime('%Y-%m-%d') if hasattr(new_p['data_produkcji'], 'strftime') else new_p['data_produkcji'],
                    "data_przydatnosci": new_p['data_przydatnosci'].strftime('%Y-%m-%d') if hasattr(new_p['data_przydatnosci'], 'strftime') else new_p['data_przydatnosci'],
                    "typ_palety": new_p['typ_palety'],
                    "typ_opakowania": new_p.get('typ_opakowania'),
                    "linia": new_p['linia'],
                    "displayId": new_p['nr_palety'] if new_p['nr_palety'] else f"NEW-{new_p['id']}",
                    "counted": True,
                    "waga_faktyczna": new_p['waga_faktyczna'],
                    "jednostka": new_p['jednostka'] or 'kg'
                }
                all_items[loc].append(synthetic)
            
            # 5. Add system items that were counted here but belong to another location in the system
            for key, row in counted_map.items():
                if key not in matched_keys:
                    loc = InwentaryzacjaService.normalize_loc_key(row['lokalizacja'])
                    if loc not in all_items: all_items[loc] = []
                    synthetic = {
                        "id": row['paleta_id'],
                        "nr_palety": row['nr_palety'],
                        "nazwa": row['nazwa'],
                        "nr_partii": row['nr_partii'],
                        "stan_magazynowy": row['waga_systemowa'],
                        "lokalizacja": loc,
                        "data_produkcji": row['data_produkcji'].strftime('%Y-%m-%d') if hasattr(row['data_produkcji'], 'strftime') else row['data_produkcji'],
                        "data_przydatnosci": row['data_przydatnosci'].strftime('%Y-%m-%d') if hasattr(row['data_przydatnosci'], 'strftime') else row['data_przydatnosci'],
                        "typ_palety": row['typ_palety'],
                        "typ_opakowania": row.get('typ_opakowania'),
                        "linia": row['linia'],
                        "displayId": InwentaryzacjaService._build_display_id(row.get('typ_palety'), row.get('paleta_id'), row.get('nr_palety')),
                        "counted": True,
                        "waga_faktyczna": row['waga_faktyczna'],
                        "jednostka": row['jednostka'] or 'kg'
                    }
                    all_items[loc].append(synthetic)
                    
            return all_items
        except Exception as e:
            print(f"Error in get_rack_data: {e}")
            return {}
        finally:
            conn.close()

    @staticmethod
    def get_pallets_at_location(lokalizacja, sesja_id=None):
        conn = get_db_connection()
        all_pallets = []
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Fetch all counted entries for this location
            counted_by_sscc = {} # Key: clean SSCC -> row
            counted_by_id = {}   # Key: f"{typ_palety}_{paleta_id}" -> row
            all_counted_rows = []
            
            # Prepare IN variants for robust matching
            norm_loc = InwentaryzacjaService.normalize_loc_key(lokalizacja)
            loc_variants_set = {lokalizacja.strip().upper(), norm_loc}
            
            match = re.match(r'^R(\d{2})(\d{2})(\d{2})$', norm_loc)
            if match:
                r_no, c_no, ro_no = match.group(1), match.group(2), match.group(3)
                loc_variants_set.update([
                    f"R-{r_no}-{c_no}-{ro_no}",
                    f"R{r_no}-{c_no}-{ro_no}",
                    f"R-{int(r_no)}-{int(c_no)}-{int(ro_no)}",
                    f"R{int(r_no)}-{int(c_no)}-{int(ro_no)}",
                    f"{r_no}{c_no}{ro_no}",
                    f"{r_no}-{c_no}-{ro_no}"
                ])
            if norm_loc in ('LP01', 'MASZYNA'):
                loc_variants_set.update(['LP01', 'MASZYNA'])
            if norm_loc in ('MP01', 'MPO1'):
                loc_variants_set.update(['MP01', 'MPO1'])
            loc_variants = tuple(loc_variants_set)
            in_placeholders = ', '.join(['%s'] * len(loc_variants))
            in_clause = f"UPPER(TRIM(lokalizacja)) IN ({in_placeholders})"

            if sesja_id:
                cursor.execute(
                    f"SELECT id, paleta_id, nr_palety, typ_palety, nazwa, nr_partii, waga_systemowa, waga_faktyczna, data_produkcji, data_przydatnosci, typ_opakowania, linia, jednostka, lokalizacja FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND {in_clause}", 
                    (sesja_id, *loc_variants)
                )
                for row in cursor.fetchall():
                    all_counted_rows.append(row)
                    if row.get('nr_palety'):
                        clean_sscc = str(row['nr_palety']).replace('(00)', '').replace(']C1', '').strip().upper()
                        if clean_sscc:
                            counted_by_sscc[clean_sscc] = row
                    if row.get('paleta_id'):
                        t_norm = (row.get('typ_palety') or '').lower()
                        counted_by_id[f"{t_norm}_{row['paleta_id']}"] = row

            hall_contexts = ['PSD', 'AGRO']
            matched_counted_ids = set()

            # Helper to process pallets
            def process_pallet(p, source_table=None):
                if source_table:
                    p['source_table'] = source_table
                clean_sscc = str(p.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
                t_norm = (p.get('typ_palety') or '').lower()
                id_key = f"{t_norm}_{p['id']}"
                
                counted_row = None
                if clean_sscc and clean_sscc in counted_by_sscc:
                    counted_row = counted_by_sscc[clean_sscc]
                elif id_key in counted_by_id:
                    counted_row = counted_by_id[id_key]
                
                if counted_row:
                    p['counted'] = True
                    p['waga_faktyczna'] = counted_row['waga_faktyczna']
                    p['jednostka'] = counted_row['jednostka'] or p.get('jednostka') or 'kg'
                    p['lokalizacja'] = counted_row['lokalizacja']
                    matched_counted_ids.add(counted_row['id'])
                else:
                    p['counted'] = False
                    p['waga_faktyczna'] = None
                    p['jednostka'] = p.get('jednostka') or 'kg'
                    
                p['displayId'] = InwentaryzacjaService._build_display_id(
                    p.get('typ_palety'),
                    p.get('id'),
                    p.get('nr_palety')
                )
                return p

            unique_pallets = {}
            order_keys = []

            def add_pallet_dedup(p):
                if not p:
                    return
                clean_sscc = str(p.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
                t_norm = (p.get('typ_palety') or '').lower()
                
                if clean_sscc:
                    key = f"SSCC:{clean_sscc}"
                elif p.get('id'):
                    key = f"ID:{t_norm}_{p['id']}"
                else:
                    key = f"NAME:{t_norm}_{p.get('nazwa')}_{p.get('stan_magazynowy')}"

                if key not in unique_pallets:
                    unique_pallets[key] = p
                    order_keys.append(key)
                else:
                    existing = unique_pallets[key]
                    p_is_agro = str(p.get('linia') or '').upper() == 'AGRO' or clean_sscc.startswith('AGR')
                    p_from_agro_tbl = p.get('source_table') == 'magazyn_palety_agro'
                    
                    should_replace = False
                    if p_is_agro and p_from_agro_tbl:
                        should_replace = True
                    elif not existing.get('counted') and p.get('counted'):
                        should_replace = True
                    
                    if should_replace:
                        if existing.get('counted') and not p.get('counted'):
                            p['counted'] = True
                            p['waga_faktyczna'] = existing.get('waga_faktyczna')
                            p['jednostka'] = existing.get('jednostka') or p.get('jednostka')
                        unique_pallets[key] = p
                    else:
                        if p.get('counted') and not existing.get('counted'):
                            existing['counted'] = True
                            existing['waga_faktyczna'] = p.get('waga_faktyczna')
                            existing['jednostka'] = p.get('jednostka') or existing.get('jednostka')

            # 1. Surowce
            table_sur = 'magazyn_surowce'
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, 'surowiec' as typ_palety, linia, jednostka, typ_opakowania FROM {table_sur} WHERE {in_clause} AND stan_magazynowy > 0", 
                loc_variants
            )
            for p in cursor.fetchall():
                add_pallet_dedup(process_pallet(p, source_table=table_sur))
            
            # 2. Opakowania
            table_opk = 'magazyn_opakowania'
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, 'opakowanie' as typ_palety, linia, 'szt' as jednostka, typ_opakowania FROM {table_opk} WHERE {in_clause} AND stan_magazynowy > 0", 
                loc_variants
            )
            for p in cursor.fetchall():
                add_pallet_dedup(process_pallet(p, source_table=table_opk))

            # 2.5 Dodatki
            cursor.execute(
                f"SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, 'dodatek' as typ_palety, linia, 'kg' as jednostka, typ_opakowania FROM magazyn_dodatki WHERE {in_clause} AND stan_magazynowy > 0", 
                loc_variants
            )
            for p in cursor.fetchall():
                add_pallet_dedup(process_pallet(p, source_table='magazyn_dodatki'))

            # 3. Wyroby Gotowe
            for hall in hall_contexts:
                table = get_table_name('magazyn_palety', hall)
                cursor.execute(
                    f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as stan_magazynowy, data_produkcji, data_przydatnosci, 'wyrób gotowy' as typ_palety, linia, 'kg' as jednostka, typ_opakowania FROM {table} WHERE {in_clause} AND waga_netto > 0", 
                    loc_variants
                )
                for p in cursor.fetchall():
                    if not p.get('linia'): p['linia'] = hall
                    add_pallet_dedup(process_pallet(p, source_table=table))
            
            # 4. Append counted items that were added or moved here and didn't match any existing system pallet
            for row in all_counted_rows:
                if row['id'] not in matched_counted_ids:
                    if row['nazwa'] == 'PUSTE GNIAZDO':
                        continue
                    synthetic = {
                        "id": row['paleta_id'],
                        "nr_palety": row['nr_palety'],
                        "nazwa": row['nazwa'],
                        "nr_partii": row['nr_partii'],
                        "stan_magazynowy": row['waga_systemowa'] or 0,
                        "data_produkcji": row['data_produkcji'].strftime('%Y-%m-%d') if hasattr(row['data_produkcji'], 'strftime') else row['data_produkcji'],
                        "data_przydatnosci": row['data_przydatnosci'].strftime('%Y-%m-%d') if hasattr(row['data_przydatnosci'], 'strftime') else row['data_przydatnosci'],
                        "typ_palety": row['typ_palety'],
                        "typ_opakowania": row.get('typ_opakowania'),
                        "linia": row['linia'],
                        "displayId": row['nr_palety'] if row['nr_palety'] else f"NEW-{row['id']}",
                        "counted": True,
                        "waga_faktyczna": row['waga_faktyczna'],
                        "jednostka": row['jednostka'] or 'kg'
                    }
                    add_pallet_dedup(synthetic)
                    
            return [unique_pallets[k] for k in order_keys]
        except Exception as e:
            print(f"Error in get_pallets_at_location: {e}")
            return []
        finally:
            conn.close()

    @staticmethod
    def _clean_date(date_val):
        """Helper to clean various date formats (JS strings, etc) to YYYY-MM-DD."""
        if not date_val or str(date_val).strip() == '' or str(date_val).lower() in ['none', 'null', 'undefined']:
            return None
        s_val = str(date_val).strip()
        try:
            # Handle JS format like "Tue, 28 Apr 2026 00:00:00 GMT"
            if 'GMT' in s_val:
                # We need to remove the weekday and GMT to parse easily or use a more flexible parser
                # Simple approach: use parts
                parts = s_val.split(' ')
                # Tue, 28 Apr 2026 00:00:00 GMT -> ["Tue,", "28", "Apr", "2026", "00:00:00", "GMT"]
                if len(parts) >= 4:
                    day = parts[1]
                    month_name = parts[2]
                    year = parts[3]
                    # Map month names
                    months = {'Jan':'01','Feb':'02','Mar':'03','Apr':'04','May':'05','Jun':'06','Jul':'07','Aug':'08','Sep':'09','Oct':'10','Nov':'11','Dec':'12'}
                    month = months.get(month_name, '01')
                    return f"{year}-{month}-{day.zfill(2)}"
            
            # Handle ISO format "2026-04-28T00:00:00.000Z"
            if 'T' in s_val:
                return s_val.split('T')[0]
                
            # If it's already YYYY-MM-DD or similar
            if '-' in s_val:
                parts = s_val.split('-')
                if len(parts) == 3:
                    # ensure it's YYYY-MM-DD
                    if len(parts[0]) == 4: return s_val[:10]
                    if len(parts[2]) == 4: return f"{parts[2]}-{parts[1]}-{parts[0]}" # DD-MM-YYYY
            
            return s_val[:10]
        except Exception:
            return None

    @staticmethod
    def _ensure_system_location_column(cursor):
        """Idempotently ensure lokalizacja_systemowa column exists in magazyn_inwentaryzacja_wpisy."""
        try:
            cursor.execute(
                """
                SELECT 1
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'magazyn_inwentaryzacja_wpisy'
                  AND COLUMN_NAME = 'lokalizacja_systemowa'
                LIMIT 1
                """
            )
            if not cursor.fetchone():
                cursor.execute(
                    "ALTER TABLE magazyn_inwentaryzacja_wpisy "
                    "ADD COLUMN lokalizacja_systemowa VARCHAR(100) NULL AFTER lokalizacja"
                )
        except Exception:
            pass

    @staticmethod
    def resolve_current_system_location(paleta_id, typ_palety, linia='PSD', nr_palety=None):
        """Lookup a pallet's current system location before saving an inventory entry."""
        if not paleta_id and not (nr_palety and str(nr_palety).strip()):
            return None
        t_low = str(typ_palety or '').strip().lower()
        linia_up = str(linia or 'PSD').strip().upper()
        if 'opak' in t_low:
            table = get_table_name('magazyn_opakowania', linia_up)
        elif 'dodat' in t_low:
            table = 'magazyn_dodatki'
        elif 'got' in t_low or 'wyr' in t_low or 'pal' in t_low:
            table = get_table_name('magazyn_palety', linia_up)
        else:
            table = get_table_name('magazyn_surowce', linia_up)

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            if paleta_id:
                cur.execute(f"SELECT lokalizacja FROM {table} WHERE id = %s LIMIT 1", (int(paleta_id),))
                row = cur.fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
            if nr_palety and str(nr_palety).strip():
                clean_sscc = str(nr_palety).replace('(00)', '').replace(']C1', '').strip().upper()
                cur.execute(f"SELECT lokalizacja FROM {table} WHERE UPPER(nr_palety) = %s LIMIT 1", (clean_sscc,))
                row = cur.fetchone()
                if row and row[0]:
                    return str(row[0]).strip()
            return None
        except Exception:
            return None
        finally:
            conn.close()

    @staticmethod
    def add_entry(sesja_id, paleta_id, typ_palety, nazwa, lokalizacja, nr_partii, waga_systemowa, waga_faktyczna, user_login, linia='PSD', nr_palety=None, data_produkcji=None, data_przydatnosci=None, typ_opakowania='brak', jednostka='kg', lokalizacja_systemowa=None):

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            
            # Normalizuj typ_palety do dozwolonych wartości ENUM
            _ALLOWED_TYPES = {'surowiec', 'opakowanie', 'wyrób gotowy', 'dodatek'}
            _t = str(typ_palety or '').strip().lower()
            if 'got' in _t or 'wyr' in _t or 'pal' in _t:
                typ_palety = 'wyrób gotowy'
            elif 'opak' in _t:
                typ_palety = 'opakowanie'
            elif 'dodat' in _t:
                typ_palety = 'dodatek'
            elif _t not in _ALLOWED_TYPES:
                typ_palety = 'surowiec'
            
            if typ_palety == 'opakowanie':
                from app.services.film_quantity import decimal_quantity, pieces_from_kg, saved_bag_weight
                try:
                    if str(jednostka).strip().lower() == 'kg':
                        waga_faktyczna = pieces_from_kg(waga_faktyczna, saved_bag_weight(cursor, nazwa))
                    else:
                        amount = decimal_quantity(waga_faktyczna)
                        if amount != amount.to_integral_value():
                            raise ValueError('Ilość opakowań podaj w pełnych sztukach.')
                        waga_faktyczna = int(amount)
                    jednostka = 'szt'
                except ValueError as exc:
                    return False, str(exc)
            d_prod = InwentaryzacjaService._clean_date(data_produkcji)
            d_przyd = InwentaryzacjaService._clean_date(data_przydatnosci)

            # Preserve existing packaging from DB if not provided or set to 'brak'
            if (not typ_opakowania or typ_opakowania == 'brak') and paleta_id:
                try:
                    t_tbl = 'magazyn_surowce'
                    if typ_palety == 'opakowanie': t_tbl = 'magazyn_opakowania'
                    elif typ_palety == 'dodatek': t_tbl = 'magazyn_dodatki'
                    elif typ_palety == 'wyrób gotowy': t_tbl = 'magazyn_palety'
                    cursor.execute(f"SELECT typ_opakowania FROM {t_tbl} WHERE id = %s", (paleta_id,))
                    _tp_row = cursor.fetchone()
                    if _tp_row and _tp_row[0] and _tp_row[0] != 'brak':
                        typ_opakowania = _tp_row[0]
                except Exception:
                    pass

            # If nr_palety is missing or empty, but paleta_id is given, resolve nr_palety (SSCC) from DB
            if (not nr_palety or not str(nr_palety).strip()) and paleta_id:
                try:
                    t_tbl = 'magazyn_surowce'
                    if typ_palety == 'opakowanie': t_tbl = 'magazyn_opakowania'
                    elif typ_palety == 'dodatek': t_tbl = 'magazyn_dodatki'
                    elif typ_palety == 'wyrób gotowy': t_tbl = 'magazyn_palety'
                    cursor.execute(f"SELECT nr_palety FROM {t_tbl} WHERE id = %s", (paleta_id,))
                    _nr_row = cursor.fetchone()
                    if _nr_row and _nr_row[0]:
                        nr_palety = str(_nr_row[0]).strip()
                except Exception:
                    pass

            # Check if entry already exists for this item in this session
            existing = None
            if nr_palety and str(nr_palety).strip():
                # 1. Primary match by SSCC barcode in this session
                cursor.execute(
                    "SELECT id FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND UPPER(nr_palety) = %s",
                    (sesja_id, str(nr_palety).strip().upper())
                )
                existing = cursor.fetchone()

            if not existing and paleta_id is not None:
                # 2. Systemic pallet: match by paleta_id and typ_palety
                cursor.execute(
                    "SELECT id FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND paleta_id = %s AND typ_palety = %s",
                    (sesja_id, paleta_id, typ_palety)
                )
                existing = cursor.fetchone()

            if not existing:
                # 3. Manual entry by name and location
                cursor.execute(
                    "SELECT id FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND paleta_id IS NULL AND (nr_palety IS NULL OR nr_palety = '') AND nazwa = %s AND lokalizacja = %s",
                    (sesja_id, nazwa, lokalizacja)
                )
                existing = cursor.fetchone()

            if existing:
                if lokalizacja_systemowa is not None:
                    InwentaryzacjaService._ensure_system_location_column(cursor)
                    cursor.execute(
                        "UPDATE magazyn_inwentaryzacja_wpisy SET nr_palety = COALESCE(nr_palety, %s), waga_faktyczna = %s, lokalizacja = %s, lokalizacja_systemowa = COALESCE(NULLIF(lokalizacja_systemowa, ''), %s), data_produkcji = %s, data_przydatnosci = %s, typ_opakowania = %s, data_wpisu = NOW(), user_login = %s, jednostka = %s WHERE id = %s",
                        (nr_palety, waga_faktyczna, lokalizacja, lokalizacja_systemowa, d_prod, d_przyd, typ_opakowania, user_login, jednostka, existing[0])
                    )
                else:
                    cursor.execute(
                        "UPDATE magazyn_inwentaryzacja_wpisy SET nr_palety = COALESCE(nr_palety, %s), waga_faktyczna = %s, lokalizacja = %s, data_produkcji = %s, data_przydatnosci = %s, typ_opakowania = %s, data_wpisu = NOW(), user_login = %s, jednostka = %s WHERE id = %s",
                        (nr_palety, waga_faktyczna, lokalizacja, d_prod, d_przyd, typ_opakowania, user_login, jednostka, existing[0])
                    )

            else:
                if lokalizacja_systemowa is not None:
                    InwentaryzacjaService._ensure_system_location_column(cursor)
                    cursor.execute(
                        "INSERT INTO magazyn_inwentaryzacja_wpisy (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, lokalizacja_systemowa, nr_partii, data_produkcji, data_przydatnosci, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, lokalizacja_systemowa, nr_partii, d_prod, d_przyd, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka)
                    )
                else:
                    cursor.execute(
                        "INSERT INTO magazyn_inwentaryzacja_wpisy (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, nr_partii, d_prod, d_przyd, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka)
                    )

            conn.commit()
            return True, "Wpis zapisany"
        finally:
            conn.close()

    @staticmethod
    def sync_pallet_relocation(cursor, pallet_id, pallet_type, line, old_location,
                               new_location, old_sscc, new_sscc, *, split=False):
        """Keep unapproved counts in the same transaction as the warehouse move."""
        kind = pallet_type.strip().lower()
        old_key = InwentaryzacjaService.normalize_loc_key(old_location)
        new_key = InwentaryzacjaService.normalize_loc_key(new_location)
        if old_key == new_key:
            return
        where = """
            s.status IN ('OPEN', 'CLOSED') AND LOWER(w.typ_palety) = %s
            AND ((%s <> '' AND w.nr_palety = %s) OR
                 (w.paleta_id = %s AND (%s <> 'wyrób gotowy' OR UPPER(w.linia) = %s)))
        """
        old_code = old_sscc or ''
        params = (kind, old_code, old_code, pallet_id, kind, line.upper())
        if split:
            cursor.execute(
                "SELECT w.id FROM magazyn_inwentaryzacja_wpisy w "
                "JOIN magazyn_inwentaryzacja_sesje s ON s.id = w.sesja_id WHERE " + where + " LIMIT 1 FOR UPDATE",
                params,
            )
            if cursor.fetchone():
                raise ValueError('Paleta jest już policzona. Przenieś ją w całości albo najpierw zatwierdź inwentaryzację.')
        else:
            cursor.execute(
                "UPDATE magazyn_inwentaryzacja_wpisy w "
                "JOIN magazyn_inwentaryzacja_sesje s ON s.id = w.sesja_id "
                "SET w.lokalizacja = %s, w.nr_palety = COALESCE(NULLIF(%s, ''), w.nr_palety) WHERE " + where,
                (new_location, new_sscc or '', *params),
            )
        cursor.execute(
            "DELETE w FROM magazyn_inwentaryzacja_wpisy w "
            "JOIN magazyn_inwentaryzacja_sesje s ON s.id = w.sesja_id "
            "WHERE s.status = 'OPEN' AND w.nazwa = 'PUSTE GNIAZDO' "
            "AND REPLACE(REPLACE(UPPER(TRIM(w.lokalizacja)), '-', ''), ' ', '') = %s",
            (new_key,),
        )

    @staticmethod
    def inventory_location_order(location):
        normalized = InwentaryzacjaService.normalize_loc_key(location)
        slot = re.fullmatch(r'R([0-9]{2})([0-9]{2})([0-9]{2})', normalized)
        if slot:
            rack, position, row = map(int, slot.groups())
            return (0, rack, row, position)
        return (1, normalized)

    @staticmethod
    def get_report(sesja_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT * FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s", (sesja_id,))
            entries = cursor.fetchall()
            
            # Compare and calculate diff + detect location discrepancies (found from another location)
            for e in entries:
                e['roznica'] = e['waga_faktyczna'] - e['waga_systemowa']
                sys_loc = str(e.get('lokalizacja_systemowa') or '').strip()
                act_loc = str(e.get('lokalizacja') or '').strip()
                e['przeniesiona'] = bool(
                    sys_loc
                    and act_loc
                    and float(e.get('waga_faktyczna') or 0) > 0
                    and InwentaryzacjaService.normalize_loc_key(sys_loc) != InwentaryzacjaService.normalize_loc_key(act_loc)
                )
                e['alert'] = abs(e['roznica']) > 0.1 or e['przeniesiona']
            
            return sorted(entries, key=lambda entry: (
                InwentaryzacjaService.inventory_location_order(entry.get('lokalizacja')),
                entry['id'],
            ))
        finally:
            conn.close()

    @staticmethod
    def close_session(sesja_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Pobierz sesję
            cursor.execute("SELECT lokalizacja FROM magazyn_inwentaryzacja_sesje WHERE id = %s", (sesja_id,))
            sesja = cursor.fetchone()
            if not sesja:
                return False, "Nie znaleziono sesji"
                
            lokalizacja = sesja['lokalizacja']
            
            # 1. Pobierz wszystkie pozycje aktualnie zarejestrowane w magazynie dla tej lokalizacji
            pallets_at_loc = InwentaryzacjaService.get_pallets_at_location(lokalizacja, sesja_id)
            pallets_by_sscc = {}
            for p in pallets_at_loc:
                if p.get('nr_palety'):
                    clean_sscc = str(p['nr_palety']).replace('(00)', '').replace(']C1', '').strip().upper()
                    if clean_sscc:
                        pallets_by_sscc[clean_sscc] = p
            
            # 2. Pobierz aktualne wpisy z inwentaryzacji (co operator faktycznie zeskanował)
            cursor.execute("SELECT * FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s", (sesja_id,))
            current_entries = cursor.fetchall()
            
            # Zbuduj indeksy zeskanowanych palet (po SSCC oraz po ID) i zsynchronizuj z lokalnymi danymi magazynowymi
            scanned_ssccs = set()
            scanned_keys = set()
            for entry in current_entries:
                clean_sscc = str(entry.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
                if clean_sscc:
                    scanned_ssccs.add(clean_sscc)
                    if clean_sscc in pallets_by_sscc:
                        loc_p = pallets_by_sscc[clean_sscc]
                        # Zaktualizuj wpis o lokalne dane z magazynu (paleta_id i waga systemowa)
                        if entry['waga_faktyczna'] > 0 and (entry['waga_systemowa'] == 0 or entry['paleta_id'] != loc_p.get('id')):
                            cursor.execute(
                                "UPDATE magazyn_inwentaryzacja_wpisy SET paleta_id = %s, waga_systemowa = %s WHERE id = %s",
                                (loc_p.get('id'), loc_p.get('stan_magazynowy') or 0, entry['id'])
                            )
                if entry.get('paleta_id'):
                    t_norm = (entry.get('typ_palety') or '').lower()
                    scanned_keys.add(f"{t_norm}_{entry['paleta_id']}")

            # 3. Dodaj jako brakujące (waga_faktyczna = 0) TYLKO te palety z lokalizacji, których operator NIE zeskanował
            for p in pallets_at_loc:
                if p.get('counted'):
                    continue  # Już policzona i zarejestrowana
                    
                p_sscc = str(p.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
                t_norm = (p.get('typ_palety') or '').lower()
                p_key = f"{t_norm}_{p.get('id')}"
                
                # Jeśli paleta o tym SSCC lub ID została zeskanowana, nie dodajemy jej jako brakującej
                if (p_sscc and p_sscc in scanned_ssccs) or (p_key in scanned_keys):
                    continue
                    
                # Jeśli faktycznie nie ma jej w zeskanowanych i ma stan systemowy > 0
                if p.get('id') and (p.get('stan_magazynowy') or 0) > 0:
                    cursor.execute(
                        "INSERT INTO magazyn_inwentaryzacja_wpisy (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, 'system', %s, %s)",
                        (
                            sesja_id, 
                            p['id'], 
                            p.get('nr_palety'), 
                            p.get('typ_palety') or 'surowiec', 
                            p.get('nazwa'), 
                            p.get('lokalizacja') or lokalizacja, 
                            p.get('nr_partii') or 'BRAK', 
                            InwentaryzacjaService._clean_date(p.get('data_produkcji')), 
                            InwentaryzacjaService._clean_date(p.get('data_przydatnosci')), 
                            p.get('stan_magazynowy') or 0, 
                            p.get('typ_opakowania', 'brak'), 
                            p.get('linia', 'PSD'), 
                            p.get('jednostka', 'kg')
                        )
                    )

            # Usuń ewentualne wpisy zerowe dla SSCC, które zostały rzeczywiście zeskanowane
            cursor.execute("""
                DELETE w0 FROM magazyn_inwentaryzacja_wpisy w0
                JOIN magazyn_inwentaryzacja_wpisy w1 ON w0.sesja_id = w1.sesja_id 
                    AND UPPER(TRIM(w0.nr_palety)) = UPPER(TRIM(w1.nr_palety))
                    AND w0.waga_faktyczna = 0 AND w1.waga_faktyczna > 0
                WHERE w0.sesja_id = %s
            """, (sesja_id,))


            # Zamknij sesję
            cursor.execute(
                "UPDATE magazyn_inwentaryzacja_sesje SET status = 'CLOSED', closed_at = NOW() WHERE id = %s",
                (sesja_id,)
            )
            conn.commit()
            return True, "Sesja zamknięta"
        except Exception as e:
            if conn: conn.rollback()
            print("Error in close_session:", e)
            return False, f"Błąd: {e}"
        finally:
            if conn: conn.close()


    @staticmethod
    def resume_session(sesja_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE magazyn_inwentaryzacja_sesje SET status = 'OPEN', closed_at = NULL WHERE id = %s",
                (sesja_id,)
            )
            conn.commit()
            return True, "Sesja została wznowiona"
        finally:
            conn.close()

    @staticmethod
    def revert_session(sesja_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE magazyn_inwentaryzacja_sesje SET status = 'OPEN', closed_at = NULL WHERE id = %s",
                (sesja_id,)
            )
            conn.commit()
            return True, "Zatwierdzenie zostało wycofane. Sesja jest ponownie otwarta."
        finally:
            conn.close()

    @staticmethod
    def delete_session(sesja_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s", (sesja_id,))
            cursor.execute("DELETE FROM magazyn_inwentaryzacja_sesje WHERE id = %s", (sesja_id,))
            conn.commit()
            return True, "Sesja została usunięta"
        except Exception as e:
            if conn: conn.rollback()
            print(f"Error deleting session {sesja_id}: {e}")
            return False, f"Błąd bazy danych: {str(e)}"
        finally:
            conn.close()


    @staticmethod
    def update_session(sesja_id, lokalizacja, comment):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE magazyn_inwentaryzacja_sesje SET lokalizacja = %s, comment = %s WHERE id = %s",
                (lokalizacja, comment, sesja_id)
            )
            conn.commit()
            return True, "Dane sesji zostały zaktualizowane"
        finally:
            conn.close()

    @staticmethod
    def apply_inventory(sesja_id, user_login):


        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT status FROM magazyn_inwentaryzacja_sesje WHERE id = %s FOR UPDATE",
                (sesja_id,),
            )
            session_row = cursor.fetchone()
            if not session_row:
                return False, "Nie znaleziono sesji inwentaryzacyjnej"
            if str(session_row.get('status') or '').upper() == 'APPLIED':
                return False, "Ta sesja inwentaryzacyjna została już zastosowana"

            # 1. Get entries
            cursor.execute("SELECT * FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s", (sesja_id,))
            entries = cursor.fetchall()
            
            for e in entries:
                linia_e = e.get('linia', 'PSD')
                table_sur = get_table_name('magazyn_surowce', linia_e)
                table_opk = get_table_name('magazyn_opakowania', linia_e)
                table_pal = get_table_name('magazyn_palety', linia_e)
                
                if e['typ_palety'] == 'surowiec':
                    table = table_sur
                    col_amount = 'stan_magazynowy'
                    col_name = 'nazwa'
                elif e['typ_palety'] == 'opakowanie':
                    table = table_opk
                    col_amount = 'stan_magazynowy'
                    col_name = 'nazwa'
                else: # wyrób gotowy
                    table = table_pal
                    col_amount = 'waga_netto'
                    col_name = 'produkt'

                # If paleta_id is not set, try to find existing pallet by SSCC in the target table
                if not e['paleta_id'] and e.get('nr_palety'):
                    clean_sscc = str(e['nr_palety']).replace('(00)', '').replace(']C1', '').strip().upper()
                    cursor.execute(f"SELECT id FROM {table} WHERE UPPER(nr_palety) = %s LIMIT 1", (clean_sscc,))
                    existing_p = cursor.fetchone()
                    if existing_p:
                        e['paleta_id'] = existing_p['id']

                if e['paleta_id']:
                    # Verify whether pallet still exists and where it currently sits
                    cursor.execute(f"SELECT id, lokalizacja FROM {table} WHERE id = %s LIMIT 1", (e['paleta_id'],))
                    current_row = cursor.fetchone()

                    if e['waga_faktyczna'] <= 0:
                        # Guard A: Do NOT delete a pallet that was already relocated/confirmed in another location
                        entry_loc_norm = str(e.get('lokalizacja') or '').strip().upper()
                        current_loc_norm = str((current_row or {}).get('lokalizacja') or '').strip().upper()
                        found_elsewhere = False
                        if current_row and entry_loc_norm and current_loc_norm and current_loc_norm != entry_loc_norm:
                            found_elsewhere = True
                        if not found_elsewhere and e.get('nr_palety'):
                            clean_sscc_chk = str(e['nr_palety']).replace('(00)', '').replace(']C1', '').strip().upper()
                            cursor.execute(
                                """
                                SELECT w.lokalizacja
                                FROM magazyn_inwentaryzacja_wpisy w
                                JOIN magazyn_inwentaryzacja_sesje s ON s.id = w.sesja_id
                                WHERE w.sesja_id != %s
                                  AND UPPER(w.nr_palety) = %s
                                  AND w.waga_faktyczna > 0
                                  AND s.status IN ('OPEN', 'CLOSED', 'APPLIED')
                                  AND w.data_wpisu >= DATE_SUB(NOW(), INTERVAL 7 DAY)
                                LIMIT 1
                                """,
                                (sesja_id, clean_sscc_chk),
                            )
                            other_found = cursor.fetchone()
                            if other_found and str(other_found.get('lokalizacja') or '').strip().upper() != entry_loc_norm:
                                found_elsewhere = True

                        if current_row and not found_elsewhere:
                            # Move missing pallet to virtual quarantine buffer INW_BRAKI instead of hard-deleting,
                            # so parallel inventory sessions or late scans can recover it without data loss.
                            cursor.execute(
                                f"UPDATE {table} SET lokalizacja = 'INW_BRAKI' WHERE id = %s",
                                (e['paleta_id'],),
                            )
                            MovementRecorder.record_movement(
                                e['paleta_id'],
                                linia_e,
                                e['typ_palety'],
                                'INWENTARYZACJA_BRAK',
                                e['lokalizacja'],
                                'INW_BRAKI',
                                f"Sesja #{sesja_id}: nie zeskanowano na {e['lokalizacja']} — przeniesiono do bufora INW_BRAKI",
                                user_login,
                                e.get('nr_palety'),
                                cursor=cursor,
                                connection=conn,
                                operation_id=f"inventory:{sesja_id}:entry:{e['id']}:buffer",
                                quantity_before=e['waga_systemowa'],
                                quantity_after=e['waga_systemowa'],
                            )
                    elif current_row:
                        # Update existing pallet stock and metadata
                        cursor.execute(f"""
                            UPDATE {table} 
                            SET {col_amount} = %s, lokalizacja = %s, nr_partii = %s, 
                                typ_opakowania = COALESCE(NULLIF(NULLIF(%s, 'brak'), ''), typ_opakowania), 
                                data_produkcji = %s, data_przydatnosci = %s 
                            WHERE id = %s
                        """, (e['waga_faktyczna'], e['lokalizacja'], e['nr_partii'], e['typ_opakowania'], 
                              InwentaryzacjaService._clean_date(e['data_produkcji']), 
                              InwentaryzacjaService._clean_date(e['data_przydatnosci']), 
                              e['paleta_id']))
                    else:
                        # Guard B: Pallet was deleted earlier (e.g. by another session like MP01),
                        # so re-insert it at this confirmed location instead of silently updating 0 rows.
                        e['paleta_id'] = None

                if not e['paleta_id']:
                    # INSERT NEW (OR RESTORED) PALLET
                    if e['waga_faktyczna'] > 0:
                        d_prod = InwentaryzacjaService._clean_date(e['data_produkcji'])
                        d_przyd = InwentaryzacjaService._clean_date(e['data_przydatnosci'])
                        
                        if e['typ_palety'] in ['surowiec', 'opakowanie']:
                            cursor.execute(f"""
                                INSERT INTO {table} (nr_palety, nazwa, stan_magazynowy, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, typ_opakowania, linia) 
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """, (e['nr_palety'], e['nazwa'], e['waga_faktyczna'], e['lokalizacja'], e['nr_partii'], d_prod, d_przyd, e['typ_opakowania'], linia_e))
                        else: # Wyrób gotowy
                            cursor.execute(f"""
                                INSERT INTO {table} (nr_palety, produkt, waga_netto, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, typ_opakowania, user_login, linia)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            """, (e['nr_palety'], e['nazwa'], e['waga_faktyczna'], e['lokalizacja'], e['nr_partii'], d_prod, d_przyd, e['typ_opakowania'], user_login, linia_e))
                            
                        # Update the inventory entry with the newly created pallet ID
                        new_pallet_id = cursor.lastrowid
                        cursor.execute("UPDATE magazyn_inwentaryzacja_wpisy SET paleta_id = %s WHERE id = %s", (new_pallet_id, e['id']))
                        e['paleta_id'] = new_pallet_id

                
                # Log in history for both new and updated
                p_id = e['paleta_id'] or cursor.lastrowid
                operation_id = f"inventory:{sesja_id}:entry:{e['id']}"
                history_saved = MovementRecorder.record_movement(
                    p_id, linia_e, e['typ_palety'], 'INWENTARYZACJA_KOREKTA',
                    e['lokalizacja'], e['lokalizacja'],
                    f"Korekta inwentaryzacyjna: {e['waga_systemowa']} -> {e['waga_faktyczna']}",
                    user_login, e.get('nr_palety'),
                    cursor=cursor,
                    connection=conn,
                    operation_id=operation_id,
                    quantity_before=e['waga_systemowa'],
                    quantity_after=e['waga_faktyczna'],
                )
                if not history_saved:
                    raise RuntimeError("Nie udało się zapisać historii korekty inwentaryzacyjnej")

            
            # 2. Mark session as APPLIED
            cursor.execute("UPDATE magazyn_inwentaryzacja_sesje SET status = 'APPLIED', closed_at = NOW() WHERE id = %s", (sesja_id,))
            conn.commit()
            return True, "Zmiany zostały wprowadzone do magazynu"
        except Exception as e:
            print(f"Error applying inventory: {e}")
            if conn: conn.rollback()
            return False, str(e)
        finally:
            conn.close()

    @staticmethod
    def get_all_product_names(typ=None):
        """Get unique product names from relevant tables for autocomplete."""
        conn = get_db_connection()
        names = set()
        typ_lower = (typ or '').lower().strip()
        try:
            cursor = conn.cursor()
            if typ_lower in ('surowiec', '') or not typ_lower:
                try:
                    cursor.execute("SELECT DISTINCT nazwa FROM slownik_surowcow WHERE (typ = 'surowiec' OR typ IS NULL OR typ = '') AND nazwa IS NOT NULL AND nazwa != ''")
                    for r in cursor.fetchall(): names.add(r[0].strip())
                except Exception:
                    pass

            if typ_lower in ('opakowanie', '') or not typ_lower:
                try:
                    cursor.execute("SELECT DISTINCT nazwa FROM slownik_surowcow WHERE typ = 'opakowanie' AND nazwa IS NOT NULL AND nazwa != ''")
                    for r in cursor.fetchall(): names.add(r[0].strip())
                except Exception:
                    pass

            if typ_lower in ('wyrób gotowy', 'wyrob gotowy', 'pal', '') or not typ_lower:
                for hall in ['PSD', 'AGRO']:
                    try:
                        table = get_table_name('magazyn_palety', hall)
                        cursor.execute(f"SELECT DISTINCT produkt FROM {table} WHERE produkt IS NOT NULL AND produkt != ''")
                        for r in cursor.fetchall(): names.add(r[0].strip())
                    except Exception:
                        pass
                try:
                    cursor.execute("SELECT DISTINCT produkt FROM receptury WHERE produkt IS NOT NULL AND produkt != ''")
                    for r in cursor.fetchall(): names.add(r[0].strip())
                except Exception:
                    pass

            if typ_lower in ('dodatek', '') or not typ_lower:
                try:
                    cursor.execute("SELECT DISTINCT nazwa FROM magazyn_dodatki WHERE nazwa IS NOT NULL AND nazwa != ''")
                    for r in cursor.fetchall(): names.add(r[0].strip())
                except Exception:
                    pass
                
            return sorted(list(names))
        except Exception as e:
            print(f"Error fetching product names: {e}")
            return []
        finally:
            if 'conn' in locals() and conn:
                conn.close()


    @staticmethod
    def get_daily_summary(date_str=None):
        """Generuje podsumowanie dzienne dla zamkniętych i zatwierdzonych sesji."""
        if not date_str:
            date_str = datetime.now().strftime('%Y-%m-%d')
            
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            # Pobieramy wpisy powiązane z sesjami zamkniętymi danego dnia
            query = """
                SELECT 
                    w.id, w.paleta_id, w.nr_palety, w.typ_palety, w.nazwa, w.lokalizacja, 
                    w.waga_systemowa, w.waga_faktyczna, w.jednostka, s.status, s.closed_at
                FROM magazyn_inwentaryzacja_wpisy w
                JOIN magazyn_inwentaryzacja_sesje s ON w.sesja_id = s.id
                WHERE DATE(s.closed_at) = %s AND s.status IN ('CLOSED', 'APPLIED')
            """
            cursor.execute(query, (date_str,))
            entries = cursor.fetchall()
            
            summary = {
                'surowiec': {},
                'opakowanie': {},
                'dodatek': {},
                'wyrób gotowy': {}
            }
            
            for e in entries:
                typ = (e.get('typ_palety') or '').lower()
                # Jeśli występuje inny typ, domyślnie mapujemy
                if typ not in summary:
                    summary[typ] = {}
                    
                nazwa_raw = str(e.get('nazwa') or 'Nieznany produkt')
                # Normalizacja nazwy - usunięcie białych znaków na końcach i podwójnych spacji
                import re
                nazwa = re.sub(r'\s+', ' ', nazwa_raw.strip())
                
                if nazwa not in summary[typ]:
                    summary[typ][nazwa] = {
                        'nazwa': nazwa,
                        'ilosc_palet': 0,
                        'suma_systemowa': 0.0,
                        'suma_faktyczna': 0.0,
                        'jednostka': e.get('jednostka') or 'kg',
                        'palety': []
                    }
                
                group = summary[typ][nazwa]
                
                # Faktyczna ilość palet na regale (te z zerową wagą traktujemy jako braki, chyba że "brak" to paleta usunięta fizycznie? 
                # Jeśli waga_faktyczna > 0 to była fizycznie. Jeśli == 0, to brak.
                if e.get('waga_faktyczna', 0) > 0:
                    group['ilosc_palet'] += 1
                    
                group['suma_systemowa'] += float(e.get('waga_systemowa') or 0)
                group['suma_faktyczna'] += float(e.get('waga_faktyczna') or 0)
                
                group['palety'].append({
                    'nr_palety': e.get('nr_palety'),
                    'lokalizacja': e.get('lokalizacja'),
                    'waga_systemowa': float(e.get('waga_systemowa') or 0),
                    'waga_faktyczna': float(e.get('waga_faktyczna') or 0),
                    'roznica': float(e.get('waga_faktyczna') or 0) - float(e.get('waga_systemowa') or 0)
                })
            
            # Formattowanie wyniku jako lista (żeby łatwo było w Jinja używać)
            result = {}
            for typ, produkty in summary.items():
                lista_produktow = list(produkty.values())
                # Sortowanie po nazwie
                lista_produktow.sort(key=lambda x: x['nazwa'])
                for prod in lista_produktow:
                    prod['roznica'] = prod['suma_faktyczna'] - prod['suma_systemowa']
                result[typ] = lista_produktow
                
            return result
        except Exception as e:
            print(f"Error fetching daily summary: {e}")
            return {}
        finally:
            if 'conn' in locals() and conn:
                conn.close()

    @staticmethod
    def _ensure_tape_conversion_table(cursor):
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS magazyn_tasmy_przeliczniki (
                id INT AUTO_INCREMENT PRIMARY KEY,
                nazwa VARCHAR(255) NOT NULL,
                waga_worka_kg DECIMAL(10, 4) NOT NULL,
                updated_by VARCHAR(100) NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uq_mag_tasmy_przeliczniki_nazwa (nazwa)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

    @staticmethod
    def calculate_tape_pieces(roll_weight_kg, bag_weight_kg):
        """Calculate number of bags/pieces on a roll/pallet: round(roll_weight_kg / bag_weight_kg)."""
        from app.services.film_quantity import pieces_from_kg
        return pieces_from_kg(roll_weight_kg, bag_weight_kg)

    @staticmethod
    def get_tape_conversions():
        """Return list of all tapes with their configured single-bag weight (kg)."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            InwentaryzacjaService._ensure_tape_conversion_table(cursor)

            cursor.execute(
                """
                SELECT nazwa, waga_worka_kg, updated_by, updated_at
                FROM magazyn_tasmy_przeliczniki
                ORDER BY nazwa ASC
                """
            )
            saved_rows = cursor.fetchall()
            by_key = {}
            for row in saved_rows:
                name = str(row.get('nazwa') or '').strip()
                if not name:
                    continue
                by_key[name.lower()] = {
                    'nazwa': name,
                    'waga_worka_kg': float(row['waga_worka_kg']) if row.get('waga_worka_kg') is not None else None,
                    'updated_by': row.get('updated_by') or '',
                    'updated_at': row['updated_at'].strftime('%Y-%m-%d %H:%M') if hasattr(row.get('updated_at'), 'strftime') else (str(row.get('updated_at')) if row.get('updated_at') else ''),
                }

            cursor.execute(
                """
                SELECT DISTINCT TRIM(nazwa) AS nazwa
                FROM magazyn_opakowania
                WHERE TRIM(COALESCE(nazwa, '')) <> ''
                  AND (
                      LOWER(COALESCE(typ_opakowania, '')) LIKE '%tasm%'
                      OR LOWER(COALESCE(typ_opakowania, '')) LIKE '%taśm%'
                  )
                ORDER BY TRIM(nazwa) ASC
                """
            )
            for row in cursor.fetchall():
                name = str(row.get('nazwa') or '').strip()
                if not name:
                    continue
                key = name.lower()
                if key not in by_key:
                    by_key[key] = {
                        'nazwa': name,
                        'waga_worka_kg': None,
                        'updated_by': '',
                        'updated_at': '',
                    }

            items = sorted(by_key.values(), key=lambda x: x['nazwa'].lower())
            return items
        finally:
            conn.close()

    @staticmethod
    def get_tape_conversions_map():
        """Return dict mapping lower-cased tape name -> single-bag weight in kg."""
        items = InwentaryzacjaService.get_tape_conversions()
        return {
            it['nazwa'].strip().lower(): float(it['waga_worka_kg'])
            for it in items
            if it.get('waga_worka_kg') is not None and float(it['waga_worka_kg']) > 0
        }

    @staticmethod
    def save_tape_conversions_bulk(items, user_login='system'):
        """Upsert or delete single-bag weights (kg) for one or more tapes."""
        if not isinstance(items, list) or not items:
            return False, 'Brak danych do zapisania.'

        normalized = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            nazwa = str(entry.get('nazwa') or '').strip()
            if not nazwa:
                continue
            raw_val = entry.get('waga_worka_kg')
            if raw_val is None or str(raw_val).strip() == '':
                normalized.append((nazwa, None))
                continue
            try:
                val = float(str(raw_val).strip().replace(',', '.'))
            except (TypeError, ValueError):
                return False, f'Nieprawidłowa waga worka dla taśmy "{nazwa}".'
            if not __import__('math').isfinite(val) or val <= 0:
                return False, f'Waga pojedynczego worka dla taśmy "{nazwa}" musi być większa od 0.'
            normalized.append((nazwa, round(val, 4)))

        if not normalized:
            return False, 'Brak poprawnych pozycji do zapisania.'

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            InwentaryzacjaService._ensure_tape_conversion_table(cursor)
            for nazwa, val in normalized:
                if val is None:
                    cursor.execute(
                        "DELETE FROM magazyn_tasmy_przeliczniki WHERE LOWER(TRIM(nazwa)) = LOWER(%s)",
                        (nazwa,)
                    )
                else:
                    cursor.execute(
                        """
                        INSERT INTO magazyn_tasmy_przeliczniki (nazwa, waga_worka_kg, updated_by)
                        VALUES (%s, %s, %s)
                        ON DUPLICATE KEY UPDATE
                            waga_worka_kg = VALUES(waga_worka_kg),
                            updated_by = VALUES(updated_by),
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (nazwa, val, user_login)
                    )
            conn.commit()
            return True, f'Zapisano przeliczniki dla {len(normalized)} taśm.'
        except Exception as e:
            conn.rollback()
            return False, f'Błąd zapisu przeliczników: {e}'
        finally:
            conn.close()

    @staticmethod
    def save_split_tape_rolls(
        sesja_id,
        paleta_id,
        typ_palety,
        nazwa,
        lokalizacja,
        nr_partii,
        waga_systemowa,
        rolls_szt,
        user_login,
        linia='PSD',
        nr_palety=None,
        data_produkcji=None,
        data_przydatnosci=None,
        typ_opakowania='Taśma',
        jednostka='szt',
    ):
        """Split a tape pallet into multiple individual rolls in inventory (and warehouse upon apply)."""
        import time
        import random

        if not isinstance(rolls_szt, list) or len(rolls_szt) < 2:
            return False, 'Podaj co najmniej 2 rolki do rozbicia.', []

        cleaned_rolls = []
        for idx, raw_qty in enumerate(rolls_szt, start=1):
            try:
                qty = int(round(float(str(raw_qty).replace(',', '.'))))
            except (TypeError, ValueError):
                return False, f'Nieprawidłowa ilość dla rolki #{idx}.', []
            if qty <= 0:
                return False, f'Ilość dla rolki #{idx} musi być większa od 0.', []
            cleaned_rolls.append(qty)

        d_prod = InwentaryzacjaService._clean_date(data_produkcji)
        d_przyd = InwentaryzacjaService._clean_date(data_przydatnosci)
        pkg_type = typ_opakowania if (typ_opakowania and typ_opakowania != 'brak') else 'Taśma'
        unit = jednostka or 'szt'

        conn = get_db_connection()
        try:
            cursor = conn.cursor()

            if (not nr_palety or not str(nr_palety).strip()) and paleta_id:
                try:
                    cursor.execute("SELECT nr_palety FROM magazyn_opakowania WHERE id = %s", (paleta_id,))
                    _nr_row = cursor.fetchone()
                    if _nr_row and _nr_row[0]:
                        nr_palety = str(_nr_row[0]).strip()
                except Exception:
                    pass

            # 1. Save / update Roll #1 under the original pallet entry
            existing = None
            if nr_palety and str(nr_palety).strip():
                cursor.execute(
                    "SELECT id FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND UPPER(nr_palety) = %s",
                    (sesja_id, str(nr_palety).strip().upper()),
                )
                existing = cursor.fetchone()
            if not existing and paleta_id is not None:
                cursor.execute(
                    "SELECT id FROM magazyn_inwentaryzacja_wpisy WHERE sesja_id = %s AND paleta_id = %s AND typ_palety = 'opakowanie'",
                    (sesja_id, paleta_id),
                )
                existing = cursor.fetchone()

            first_qty = cleaned_rolls[0]
            if existing:
                cursor.execute(
                    "UPDATE magazyn_inwentaryzacja_wpisy SET nr_palety = COALESCE(nr_palety, %s), waga_faktyczna = %s, lokalizacja = %s, data_produkcji = %s, data_przydatnosci = %s, typ_opakowania = %s, data_wpisu = NOW(), user_login = %s, jednostka = %s WHERE id = %s",
                    (nr_palety, first_qty, lokalizacja, d_prod, d_przyd, pkg_type, user_login, unit, existing[0]),
                )
            else:
                cursor.execute(
                    "INSERT INTO magazyn_inwentaryzacja_wpisy (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka) VALUES (%s, %s, %s, 'opakowanie', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (sesja_id, paleta_id, nr_palety, nazwa, lokalizacja, nr_partii, d_prod, d_przyd, waga_systemowa, first_qty, pkg_type, user_login, linia, unit),
                )

            # 2. Insert Roll #2..#N as new separate pallets (paleta_id=None -> inserted into magazyn_opakowania on apply)
            created_ssccs = []
            base_ts = int(time.time() * 1000)
            for idx, roll_qty in enumerate(cleaned_rolls[1:], start=2):
                suffix = f"{(base_ts + idx) % 10000000000000:013d}{random.randint(10, 99)}"
                new_sscc = f"OPK000{suffix}"
                cursor.execute(
                    "INSERT INTO magazyn_inwentaryzacja_wpisy (sesja_id, paleta_id, nr_palety, typ_palety, nazwa, lokalizacja, nr_partii, data_produkcji, data_przydatnosci, waga_systemowa, waga_faktyczna, typ_opakowania, user_login, linia, jednostka) VALUES (%s, NULL, %s, 'opakowanie', %s, %s, %s, %s, %s, 0, %s, %s, %s, %s, %s)",
                    (sesja_id, new_sscc, nazwa, lokalizacja, nr_partii, d_prod, d_przyd, roll_qty, pkg_type, user_login, linia, unit),
                )
                created_ssccs.append(new_sscc)

            conn.commit()
            total_szt = sum(cleaned_rolls)
            return True, f"Zapisano {len(cleaned_rolls)} rolek (razem {total_szt} szt)", created_ssccs
        except Exception as e:
            conn.rollback()
            return False, f"Błąd rozbijania na rolki: {e}", []
        finally:
            conn.close()
