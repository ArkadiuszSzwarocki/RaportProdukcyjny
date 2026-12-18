from flask import render_template, request, jsonify, redirect, url_for, current_app, session
import traceback
from app.db import get_db_connection, get_table_name
from app.decorators import login_required
from app.services.magazyn_dostawy.delivery_queries import DeliveryQueries
from app.services.magazyn_dostawy.delivery_command_service import DeliveryCommandService
from app.services.magazyn_dostawy.acceptance_service import AcceptanceService
from app.services.magazyn_dostawy.location_service import LocationService
from app.utils.pallet_label import prepare_pallet_label_data
from app.utils.pallet_id import generate_pallet_id
from ..config import (
    LOKALIZACJE_SZCZEGOLOWE, BUFORY, LOKALIZACJE, LOKALIZACJE_CEL,
    _safe_float, _safe_datetime_str, _format_label_weight
)
import json
from datetime import datetime
from ..base import magazyn_dostawy_bp

@magazyn_dostawy_bp.route('/')
def lista_dostaw():
    linia = request.args.get('linia', 'PSD').upper()
    # Lista przesuniec ma pokazywac tylko ruchy wewnetrzne (bez dostawcy zewnetrznego).
    scope='osip' if linia=='OSIP' else 'centrala'
    linia='OSIP' if scope=='osip' else 'ALL'
    dostawy = [d for d in DeliveryQueries.get_dostawy(linia,warehouse_scope=scope) if not str(d.get('supplier') or '').strip()]
    return render_template('magazyn_dostawy/lista.html', dostawy=dostawy, linia=linia)

