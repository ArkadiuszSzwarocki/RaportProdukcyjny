
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for
from app.services.inwentaryzacja_service import InwentaryzacjaService
from app.db import get_db_connection, get_table_name
from app.decorators import roles_required, login_required_response

inwentaryzacja_bp = Blueprint('inwentaryzacja', __name__, url_prefix='/magazyn/inwentaryzacja')


@inwentaryzacja_bp.before_request
def require_inventory_login():
    return login_required_response()

def _warehouse_inventory_locations(cursor):
    cursor.execute(
        """
        SELECT DISTINCT UPPER(TRIM(l.nazwa)) AS lokalizacja
        FROM magazyn_dozwolone_lokalizacje l
        WHERE TRIM(l.nazwa) <> ''
          AND NOT EXISTS (
              SELECT 1 FROM magazyn_inwentaryzacja_sesje s
              WHERE s.status IN ('OPEN', 'CLOSED')
                AND UPPER(TRIM(s.lokalizacja)) = UPPER(TRIM(l.nazwa))
          )
        ORDER BY lokalizacja
        """
    )
    return [row['lokalizacja'] for row in cursor.fetchall()]


@inwentaryzacja_bp.route('/')
def index():
    active_sessions = InwentaryzacjaService.get_active_sessions()
    
    # Get recent sessions ordered strictly by newest first (id DESC)
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM magazyn_inwentaryzacja_sesje ORDER BY id DESC LIMIT 500")
    sessions = cursor.fetchall()
    available_locations = _warehouse_inventory_locations(cursor)
    conn.close()

    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
    try:
        missing_buffer_count = InventoryMissingBufferService.count_missing_pallets()
    except Exception:
        missing_buffer_count = 0

    return render_template(
        'inwentaryzacja/index.html',
        active_sessions=active_sessions,
        sessions=sessions,
        available_locations=available_locations,
        missing_buffer_count=missing_buffer_count,
    )


@inwentaryzacja_bp.route('/braki')
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def braki_inwentaryzacyjne():
    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
    items = InventoryMissingBufferService.list_missing_pallets()
    return render_template('inwentaryzacja/braki.html', items=items)