@magazyn_dostawy_bp.route('/oczekujace')
def oczekujace():
    linia = request.args.get('linia', 'PSD').upper()
    # Uniwersalny skaner - pobieraj dane ze wszystkich linii dla pending_scan_items
    dostawy = DeliveryQueries.get_oczekujace('ALL')
    dostawy['dostawy']=[d for d in dostawy['dostawy'] if (str(d.get('linia') or '').upper()=='OSIP') == (linia=='OSIP')]
    pending_scan_items = []

    def _safe_date(value):
        if not value:
            return ''
        if isinstance(value, str):
            return value[:10]
        try:
            return value.strftime('%Y-%m-%d')
        except Exception:
            return ''

    conn = get_db_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        items_changed = False

        def _item_stage(delivery_status: str, item: dict):
            pallet_status = str(item.get('pallet_status') or '').upper()
            if str(delivery_status).upper() == 'PUTAWAY_IN_PROGRESS' or pallet_status == 'PUTAWAY_PENDING':
                return 'PUTAWAY_PENDING', 'PUTAWAY', 'Oczekuje na skan lokalizacji docelowej'
            if pallet_status == 'IN_RECEPTION_ZONE':
                return 'IN_RECEPTION_ZONE', 'PRZYJECIE', 'W strefie przyjęć'
            if pallet_status == 'AWAITING_LABEL':
                return 'AWAITING_LABEL', 'ETYKIETY', 'Oczekuje na etykietę SSCC'
            return pallet_status or 'PENDING', 'PRZYJECIE', 'Oczekuje na przyjęcie'

        for d in dostawy.get('dostawy', []) or []:
            items = d.get('items_parsed') or []
            delivery_changed = False
            delivery_status = str(d.get('status') or '').upper()

            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    item = {}
                    items[idx] = item
                    delivery_changed = True
                if item.get('id') in (None, ''):
                    item['id'] = f"legacy_{idx}"
                    delivery_changed = True

            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get('rejected'):
                    continue
                if delivery_status == 'PUTAWAY_IN_PROGRESS' and item.get('putaway_confirmed_at'):
                    continue
                if delivery_status != 'PUTAWAY_IN_PROGRESS' and item.get('accepted'):
                    continue

                nr_palety = item.get('nr_palety') or item.get('sourcePalletNo')
                if not nr_palety:
                    p_type = 'opakowanie' if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or str(item.get('unit')).lower() == 'szt' else 'surowiec'
                    item['nr_palety'] = generate_pallet_id(linia, type=p_type)
                    nr_palety = item.get('nr_palety')
                    delivery_changed = True
                if not nr_palety:
                    continue

                qty_raw = item.get('netWeight') if item.get('netWeight') not in (None, '') else item.get('unitsPerPallet')
                qty = _safe_float(qty_raw) if qty_raw not in (None, '') else 0
                stage_code, workflow_mode, stage_label = _item_stage(delivery_status, item)

                pending_scan_items.append({
                    'dostawa_id': d.get('id'),
                    'order_ref': d.get('order_ref') or '',
                    'lokalizacja_do': d.get('lokalizacja_do') or '',
                    'delivery_status': delivery_status,
                    'item_id': item.get('id'),
                    'nr_palety': str(nr_palety).strip().upper(),
                    'product_name': item.get('productName') or '',
                    'nr_partii': item.get('nr_partii') or '',
                    'data_produkcji': _safe_date(item.get('data_produkcji')),
                    'data_przydatnosci': _safe_date(item.get('data_przydatnosci')),
                    'qty': qty,
                    'p_type': 'packaging' if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or str(item.get('unit')).lower() == 'szt' else 'surowiec',
                    'pallet_status': stage_code,
                    'workflow_mode': workflow_mode,
                    'workflow_stage_label': stage_label,
                    'putaway_suggested_location': item.get('putaway_suggested_location') or '',
                })

            if delivery_changed:
                cursor.execute(
                    "UPDATE magazyn_dostawy SET items = %s WHERE id = %s",
                    (json.dumps(items), d.get('id'))
                )
                d['items_parsed'] = items
                items_changed = True

        for p in dostawy.get('wg', []) or []:
            nr_palety = p.get('nr_palety')
            if not nr_palety:
                continue
            pending_scan_items.append({
                'dostawa_id': None,
                'order_ref': f"Zlecenie #{p.get('numer_zlecenia') or p.get('plan_id') or ''}",
                'lokalizacja_do': p.get('suggested_location') or 'MGW01',
                'delivery_status': 'OCZEKUJE',
                'item_id': f"wg_{p.get('id')}",
                'nr_palety': str(nr_palety).strip().upper(),
                'product_name': p.get('nazwa_produktu') or '',
                'nr_partii': p.get('nr_partii') or '',
                'data_produkcji': _safe_date(p.get('data_dodania')),
                'data_przydatnosci': _safe_date(p.get('termin_przydatnosci')),
                'qty': _safe_float(p.get('waga') or p.get('waga_potwierdzona') or 0),
                'p_type': 'wyrob_gotowy',
                'pallet_status': 'PENDING',
                'workflow_mode': 'WG',
                'workflow_stage_label': 'Wyrób gotowy (produkcja)',
                'putaway_suggested_location': p.get('suggested_location') or 'MGW01',
                'linia': p.get('linia') or linia,
                'wg_id': p.get('id'),
            })

        if items_changed:
            conn.commit()
    finally:
        conn.close()

    return render_template('magazyn_dostawy/oczekujace.html',
                           dostawy=dostawy, linia=linia,
                           lok_grupy=LOKALIZACJE_SZCZEGOLOWE,
                           pending_scan_items=pending_scan_items)

@magazyn_dostawy_bp.route('/nowa')
@magazyn_dostawy_bp.route('/edycja/<dostawa_id>')
def edycja_dostawy(dostawa_id=None):
    dostawa_id = dostawa_id or request.args.get('id')
    linia = request.args.get('linia', 'PSD').upper()
    conn = get_db_connection()
    dostawa = None
    wszystkie_produkty = []
    try:
        cursor = conn.cursor(dictionary=True)
        if dostawa_id:
            cursor.execute("SELECT * FROM magazyn_dostawy WHERE id = %s", (dostawa_id,))
            dostawa = cursor.fetchone()
            if dostawa and dostawa.get('items'):
                dostawa['items'] = json.loads(dostawa['items'])

            if dostawa and str(dostawa.get('status') or '').upper() == 'COMPLETED' and request.args.get('view_report') == '1':
                return redirect(url_for('magazyn_dostawy.raport_przesuniecia', dostawa_id=dostawa_id, linia=linia))

        # Pobierz aktywne (niezrealizowane) zamówienia magazynowe
        from app.services.warehouse_order_service import WarehouseOrderService
        order_service = WarehouseOrderService()
        aktywne_zamowienia = order_service.get_all_orders(status_filter='NOWE')

        table_sur = get_table_name('magazyn_surowce', linia)
        table_opk = get_table_name('magazyn_opakowania', linia)
        table_wg = get_table_name('magazyn_palety', linia)
        wszystkie_produkty = set()
        for query, p in [
            ("SELECT DISTINCT nazwa FROM slownik_surowcow WHERE nazwa IS NOT NULL AND TRIM(nazwa) != ''", ()),
            ("SELECT DISTINCT nazwa FROM magazyn_opakowania WHERE nazwa IS NOT NULL AND TRIM(nazwa) != ''", ()),
            ("SELECT DISTINCT nazwa FROM magazyn_dodatki WHERE linia = %s AND nazwa IS NOT NULL AND TRIM(nazwa) != ''", (linia,)),
            (f"SELECT DISTINCT produkt as nazwa FROM {table_wg} WHERE produkt IS NOT NULL AND TRIM(produkt) != ''", ())
        ]:
            try:
                cursor.execute(query, p)
                wszystkie_produkty.update([r['nazwa'].strip() for r in cursor.fetchall() if r and r.get('nazwa')])
            except Exception:
                pass
        wszystkie_produkty = sorted(list(wszystkie_produkty))

        printers = []
        try:
            cursor.execute("SELECT id, nazwa, ip, lokalizacja FROM drukarki WHERE aktywna = 1")
            printers = cursor.fetchall()
        except Exception as pe:
            print(f"Error fetching printers in edycja_dostawy: {pe}")

    finally:
        conn.close()

    return render_template(
        'magazyn_dostawy/edycja.html',
        dostawa=dostawa, linia=linia,
        wszystkie_produkty=wszystkie_produkty,
        aktywne_zamowienia=aktywne_zamowienia,
        lokalizacje=LOKALIZACJE,
        printers=printers,
        now_str=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    )