@inwentaryzacja_bp.route('/api/braki/archiwizuj', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def api_braki_archiwizuj():
    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
    data = request.get_json(silent=True) or {}
    items = data.get('items') if isinstance(data.get('items'), list) else []
    ok, msg, count = InventoryMissingBufferService.archive_pallets(
        items, session.get('login', 'system')
    )
    return jsonify({'success': ok, 'message': msg, 'archived_count': count}), (200 if ok else 400)


@inwentaryzacja_bp.route('/api/braki/przywroc', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def api_braki_przywroc():
    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
    data = request.get_json(silent=True) or {}
    ok, msg = InventoryMissingBufferService.restore_pallet(
        paleta_id=int(data.get('id') or 0),
        typ_palety=str(data.get('typ_palety') or 'surowiec'),
        linia=str(data.get('linia') or 'PSD'),
        target_lokalizacja=str(data.get('lokalizacja') or ''),
        user_login=session.get('login', 'system'),
    )
    return jsonify({'success': ok, 'message': msg}), (200 if ok else 400)


@inwentaryzacja_bp.route('/api/braki/zuzyte-wstecznie', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def api_braki_zuzyte_wstecznie():
    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
    data = request.get_json(silent=True) or {}
    ok, msg = InventoryMissingBufferService.consume_retroactively(
        paleta_id=int(data.get('id') or 0),
        typ_palety=str(data.get('typ_palety') or 'surowiec'),
        linia=str(data.get('linia') or 'PSD'),
        zbiornik=str(data.get('zbiornik') or ''),
        data_zasypu=str(data.get('data_zasypu') or ''),
        plan_id=data.get('plan_id'),
        user_login=session.get('login', 'system'),
    )
    return jsonify({'success': ok, 'message': msg}), (200 if ok else 400)

@inwentaryzacja_bp.route('/start', methods=['POST'])
def start():
    comment = request.form.get('comment', '')
    lokalizacja = request.form.get('lokalizacja', '').strip().upper()

    success, result = InwentaryzacjaService.start_session(None, session.get('login', 'system'), comment, lokalizacja)
    if success:

        return redirect(url_for('inwentaryzacja.skaner', sesja_id=result))
    return f"Błąd: {result}", 400

@inwentaryzacja_bp.route('/skaner/<int:sesja_id>')
def skaner(sesja_id):
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM magazyn_inwentaryzacja_sesje WHERE id = %s", (sesja_id,))
    sesja = cursor.fetchone()
    
    cursor.execute("SELECT id, nazwa, ip, lokalizacja FROM drukarki WHERE aktywna = 1")
    printers = cursor.fetchall()
    
    conn.close()
    
    target_lokalizacja = sesja.get('lokalizacja') if sesja else 'WSZYSTKO'
    tape_weights = InwentaryzacjaService.get_tape_conversions_map()
    from app.repositories.settings_repository import SettingsRepository
    rack_dimensions = SettingsRepository.get_rack_dimensions_map()
    return render_template(
        'inwentaryzacja/skaner.html',
        sesja_id=sesja_id,
        target_lokalizacja=target_lokalizacja,
        printers=printers,
        tape_weights=tape_weights,
        rack_dimensions=rack_dimensions,
    )


@inwentaryzacja_bp.route('/api/tasmy-przelicz', methods=['POST'])
def api_tasmy_przelicz():
    from app.services.film_quantity import pieces_from_kg, saved_bag_weight
    data = request.get_json(silent=True) or {}
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        factor = saved_bag_weight(cursor, data.get('nazwa'))
        pieces = pieces_from_kg(data.get('weight_kg'), factor)
        return jsonify(success=True, pieces=pieces, bag_weight_kg=float(factor))
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    finally:
        conn.close()

@inwentaryzacja_bp.route('/api/tasmy-przeliczniki', methods=['GET', 'POST'])
def api_tasmy_przeliczniki():
    if request.method == 'GET':
        items = InwentaryzacjaService.get_tape_conversions()
        weights_map = {
            it['nazwa'].strip().lower(): float(it['waga_worka_kg'])
            for it in items
            if it.get('waga_worka_kg') is not None and float(it['waga_worka_kg']) > 0
        }
        return jsonify({"success": True, "items": items, "map": weights_map})

    data = request.get_json(silent=True) or {}
    user_login = session.get('login', 'system')
    if 'items' in data and isinstance(data['items'], list):
        items_to_save = data['items']
    elif data.get('nazwa'):
        items_to_save = [{'nazwa': data.get('nazwa'), 'waga_worka_kg': data.get('waga_worka_kg')}]
    else:
        return jsonify({"success": False, "message": "Brak danych taśmy."}), 400

    success, msg = InwentaryzacjaService.save_tape_conversions_bulk(items_to_save, user_login=user_login)
    if not success:
        return jsonify({"success": False, "message": msg}), 400

    items = InwentaryzacjaService.get_tape_conversions()
    weights_map = {
        it['nazwa'].strip().lower(): float(it['waga_worka_kg'])
        for it in items
        if it.get('waga_worka_kg') is not None and float(it['waga_worka_kg']) > 0
    }
    return jsonify({"success": True, "message": msg, "items": items, "map": weights_map})

@inwentaryzacja_bp.route('/api/verify-location', methods=['POST'])
def verify_location():
    data = request.json
    lokalizacja = data.get('lokalizacja', '').strip().upper()
    sesja_id = data.get('sesja_id')
    return _verify_inventory_location(lokalizacja, sesja_id)


def _verify_inventory_location(lokalizacja, sesja_id):
    if not lokalizacja:
        return jsonify({"success": False, "message": "Brak lokalizacji"})
        
    conn = get_db_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        # Sprawdzenie słownika z uwzględnieniem logiki regałów (z warehouse_v2)
        cursor.execute("SELECT nazwa FROM magazyn_dozwolone_lokalizacje")
        dozwolone = [row['nazwa'].upper() for row in cursor.fetchall()]
        
        is_dict_valid = False
        for dozw_lok in dozwolone:
            if lokalizacja == dozw_lok:
                is_dict_valid = True
                break
            elif dozw_lok.startswith('R') and len(dozw_lok) == 3 and lokalizacja.startswith(dozw_lok):
                is_dict_valid = True
                break
            elif dozw_lok == 'OS' and (lokalizacja.startswith('OS') or lokalizacja.startswith('OSIP')):
                is_dict_valid = True
                break
            elif dozw_lok == 'LP01' and lokalizacja in ('LP01', 'MASZYNA'):
                is_dict_valid = True
                break
                
        if not is_dict_valid:
            return jsonify({"success": False, "message": f"Nieznana lokalizacja: {lokalizacja} (brak w słowniku)."})
            
        # Sprawdzenie przynależności do sesji inwentaryzacyjnej
        if sesja_id:
            cursor.execute("SELECT lokalizacja FROM magazyn_inwentaryzacja_sesje WHERE id = %s", (sesja_id,))
            sesja = cursor.fetchone()
            if not sesja:
                return jsonify({"success": False, "message": "Nie znaleziono sesji inwentaryzacji."})
            target = (sesja.get('lokalizacja') or '').strip().upper()
            if target and target not in ('WSZYSTKO', 'WSZYSTKIE'):
                is_session_valid = False
                if lokalizacja == target:
                    is_session_valid = True
                elif target.startswith('R') and len(target) == 3 and lokalizacja.startswith(target):
                    is_session_valid = True
                elif target in ('OS', 'OSIP') and (lokalizacja.startswith('OS') or lokalizacja.startswith('OSIP')):
                    is_session_valid = True
                elif target in ('LP01', 'MASZYNA') and lokalizacja in ('LP01', 'MASZYNA'):
                    is_session_valid = True
                elif target == 'MP01' and lokalizacja in ('MP01', 'MPO1'):
                    is_session_valid = True
                    
                if not is_session_valid:
                    return jsonify({"success": False, "message": f"BŁĄD: Lokalizacja {lokalizacja} nie należy do tej inwentaryzacji! (Oczekiwano: {target})"})
                    
        return jsonify({"success": True})
    finally:
        conn.close()

@inwentaryzacja_bp.route('/api/szukaj-lokalizacji', methods=['POST'])
def szukaj_lokalizacji():
    data = request.json
    lokalizacja = data.get('lokalizacja', '').strip().upper()
    sesja_id = data.get('sesja_id')
    
    pallets = InwentaryzacjaService.get_pallets_at_location(lokalizacja, sesja_id)
    return jsonify({"success": True, "pallets": pallets})


@inwentaryzacja_bp.route('/api/szukaj-regalu', methods=['POST'])
def szukaj_regalu():
    data = request.json
    prefix = data.get('prefix', '').strip().upper()
    sesja_id = data.get('sesja_id')
    
    validation = _verify_inventory_location(prefix, sesja_id)
    if not validation.get_json()['success']:
        return validation

    rack_data = InwentaryzacjaService.get_rack_data(prefix, sesja_id)
    return jsonify({"success": True, "rack_data": rack_data})


@inwentaryzacja_bp.route('/api/przenies-palete', methods=['POST'])
def move_inventory_pallet():
    if str(session.get('rola') or '').strip().lower() != 'masteradmin':
        return jsonify(success=False, message='Przenoszenie palet w inwentaryzacji jest dostępne tylko dla MasterAdmina.'), 403
    from app.blueprints.warehouse_v2.controllers.pallet_relocation_controller import PalletRelocationController
    return PalletRelocationController.move_pallet()


@inwentaryzacja_bp.route('/api/szukaj-globalnie', methods=['POST'])
def szukaj_globalnie():
    data = request.json
    sscc = data.get('sscc', '').strip().upper()
    sesja_id = data.get('sesja_id')
    
    paleta = InwentaryzacjaService.szukaj_globalnie_palety(sscc, sesja_id)
    if paleta:
        return jsonify({"success": True, "paleta": paleta})
    else:
        return jsonify({"success": False, "message": "Nie znaleziono palety w systemie."})




@inwentaryzacja_bp.route('/api/podpowiedzi-nazw', methods=['GET'])
def podpowiedzi_nazw():
    typ = request.args.get('typ')
    names = InwentaryzacjaService.get_all_product_names(typ)
    return jsonify({"success": True, "names": names})

def _production_inventory_entries(cursor, date_from, date_to, locations=()):
    area = 'UPPER(TRIM(s.lokalizacja))'
    params = [date_from, date_to]
    area_filter = ''
    if locations:
        placeholders = ','.join(['%s'] * len(locations))
        area_filter = f' AND {area} IN ({placeholders})'
        params.extend(locations)
    cursor.execute(
        f"""
        SELECT s.id AS sesja_id, {area} AS obszar, s.linia, s.status,
               w.zbiornik AS lokalizacja, w.surowiec_nazwa AS nazwa,
               w.nr_palety, w.nr_partii, w.paleta_id,
               w.waga_faktyczna, w.user_login, w.data_wpisu,
               (s.status IN ('CLOSED', 'APPLIED') OR w.data_wpisu > w.created_at) AS policzona
        FROM magazyn_inwentaryzacja_produkcji_sesje s
        JOIN magazyn_inwentaryzacja_produkcji_wpisy w ON w.sesja_id = s.id
        WHERE s.created_at >= %s AND s.created_at < %s
          {area_filter}
        ORDER BY s.created_at, s.id, w.zbiornik, w.id
        """,
        tuple(params),
    )
    return cursor.fetchall()


@inwentaryzacja_bp.route('/api/lokalizacje', methods=['GET'])
def get_lokalizacje():
    from datetime import datetime, timedelta

    date_from = request.args.get('from') or ''
    date_to = request.args.get('to') or ''

    def _parse_date(val):
        try:
            return datetime.strptime(val, '%Y-%m-%d')
        except Exception:
            return None

    start_date = _parse_date(date_from) or datetime.now()
    end_date = _parse_date(date_to) or start_date
    end_date_exclusive = end_date + timedelta(days=1)

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT DISTINCT UPPER(lokalizacja) AS lokalizacja
        FROM magazyn_inwentaryzacja_sesje
        WHERE created_at >= %s
          AND created_at < %s
          AND lokalizacja IS NOT NULL
          AND lokalizacja <> ''
        ORDER BY UPPER(lokalizacja) ASC
        """,
        (start_date.strftime('%Y-%m-%d'), end_date_exclusive.strftime('%Y-%m-%d')),
    )
    locations = {row['lokalizacja'] for row in cursor.fetchall()}
    production = _production_inventory_entries(
        cursor, start_date.strftime('%Y-%m-%d'), end_date_exclusive.strftime('%Y-%m-%d')
    )
    locations.update(row['obszar'] for row in production if row['obszar'])
    conn.close()

    return jsonify({"success": True, "locations": sorted(locations)})

@inwentaryzacja_bp.route('/api/zapisz-wpis', methods=['POST'])
def zapisz_wpis():
    data = request.json
    rolls_szt = data.get('rolls_szt')
    if isinstance(rolls_szt, list) and len(rolls_szt) >= 2:
        success, msg, created_ssccs = InwentaryzacjaService.save_split_tape_rolls(
            data['sesja_id'],
            data.get('paleta_id'),
            data.get('typ_palety'),
            data.get('nazwa'),
            data.get('lokalizacja'),
            data.get('nr_partii'),
            data.get('waga_systemowa', 0),
            rolls_szt,
            session.get('login', 'system'),
            data.get('linia', 'PSD'),
            data.get('nr_palety'),
            data.get('data_produkcji'),
            data.get('data_przydatnosci'),
            data.get('typ_opakowania', 'Taśma'),
            data.get('jednostka', 'szt')
        )
        return jsonify({"success": success, "message": msg, "created_ssccs": created_ssccs})

    sys_loc = data.get('lokalizacja_systemowa')
    if not sys_loc and (data.get('paleta_id') or data.get('nr_palety')):
        sys_loc = InwentaryzacjaService.resolve_current_system_location(
            data.get('paleta_id'),
            data.get('typ_palety'),
            data.get('linia', 'PSD'),
            data.get('nr_palety'),
        )

    success, msg = InwentaryzacjaService.add_entry(
        data['sesja_id'],
        data.get('paleta_id'),
        data.get('typ_palety'),
        data.get('nazwa'),
        data.get('lokalizacja'),
        data.get('nr_partii'),
        data.get('waga_systemowa', 0),
        data.get('waga_faktyczna', 0),
        session.get('login', 'system'),
        data.get('linia', 'PSD'),
        data.get('nr_palety'),
        data.get('data_produkcji'),
        data.get('data_przydatnosci'),
        data.get('typ_opakowania', 'brak'),
        data.get('jednostka', 'kg'),
        lokalizacja_systemowa=sys_loc,
    )

    return jsonify({"success": success, "message": msg})

@inwentaryzacja_bp.route('/raport/<int:sesja_id>')
def raport(sesja_id):
    entries = InwentaryzacjaService.get_report(sesja_id)
    
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT * FROM magazyn_inwentaryzacja_sesje WHERE id = %s", (sesja_id,))
    sesja = cursor.fetchone()
    conn.close()
    
    role = (session.get('rola') or '').lower().replace(' ', '').replace('_', '').replace('-', '').strip()
    
    return render_template('inwentaryzacja/raport.html', entries=entries, sesja=sesja, role=role)

@inwentaryzacja_bp.route('/api/lookup-pallet', methods=['GET'])
def lookup_pallet():
    code = request.args.get('code', '').strip().upper()
    if not code:
        return jsonify({"success": False, "message": "Brak kodu"})
        
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    pallet = None
    
    # Clean code: if it starts with prefix like SUR-, OPK-, DOD-, PAL-
    clean_id = None
    code_prefix = None
    if '-' in code:
        parts = code.split('-')
        if parts:
            code_prefix = parts[0]
        if len(parts) > 1 and parts[1].isdigit():
            clean_id = int(parts[1])
            
    # 1. Search in surowce
    if clean_id and code_prefix == 'SUR':
        cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'surowiec' as typ_palety, linia, jednostka FROM magazyn_surowce WHERE id = %s", (clean_id,))
        pallet = cursor.fetchone()
    else:
        cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'surowiec' as typ_palety, linia, jednostka FROM magazyn_surowce WHERE nr_palety = %s", (code,))
        pallet = cursor.fetchone()
        
    # 2. Search in opakowania (including ROL... subrolls resolved to mother pallet)
    if not pallet and code.startswith('ROL'):
        try:
            from app.repositories.packaging_subroll_repository import PackagingSubrollRepository
            sub_row = PackagingSubrollRepository.find_by_roll_code(cursor, code)
            if sub_row and str(sub_row.get('status') or '').upper() == 'NA_PALECIE':
                cursor.execute(
                    "SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'opakowanie' as typ_palety, linia, 'szt' as jednostka FROM magazyn_opakowania WHERE id = %s",
                    (int(sub_row['parent_opakowanie_id']),),
                )
                pallet = cursor.fetchone()
        except Exception:
            pass
    if not pallet:
        # Legacy compatibility: accept old OPA-* IDs and normalize them to opakowania.
        if clean_id and code_prefix in ('OPK', 'OPA'):
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'opakowanie' as typ_palety, linia, 'szt' as jednostka FROM magazyn_opakowania WHERE id = %s", (clean_id,))
            pallet = cursor.fetchone()
        else:
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'opakowanie' as typ_palety, linia, 'szt' as jednostka FROM magazyn_opakowania WHERE nr_palety = %s", (code,))
            pallet = cursor.fetchone()

    # 3. Search in dodatki
    if not pallet:
        if clean_id and code_prefix == 'DOD':
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, 'brak' as typ_opakowania, 'dodatek' as typ_palety, linia, 'kg' as jednostka FROM magazyn_dodatki WHERE id = %s", (clean_id,))
            pallet = cursor.fetchone()
        else:
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, data_produkcji, data_przydatnosci, 'brak' as typ_opakowania, 'dodatek' as typ_palety, linia, 'kg' as jednostka FROM magazyn_dodatki WHERE nr_palety = %s", (code,))
            pallet = cursor.fetchone()
            
    # 4. Search in wyroby gotowe (PSD / AGRO)
    if not pallet:
        hall_contexts = ['PSD', 'AGRO']
        for hall in hall_contexts:
            table = get_table_name('magazyn_palety', hall)
            if clean_id and code_prefix in ('PAL', 'PAT'):
                cursor.execute(f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'wyrób gotowy' as typ_palety, linia, 'kg' as jednostka FROM {table} WHERE id = %s", (clean_id,))
                pallet = cursor.fetchone()
            else:
                cursor.execute(f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as stan_magazynowy, data_produkcji, data_przydatnosci, typ_opakowania, 'wyrób gotowy' as typ_palety, linia, 'kg' as jednostka FROM {table} WHERE nr_palety = %s", (code,))
                pallet = cursor.fetchone()
            if pallet:
                break
                
    conn.close()
    
    if pallet:
        # Format dates as YYYY-MM-DD
        if pallet.get('data_produkcji') and hasattr(pallet['data_produkcji'], 'strftime'):
            pallet['data_produkcji'] = pallet['data_produkcji'].strftime('%Y-%m-%d')
        if pallet.get('data_przydatnosci') and hasattr(pallet['data_przydatnosci'], 'strftime'):
            pallet['data_przydatnosci'] = pallet['data_przydatnosci'].strftime('%Y-%m-%d')
            
        return jsonify({"success": True, "pallet": pallet})
    else:
        return jsonify({"success": False, "message": "Nie znaleziono palety o takim kodzie/SSCC"})

@inwentaryzacja_bp.route('/api/search-pallets', methods=['GET'])
def search_pallets():
    query = request.args.get('query', '').strip().upper()
    typ = request.args.get('typ', '').strip()
    
    if len(query) < 2:
        return jsonify({"success": True, "pallets": []})
        
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    like_q = f"%{query}%"
    pallets = []
    
    try:
        # Surowce
        if not typ or typ == 'surowiec':
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'surowiec' as typ_palety, linia, jednostka FROM magazyn_surowce WHERE UPPER(nr_palety) LIKE %s OR UPPER(nazwa) LIKE %s OR UPPER(nr_partii) LIKE %s LIMIT 20", (like_q, like_q, like_q))
            pallets.extend(cursor.fetchall())
            
        # Opakowania
        if not typ or typ == 'opakowanie':
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'opakowanie' as typ_palety, linia, 'szt' as jednostka FROM magazyn_opakowania WHERE UPPER(nr_palety) LIKE %s OR UPPER(nazwa) LIKE %s OR UPPER(nr_partii) LIKE %s LIMIT 20", (like_q, like_q, like_q))
            pallets.extend(cursor.fetchall())
            
        # Dodatki
        if not typ or typ == 'dodatek':
            cursor.execute("SELECT id, nr_palety, nazwa, nr_partii, stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'dodatek' as typ_palety, linia, 'kg' as jednostka FROM magazyn_dodatki WHERE UPPER(nr_palety) LIKE %s OR UPPER(nazwa) LIKE %s OR UPPER(nr_partii) LIKE %s LIMIT 20", (like_q, like_q, like_q))
            pallets.extend(cursor.fetchall())
            
        # Wyroby gotowe
        if not typ or typ == 'wyrób gotowy':
            for hall in ['PSD', 'AGRO']:
                table = get_table_name('magazyn_palety', hall)
                cursor.execute(f"SELECT id, nr_palety, produkt as nazwa, nr_partii, waga_netto as stan_magazynowy, lokalizacja, data_produkcji, data_przydatnosci, 'wyrób gotowy' as typ_palety, linia, 'kg' as jednostka FROM {table} WHERE UPPER(nr_palety) LIKE %s OR UPPER(produkt) LIKE %s OR UPPER(nr_partii) LIKE %s LIMIT 20", (like_q, like_q, like_q))
                pallets.extend(cursor.fetchall())
                
        # Deduplicate pallets by SSCC if present, otherwise by (typ_palety, id)
        unique_p = {}
        for p in pallets:
            clean_sscc = str(p.get('nr_palety') or '').replace('(00)', '').replace(']C1', '').strip().upper()
            k = f"SSCC:{clean_sscc}" if clean_sscc else f"ID:{p.get('typ_palety')}_{p.get('id')}"
            if k not in unique_p:
                unique_p[k] = p
        pallets = list(unique_p.values())

        # Format dates and limit to 30 overall
        for p in pallets[:30]:
            if p.get('data_produkcji') and hasattr(p['data_produkcji'], 'strftime'):
                p['data_produkcji'] = p['data_produkcji'].strftime('%Y-%m-%d')
            if p.get('data_przydatnosci') and hasattr(p['data_przydatnosci'], 'strftime'):
                p['data_przydatnosci'] = p['data_przydatnosci'].strftime('%Y-%m-%d')
                
        return jsonify({"success": True, "pallets": pallets[:30]})
    finally:
        conn.close()

@inwentaryzacja_bp.route('/api/zamknij-sesje', methods=['POST'])
def zamknij_sesje():
    sesja_id = request.json.get('sesja_id')
    success, msg = InwentaryzacjaService.close_session(sesja_id)
    return jsonify({"success": success, "message": msg})

@inwentaryzacja_bp.route('/api/zatwierdz-inwentaryzacje', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def zatwierdz_inwentaryzacje():
    sesja_id = request.json.get('sesja_id')
    success, msg = InwentaryzacjaService.apply_inventory(sesja_id, session.get('login', 'system'))
    missing_count = 0
    if success:
        try:
            from app.services.inventory_missing_buffer_service import InventoryMissingBufferService
            missing_count = InventoryMissingBufferService.count_missing_pallets()
        except Exception:
            missing_count = 0
    return jsonify({"success": success, "message": msg, "missing_buffer_count": missing_count})
    
@inwentaryzacja_bp.route('/api/edytuj-sesje', methods=['POST'])
def edytuj_sesje():
    data = request.json
    sesja_id = data.get('sesja_id')
    lokalizacja = data.get('lokalizacja')
    comment = data.get('comment')
    success, msg = InwentaryzacjaService.update_session(sesja_id, lokalizacja, comment)
    return jsonify({"success": success, "message": msg})
    
@inwentaryzacja_bp.route('/api/usun-sesje', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def usun_sesje():
    sesja_id = request.json.get('sesja_id')
    success, msg = InwentaryzacjaService.delete_session(sesja_id)
    return jsonify({"success": success, "message": msg})

@inwentaryzacja_bp.route('/api/wznow-sesje', methods=['POST'])
def wznow_sesje():
    sesja_id = request.json.get('sesja_id')
    success, msg = InwentaryzacjaService.resume_session(sesja_id)
    return jsonify({"success": success, "message": msg})
    
@inwentaryzacja_bp.route('/api/cofnij-zatwierdzenie', methods=['POST'])
@roles_required('lider', 'admin', 'masteradmin', 'kierownik', 'zarzad')
def cofnij_zatwierdzenie():
    sesja_id = request.json.get('sesja_id')
    success, msg = InwentaryzacjaService.revert_session(sesja_id)
    return jsonify({"success": success, "message": msg})

@inwentaryzacja_bp.route('/podsumowanie-dnia', methods=['GET'])
def podsumowanie_dnia():
    from datetime import datetime
    
    date_str = request.args.get('date')
    if not date_str:
        date_str = datetime.now().strftime('%Y-%m-%d')
        
    summary = InwentaryzacjaService.get_daily_summary(date_str)
    
    # Przekazanie typów do pętli w Jinja i ładnych nazw
    kategorie = {
        'surowiec': 'Surowce',
        'opakowanie': 'Opakowania',
        'dodatek': 'Dodatki',
        'wyrób gotowy': 'Wyroby Gotowe'
    }
    
    return render_template('inwentaryzacja/podsumowanie_dnia.html', date_str=date_str, summary=summary, kategorie=kategorie)


@inwentaryzacja_bp.route('/drukuj-zbiorczo', methods=['GET'])
def drukuj_zbiorczo():
    from datetime import datetime, timedelta

    date_from = request.args.get('from') or ''
    date_to = request.args.get('to') or ''
    locs = [loc.strip().upper() for loc in request.args.getlist('loc') if loc.strip()]

    def _parse_date(val):
        try:
            return datetime.strptime(val, '%Y-%m-%d')
        except Exception:
            return None

    start_date = _parse_date(date_from) or datetime.now()
    end_date = _parse_date(date_to) or start_date
    end_date_exclusive = end_date + timedelta(days=1)

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)

    where = ["created_at >= %s", "created_at < %s"]
    params = [start_date.strftime('%Y-%m-%d'), end_date_exclusive.strftime('%Y-%m-%d')]

    if locs:
        placeholders = ','.join(['%s'] * len(locs))
        where.append(f"UPPER(lokalizacja) IN ({placeholders})")
        params.extend(locs)

    query = "SELECT * FROM magazyn_inwentaryzacja_sesje WHERE " + " AND ".join(where) + " ORDER BY created_at ASC, id ASC"
    cursor.execute(query, tuple(params))
    sessions = cursor.fetchall()
    production_entries = _production_inventory_entries(cursor, params[0], params[1], locs)
    conn.close()

    report_items = []
    for sesja in sessions:
        entries = InwentaryzacjaService.get_report(sesja['id'])
        report_items.append({'sesja': sesja, 'entries': entries})

    return render_template(
        'inwentaryzacja/raport_zbiorczy.html',
        report_items=report_items,
        production_entries=production_entries,
        date_from=start_date.strftime('%Y-%m-%d'),
        date_to=end_date.strftime('%Y-%m-%d'),
        selected_locations=locs,
    )