@magazyn_dostawy_bp.route('/przyjecie-ruchu/<dostawa_id>')
def przyjecie_ruchu(dostawa_id):
    """Formularz etapu 2: potwierdzenie przyjęcia przesunięcia lub dostawy zewnętrznej."""
    linia = request.args.get('linia', 'PSD').upper()
    conn = get_db_connection()
    dostawa = None
    pending_items = []
    accepted_count = 0
    total_count = 0
    is_external_delivery = False
    try:
        cursor = conn.cursor(dictionary=True)
        # Szukamy tylko po ID, bo ID jest unikalne. Pozwala to otworzyć dostawę 
        # nawet gdy linia w URL to 'ALL'.
        cursor.execute("SELECT * FROM magazyn_dostawy WHERE id = %s", (dostawa_id,))
        dostawa = cursor.fetchone()
        if not dostawa:
            return f"Nie znaleziono przesunięcia o ID: {dostawa_id}", 404
        
        # Pobieramy linię z bazy, jeśli ta w URL to 'ALL'
        if linia == 'ALL':
            linia = str(dostawa.get('linia', 'PSD')).upper()

        if dostawa.get('items'):
            try:
                dostawa['items_parsed'] = json.loads(dostawa['items'])
            except Exception:
                dostawa['items_parsed'] = []
        else:
            dostawa['items_parsed'] = []

        # Backward compatibility: ensure each item has a stable id for template/actions.
        items_changed = False
        for idx, item in enumerate(dostawa['items_parsed']):
            if not isinstance(item, dict):
                item = {}
                dostawa['items_parsed'][idx] = item
                items_changed = True
            if item.get('id') in (None, ''):
                item['id'] = f"legacy_{idx}"
                items_changed = True

        # Pre-assign SSCC for pending items without pallet number.
        for item in dostawa['items_parsed']:
            if not isinstance(item, dict):
                continue
            if item.get('accepted') or item.get('rejected'):
                continue
            if item.get('nr_palety') or item.get('sourcePalletNo'):
                continue

            p_type = 'opakowanie' if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or str(item.get('unit')).lower() == 'szt' else 'surowiec'
            item['nr_palety'] = generate_pallet_id(linia, type=p_type)
            items_changed = True

        if items_changed:
            cursor.execute(
                "UPDATE magazyn_dostawy SET items = %s WHERE id = %s",
                (json.dumps(dostawa['items_parsed']), dostawa_id)
            )
            conn.commit()

        total_count = len(dostawa['items_parsed'])
        accepted_count = sum(1 for it in dostawa['items_parsed'] if it.get('accepted') or it.get('rejected'))
        pending_items = [it for it in dostawa['items_parsed'] if not it.get('accepted') and not it.get('rejected')]

        has_item_source = any(
            bool(str(it.get('sourceSpot') or '').strip())
            for it in dostawa['items_parsed']
            if isinstance(it, dict)
        )
        is_external_delivery = bool(str(dostawa.get('supplier') or '').strip())

        printers = []
        try:
            cursor.execute("SELECT id, nazwa, ip, lokalizacja FROM drukarki WHERE aktywna = 1")
            printers = cursor.fetchall()
        except Exception as pe:
            print(f"Error fetching printers in przyjecie_ruchu: {pe}")
    finally:
        conn.close()

    def _safe_date(value):
        if not value:
            return ''
        if isinstance(value, str):
            return value[:10]
        try:
            return value.strftime('%Y-%m-%d')
        except Exception:
            return ''

    pending_print_items = []
    for item in dostawa.get('items_parsed', []) or []:
        if not isinstance(item, dict):
            continue
        if item.get('rejected'):
            continue

        raw_qty = item.get('netWeight')
        if raw_qty in (None, ''):
            raw_qty = item.get('unitsPerPallet')

        qty = 0
        if raw_qty not in (None, ''):
            try:
                qty = float(str(raw_qty).replace(',', '.'))
            except (TypeError, ValueError):
                qty = 0

        pending_print_items.append({
            'nr_palety': item.get('nr_palety') or item.get('sourcePalletNo'),
            'product_name': item.get('productName'),
            'nr_partii': item.get('nr_partii'),
            'data_produkcji': _safe_date(item.get('data_produkcji')),
            'data_przydatnosci': _safe_date(item.get('data_przydatnosci')),
            'qty': qty,
            'p_type': 'packaging' if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or str(item.get('unit')).lower() == 'szt' else 'surowiec',
            'accepted': bool(item.get('accepted')),
        })

    from app.core.transfer_receipt_permissions import can_accept_internal_transfer
    can_accept_transfer_base = can_accept_internal_transfer(linia=linia)

    return render_template(
        'magazyn_dostawy/przyjecie_ruchu.html',
        dostawa=dostawa,
        pending_items=pending_items,
        accepted_count=accepted_count,
        total_count=total_count,
        linia=linia,
        is_external_delivery=is_external_delivery,
        can_accept_transfer_base=can_accept_transfer_base,
        printers=printers,
        pending_print_items=pending_print_items,
        now_str=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    )

@magazyn_dostawy_bp.route('/raport')
def raport():
    linia = request.args.get('linia', 'PSD').upper()
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    dostawy = DeliveryQueries.get_raport(date_from, date_to)
    
    # User mapping for names
    user_mapping = {}
    conn = get_db_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT u.login, p.imie_nazwisko 
            FROM uzytkownicy u 
            JOIN pracownicy p ON u.pracownik_id = p.id
        """)
        user_mapping = {r['login']: r['imie_nazwisko'] for r in cursor.fetchall()}
    except Exception as e:
        print(f"Error fetching user mapping: {e}")
    finally:
        conn.close()

    return render_template('magazyn_dostawy/raport.html',
                           dostawy=dostawy, linia=linia,
                           date_from=date_from, date_to=date_to,
                           user_mapping=user_mapping,
                           now_str=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))

@magazyn_dostawy_bp.route('/raport-przesuniecia/<dostawa_id>')
def raport_przesuniecia(dostawa_id):
    """Raport do druku z pojedynczego przesunięcia/dostawy."""
    autoprint = request.args.get('autoprint', '').lower() in ('1', 'true', 'yes')
    conn = get_db_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM magazyn_dostawy WHERE id = %s", (dostawa_id,))
        dostawa = cursor.fetchone()
        if not dostawa:
            return 'Nie znaleziono raportu przesunięcia', 404

        try:
            items = json.loads(dostawa.get('items') or '[]')
        except Exception:
            items = []

        actual_locations = {}
        actual_times = {}
        if items:
            linia = dostawa.get('linia', 'PSD').upper()
            from app.db import get_table_name
            table_sur = get_table_name('magazyn_surowce', linia)
            table_opk = get_table_name('magazyn_opakowania', linia)
            table_got = get_table_name('magazyn_palety', linia)
            
            nr_palet_sur = []
            nr_palet_opk = []
            nr_palet_got = []
            for item in items:
                nr = item.get('nr_palety')
                if nr:
                    scanned_t = str(item.get('scannedType') or item.get('type') or '').lower()
                    if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or scanned_t == 'opakowanie' or str(item.get('unit')).lower() == 'szt':
                        nr_palet_opk.append(nr)
                    elif scanned_t in ['wyrob_gotowy', 'magazyn', 'produkcja']:
                        nr_palet_got.append(nr)
                    else:
                        nr_palet_sur.append(nr)
            
            still_pending = False
            try:
                if nr_palet_sur:
                    placeholders = ','.join(['%s']*len(nr_palet_sur))
                    cursor.execute(f"SELECT nr_palety, lokalizacja, updated_at FROM {table_sur} WHERE nr_palety IN ({placeholders}) AND stan_magazynowy > 0", tuple(nr_palet_sur))
                    for row in cursor.fetchall():
                        actual_locations[row['nr_palety']] = row['lokalizacja']
                        actual_times[row['nr_palety']] = row['updated_at']
                        if row['lokalizacja'] == 'OCZEKUJĄCE':
                            still_pending = True
                if nr_palet_opk:
                    placeholders = ','.join(['%s']*len(nr_palet_opk))
                    cursor.execute(f"SELECT nr_palety, lokalizacja, updated_at FROM {table_opk} WHERE nr_palety IN ({placeholders}) AND stan_magazynowy > 0", tuple(nr_palet_opk))
                    for row in cursor.fetchall():
                        actual_locations[row['nr_palety']] = row['lokalizacja']
                        actual_times[row['nr_palety']] = row['updated_at']
                        if row['lokalizacja'] == 'OCZEKUJĄCE':
                            still_pending = True
                if nr_palet_got:
                    placeholders = ','.join(['%s']*len(nr_palet_got))
                    cursor.execute(f"SELECT nr_palety, lokalizacja, created_at AS updated_at FROM {table_got} WHERE nr_palety IN ({placeholders}) AND waga_netto > 0", tuple(nr_palet_got))
                    for row in cursor.fetchall():
                        actual_locations[row['nr_palety']] = row['lokalizacja']
                        actual_times[row['nr_palety']] = row['updated_at']
                        if row['lokalizacja'] == 'OCZEKUJĄCE':
                            still_pending = True
                
                is_external = bool(str(dostawa.get('supplier') or '').strip())
                # Reading a report must not complete a delivery. Only the
                # reception workflow can resolve its pending items.
            except Exception as e:
                import logging
                logging.warning(f"Error checking physical pallet locations for delivery {dostawa_id}: {e}")

        rows = []
        summary_map = {}
        reported_totals_by_unit = {}
        moved_totals_by_unit = {}
        rejected_totals_by_unit = {}
        pending_totals_by_unit = {}
        all_target_locations = set() # reload trigger
        for idx, item in enumerate(items, start=1):
            qty_raw = item.get('quantity') or item.get('netWeight') or item.get('unitsPerPallet') or 0
            qty = _safe_float(qty_raw)
            unit = 'szt' if item.get('packageForm') in ('packaging', 'tasma', 'taśma', 'karton') or str(item.get('unit')).lower() == 'szt' else 'kg'
            product_name = (item.get('productName') or 'Brak nazwy').strip() or 'Brak nazwy'
            source_location = item.get('sourceSpot') or dostawa.get('lokalizacja_z') or '-'
            target_location = item.get('lokalizacja_przyjecia') or dostawa.get('lokalizacja_do') or '-'
            nr_pal = item.get('nr_palety')
            
            accepted_at = item.get('accepted_at') or '-'
            if nr_pal and actual_locations.get(nr_pal):
                if actual_locations.get(nr_pal) != 'OCZEKUJĄCE':
                    target_location = actual_locations.get(nr_pal)
                    if actual_times.get(nr_pal):
                        time_val = actual_times.get(nr_pal)
                        try:
                            accepted_at = time_val.strftime('%Y-%m-%d %H:%M:%S')
                        except AttributeError:
                            accepted_at = str(time_val)
            
            if target_location != '-':
                all_target_locations.add(target_location)
                
            accepted = bool(item.get('accepted'))
            rejected = bool(item.get('rejected'))

            if rejected:
                status_label = 'ODRZUCONA'
            elif accepted:
                status_label = 'PRZYJETA'
            else:
                status_label = 'OCZEKUJE'

            row_data = {
                'lp': idx,
                'item_index': idx - 1,
                'item_id': item.get('id') or '',
                'product_name': product_name,
                'qty': qty,
                'unit': unit,
                'nr_palety': item.get('nr_palety') or '-',
                'nr_partii': item.get('nr_partii') or '-',
                'data_produkcji': item.get('data_produkcji') or '-',
                'data_przydatnosci': item.get('data_przydatnosci') or '-',
                'source_location': source_location,
                'target_location': target_location,
                'issued_by': item.get('issued_by') or dostawa.get('created_by') or '-',
                'accepted_by': item.get('accepted_by') or '-',
                'accepted_at': accepted_at,
                'accepted': accepted,
                'rejected': rejected,
                'rejected_by': item.get('rejected_by') or '-',
                'rejected_at': item.get('rejected_at') or '-',
                'rejected_reason': item.get('rejected_reason') or '-',
                'status_label': status_label,
                'quantity_corrections': item.get('quantity_corrections') or [],
            }
            rows.append(row_data)

            summary_key = (product_name, unit, status_label)
            reported_totals_by_unit[unit] = reported_totals_by_unit.get(unit, 0.0) + qty
            summary_map[summary_key] = summary_map.get(summary_key, 0.0) + qty
            if accepted:
                moved_totals_by_unit[unit] = moved_totals_by_unit.get(unit, 0.0) + qty
            elif rejected:
                rejected_totals_by_unit[unit] = rejected_totals_by_unit.get(unit, 0.0) + qty
            else:
                pending_totals_by_unit[unit] = pending_totals_by_unit.get(unit, 0.0) + qty

        summary_rows = []
        for idx, ((name, unit, status_label), qty) in enumerate(sorted(summary_map.items(), key=lambda x: (x[0][0].lower(), x[0][2])), start=1):
            summary_rows.append({'lp': idx, 'product_name': name, 'unit': unit, 'qty': qty, 'status_label': status_label})

        def _to_total_rows(totals_dict):
            return [
                {'unit': unit, 'qty': qty}
                for unit, qty in sorted(totals_dict.items(), key=lambda x: x[0])
                if qty > 0
            ]

        reported_total_rows = _to_total_rows(reported_totals_by_unit)
        moved_total_rows = _to_total_rows(moved_totals_by_unit)
        rejected_total_rows = _to_total_rows(rejected_totals_by_unit)
        pending_total_rows = _to_total_rows(locals().get('pending_totals_by_unit', {}))
        accepted_count = sum(1 for r in rows if r.get('accepted'))
        rejected_count = sum(1 for r in rows if r.get('rejected'))
        pending_count = max(len(rows) - accepted_count - rejected_count, 0)
        
        lokalizacja_do_str = dostawa.get('lokalizacja_do')
        if not lokalizacja_do_str:
            lokalizacja_do_str = ", ".join(sorted(all_target_locations)) if all_target_locations else '-'

        supplier_val = str(dostawa.get('supplier') or '').strip()
        has_supplier = bool(supplier_val) and supplier_val not in ('-', 'None', '')
        is_external = has_supplier
        template_name = 'magazyn_dostawy/raport_dostawy_zewnetrznej_print.html' if is_external else 'magazyn_dostawy/raport_przesuniecia_print.html'
        
        printers = []
        try:
            cursor.execute("SELECT id, nazwa, ip, lokalizacja FROM drukarki WHERE aktywna = 1")
            printers = cursor.fetchall()
        except Exception as pe:
            print(f"Error fetching printers in raport_przesuniecia: {pe}")

        from app.services.osip_report_email_service import OsipReportEmailService
        is_osip_destination = OsipReportEmailService.is_osip_involved(
            dostawa.get('lokalizacja_z'),
            dostawa.get('lokalizacja_do') or lokalizacja_do_str,
            items
        )

        from app.services.magazyn_dostawy.commands.delivery_correction_service import DeliveryCorrectionService
        can_correct_delivery = (
            str(dostawa.get('status') or '').upper() != 'CANCELLED'
            and DeliveryCorrectionService.can_correct_delivery(session.get('rola') or session.get('role') or '')
        )

        return render_template(
            template_name,
            dostawa=dostawa,
            rows=rows,
            summary_rows=summary_rows,
            total_rows=moved_total_rows,
            reported_total_rows=reported_total_rows,
            moved_total_rows=moved_total_rows,
            rejected_total_rows=rejected_total_rows,
            pending_total_rows=pending_total_rows,
            accepted_count=accepted_count,
            rejected_count=rejected_count,
            pending_count=pending_count,
            lokalizacja_do_str=lokalizacja_do_str,
            is_osip_destination=is_osip_destination,
            printers=printers,
            can_correct_delivery=can_correct_delivery,
            created_at_str=_safe_datetime_str(dostawa.get('created_at')),
            confirmed_at_str=_safe_datetime_str(dostawa.get('potwierdzone_at')),
            generated_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            autoprint=autoprint,
        )
    finally:
        conn.close()


@magazyn_dostawy_bp.route('/api/send-osip-report/<dostawa_id>', methods=['POST'])
@login_required
def api_send_osip_report(dostawa_id):
    """API do wysyłki raportu przesunięcia / dostawy na adres e-mail OSIP (tylko jeśli cel to OSIP)."""
    from app.services.osip_report_email_service import OsipReportEmailService
    service = OsipReportEmailService()
    success, message = service.send_central_delivery_osip_report(dostawa_id)
    if success:
        return jsonify({'success': True, 'message': message})
    return jsonify({'success': False, 'error': message}), 400


@magazyn_dostawy_bp.route('/<dostawa_id>')
def dostawa_fallback_redirect(dostawa_id):
    """Fallback redirect dla bezpośrednich adresów URL typu /magazyn-dostawy/<dostawa_id>."""
    linia = request.args.get('linia', 'ALL')
    conn = get_db_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id, status, supplier, lokalizacja_z FROM magazyn_dostawy WHERE id = %s", (dostawa_id,))
        order = cursor.fetchone()
        if not order:
            return redirect(url_for('magazyn_dostawy.oczekujace', linia=linia))
        
        status = str(order.get('status') or '').upper()
        if status == 'COMPLETED':
            return redirect(url_for('magazyn_dostawy.raport_przesuniecia', dostawa_id=dostawa_id, linia=linia))
        
        # Jeśli to ruch oczekujący na przyjęcie (lub w toku)
        return redirect(url_for('magazyn_dostawy.przyjecie_ruchu', dostawa_id=dostawa_id, linia=linia))
    except Exception as e:
        print(f"Błąd dostawa_fallback_redirect: {e}")
        return redirect(url_for('magazyn_dostawy.oczekujace', linia=linia))
    finally:
        conn.close()



