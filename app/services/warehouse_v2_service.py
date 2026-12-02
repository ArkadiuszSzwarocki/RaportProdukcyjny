# cspell:words przyd
from flask import g, has_request_context
import re
import math
from app.db import get_db_connection, get_table_name
from datetime import datetime
from app.utils.location_validator import validate_warehouse_location, is_production_tank_code

class WarehouseV2Service:
    @staticmethod
    def get_pallet_history(pallet_id, pallet_type, linia='PSD', sscc=None):
        """Zwraca historię ruchów palety ściśle odseparowaną wg typu i unikalnego identyfikatora."""
        from app.services.warehouse_v2.pallet_history_service import PalletHistoryService
        return PalletHistoryService.get_pallet_history(pallet_id, pallet_type, linia=linia, sscc=sscc)

    @staticmethod
    def update_material_type(pallet_id, pallet_type, new_material_type, worker_login, linia='PSD'):
        """Aktualizuje typ materiału dla opakowania / surowca."""
        from app.services.warehouse_v2.pallet_material_service import PalletMaterialService
        return PalletMaterialService.update_material_type(pallet_id, pallet_type, new_material_type, worker_login, linia)

    @staticmethod
    def bulk_update_material_type(pallet_ids, pallet_type, new_material_type, worker_login, linia='PSD'):
        """Masowo aktualizuje typ materiału dla listy palet."""
        from app.services.warehouse_v2.pallet_material_service import PalletMaterialService
        return PalletMaterialService.bulk_update_material_type(pallet_ids, pallet_type, new_material_type, worker_login, linia)

    @staticmethod
    def move_pallet(pallet_id, pallet_type, new_location, worker_login, linia='PSD', amount_to_move=None,
                    *, required_source_locations=None, expected_quantity=None):
        """Przenosi paletę na nową lokalizację. Jeśli amount_to_move < ilość systemowa, dzieli paletę."""
        
        if not str(new_location or '').strip():
            return False, "Podaj lokalizację docelową.", None
        if amount_to_move is not None:
            try:
                amount_to_move = float(amount_to_move)
            except (TypeError, ValueError):
                return False, "Podaj prawidłową ilość do przesunięcia.", None
            if not math.isfinite(amount_to_move) or amount_to_move <= 0:
                return False, "Podaj dodatnią, skończoną ilość do przesunięcia.", None
        if new_location:
            new_location = new_location.strip().upper()
            
            # --- ZASYP / PRZEKAZANIE NA PRODUKCJĘ ---
            from app.utils.location_validator import is_production_tank_code
            if is_production_tank_code(new_location):
                if pallet_type != 'Surowiec':
                    return False, f"BŁĄD: Do stacji zasypowej ({new_location}) można wydać tylko Surowce."
                    
                # Pobieramy ilość do wydania
                conn_tmp = get_db_connection()
                try:
                    cur_tmp = conn_tmp.cursor()
                    table_surowce = get_table_name('magazyn_surowce', linia)
                    cur_tmp.execute(f"SELECT stan_magazynowy FROM {table_surowce} WHERE id = %s", (pallet_id,))
                    row_tmp = cur_tmp.fetchone()
                    if not row_tmp:
                        return False, "Nie znaleziono palety surowca."
                    qty = amount_to_move if amount_to_move is not None else float(row_tmp[0])
                finally:
                    conn_tmp.close()
                    
                # Wywołaj proces zasypu (dokładnie tak jak w skanerze głównym)
                from app.services.scanner_service import ScannerService
                try:
                    success, msg, extra_data = ScannerService.dispatch_to_production(
                        surowiec_id=pallet_id,
                        ilosc=qty,
                        worker_login=worker_login,
                        linia=linia,
                        zbiornik=new_location,
                        komentarz="Zasyp (z panelu magazynu)"
                    )
                    if success:
                        return True, f"Przekazano na produkcję ({new_location})."
                    return False, f"Błąd przekazania: {msg}"
                except Exception as e:
                    return False, f"Błąd krytyczny zasypu: {str(e)}"
                    
            # --- ZWYKŁE PRZESUNIĘCIE MAGAZYNOWE ---
            from app.utils.location_validator import validate_warehouse_location
            is_valid, error_msg = validate_warehouse_location(new_location, allow_empty=False)
            if not is_valid:
                return False, error_msg


        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            from app.utils.location_validator import validate_registered_warehouse_location
            valid, error = validate_registered_warehouse_location(cursor, new_location)
            if not valid:
                return False, error, None
            
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
            else:
                table = get_table_name('magazyn_palety', linia)

            # Pobierz stare dane do logu i podziału
            col_qty = 'waga_netto' if pallet_type == 'Wyrób Gotowy' else 'stan_magazynowy'
            row = None
            if isinstance(pallet_id, int) or (isinstance(pallet_id, str) and pallet_id.isdigit()):
                cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (int(pallet_id),))
                row = cursor.fetchone()
            if not row:
                cursor.execute(f"SELECT * FROM {table} WHERE nr_palety = %s FOR UPDATE", (str(pallet_id),))
                row = cursor.fetchone()
            if not row and has_request_context() and getattr(g, 'warehouse_resource', None):
                # A verified HTTP resource must never fall back to another warehouse.
                return False, 'Paleta nie istnieje w zweryfikowanym magazynie.'

            if not row and pallet_type != 'Dodatek':
                alt_linia = 'PSD' if str(linia).upper() == 'AGRO' else 'AGRO'
                if pallet_type == 'Surowiec':
                    alt_table = get_table_name('magazyn_surowce', alt_linia)
                elif pallet_type == 'Opakowanie':
                    alt_table = get_table_name('magazyn_opakowania', alt_linia)
                else:
                    alt_table = get_table_name('magazyn_palety', alt_linia)
                if isinstance(pallet_id, int) or (isinstance(pallet_id, str) and pallet_id.isdigit()):
                    cursor.execute(f"SELECT * FROM {alt_table} WHERE id = %s FOR UPDATE", (int(pallet_id),))
                    alt_row = cursor.fetchone()
                else:
                    alt_row = None
                if not alt_row:
                    cursor.execute(f"SELECT * FROM {alt_table} WHERE nr_palety = %s FOR UPDATE", (str(pallet_id),))
                    alt_row = cursor.fetchone()
                if alt_row:
                    table = alt_table
                    linia = alt_linia
                    row = alt_row

            if not row:
                # Sprawdź czy to oczekujące przesunięcie / dostawa w magazyn_dostawy
                code_to_check = str(pallet_id or '').strip()
                if code_to_check:
                    try:
                        import json
                        from app.services.magazyn_dostawy.acceptance_service import AcceptanceService
                        cursor.execute("SELECT id, items FROM magazyn_dostawy WHERE status IN ('OCZEKUJE', 'IN_PROGRESS')")
                        pending_orders = cursor.fetchall()
                        for o in pending_orders:
                            items_data = json.loads(o.get('items') or '[]')
                            for item in items_data:
                                if not item.get('accepted') and not item.get('rejected'):
                                    it_nr = str(item.get('nr_palety') or item.get('sourcePalletNo') or '').strip().upper()
                                    it_id = str(item.get('id') or item.get('sourcePalletId') or '')
                                    if (it_nr and it_nr == code_to_check.upper()) or (it_id and it_id == code_to_check):
                                        ok_acc, msg_acc, _ = AcceptanceService.accept_item(
                                            o['id'],
                                            item['id'],
                                            new_location,
                                            worker_login
                                        )
                                        if ok_acc:
                                            return True, f"Przyjęto przesunięcie i umieszczono paletę na lokalizacji: {new_location}"
                                        else:
                                            return False, f"Błąd przyjęcia przesunięcia: {msg_acc}"
                    except Exception as ex_acc:
                        print(f"Błąd auto-przyjęcia dostawy w move_pallet: {ex_acc}")

                # Sprawdź również transfer OSIP
                try:
                    from app.services.osip_transfer_service import OsipTransferService
                    ok_osip, msg_osip = OsipTransferService.auto_receive_pallet_by_code(code_to_check, new_location, worker_login)
                    if ok_osip:
                        return True, f"Przyjęto transfer OSIP na lokalizację: {new_location}"
                except Exception as ex_osip:
                    pass

                return False, "Paleta nie znaleziona."
                
            old_loc = row.get('lokalizacja')
            qty = float(row.get(col_qty) or 0)
            if required_source_locations is not None and str(old_loc or '').strip().upper() not in required_source_locations:
                return False, 'Materiał nie znajduje się już na LP01.', None
            if expected_quantity is not None and abs(qty - expected_quantity) > 1e-6:
                return False, 'Stan rolki zmienił się. Odśwież dane przed zwrotem.', None
            if pallet_type == 'Opakowanie':
                cursor.execute(
                    "SELECT id FROM agro_plan_opakowania WHERE opakowanie_id=%s AND is_active=TRUE LIMIT 1 FOR UPDATE",
                    (row['id'],),
                )
                if cursor.fetchone():
                    return False, 'Najpierw rozlicz lub zwolnij rolkę w sekcji Folia zlecenia.', None
            nr_palety = row.get('nr_palety')
            from app.services.osip_transfer_service import OsipTransferService
            receiving_transfer = OsipTransferService.require_receiving(cursor, nr_palety, new_location, user_login=worker_login)
            actual_pallet_id = int(row['id'])
            mother_sscc = nr_palety
            
            # --- PRZYJĘCIE W LOCIE DLA PALETY W ZLECENIU PRZESUNIĘCIA LUB BLOKADA JAKOŚCIOWA ---
            from app.services.magazyn_dostawy.delivery_queries import DeliveryQueries
            in_transfer, trf_ref = DeliveryQueries.is_pallet_in_pending_transfer(pallet_id=actual_pallet_id, nr_palety=nr_palety)
            is_in_transfer_acceptance = bool(in_transfer)

            # Zwykła blokada jakościowa/ręczna (jeśli paleta NIE bierze udziału w otwartym zleceniu przesunięcia)
            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            if PalletLockManager.has_quality_or_manual_block(cursor, nr_palety):
                return False, 'Paleta posiada blokadę LAB lub ręczną.', None

            if row.get('is_blocked') and not is_in_transfer_acceptance:
                return False, f"BŁĄD: Paleta {nr_palety or actual_pallet_id} jest zablokowana ręcznie (blokada magazynowa) i nie może być przesuwana!"

            # SPRAWDZENIE CZY REGAŁ NIE JEST ZAJĘTY PRZEZ INNĄ PALETĘ
            if new_location and str(old_loc).strip().upper() != str(new_location).strip().upper():
                from app.utils.location_validator import check_rack_location_availability, validate_centrala_osip_move, validate_inter_warehouse_move
                
                # Blokada bezpośrednich przesunięć między Magazynem MS01 a MP01 / regałami (wymagany transfer)
                is_inter_valid, inter_err_msg = validate_inter_warehouse_move(
                    source_location=old_loc,
                    target_location=new_location,
                    pallet_id=actual_pallet_id,
                    nr_palety=nr_palety,
                    user_login=worker_login
                )
                if not is_inter_valid:
                    return False, inter_err_msg

                # Blokada bezpośrednich przesunięć Centrala <-> OSIP (wymagany transfer)
                is_trf_valid, trf_err_msg = validate_centrala_osip_move(
                    source_location=old_loc,
                    target_location=new_location,
                    pallet_id=actual_pallet_id,
                    nr_palety=nr_palety,
                    user_login=worker_login
                )
                if not is_trf_valid:
                    return False, trf_err_msg

                p_name_reloc = row.get('nazwa') or row.get('produkt')
                is_loc_available, loc_error_msg = check_rack_location_availability(
                    new_location,
                    current_nr_palety=nr_palety,
                    product_name=p_name_reloc, cursor=cursor
                )
                if not is_loc_available:
                    return False, loc_error_msg
            
            amount_to_move = float(amount_to_move) if amount_to_move is not None else qty
            
            if not math.isfinite(qty) or qty <= 0 or amount_to_move > qty or amount_to_move <= 0:
                return False, "Ilość do przeniesienia musi być większa od zera."
                
            from app.utils.pallet_id import is_valid_pallet_id, generate_pallet_id
            if receiving_transfer and abs(amount_to_move - qty) > 0.001:
                return False, 'Transfer trzeba przyjąć jako pełną paletę.', None
            is_split = amount_to_move < qty
            is_lp01_target = str(new_location).strip().upper() in ('LP01', 'MASZYNA')
            if (is_split or is_lp01_target) and pallet_type == 'Opakowanie':
                from app.repositories.packaging_subroll_repository import PackagingSubrollRepository
                reserved = sum(
                    int(item['ilosc_szt'])
                    for item in PackagingSubrollRepository.list_active_by_parent(cursor, int(row['id']), for_update=True)
                )
                if reserved > 0 and amount_to_move > qty - reserved:
                    loose_avail = max(0, int(round(qty - reserved)))
                    if loose_avail > 0:
                        return (
                            False,
                            f'Paleta-matka zawiera podrolki ROL (pula luzem: {loose_avail} szt). '
                            'Zeskanuj konkretną rolkę ROL albo wydaj maksymalnie ilość z puli luzem.',
                            None,
                        )
                    return (
                        False,
                        'Paleta-matka zawiera podrolki ROL (0 szt luzem). Zeskanuj konkretną rolkę ROL zamiast całej palety.',
                        None,
                    )
            if not is_split:
                # Cała paleta przenoszona
                cursor = conn.cursor()
                target_pallet_sscc = nr_palety
                if not target_pallet_sscc or re.match(r'^(SUR|OPK|DOD|PAL)-?\d{1,8}$', str(target_pallet_sscc), re.IGNORECASE):
                    target_pallet_sscc = generate_pallet_id(linia, pallet_type)
                    cursor.execute(f"UPDATE {table} SET nr_palety = %s, lokalizacja = %s WHERE id = %s", (target_pallet_sscc, new_location, actual_pallet_id))
                else:
                    cursor.execute(f"UPDATE {table} SET lokalizacja = %s WHERE id = %s", (new_location, actual_pallet_id))
                new_pallet_id = actual_pallet_id
                moved_qty = qty
            else:
                # Dzielenie palety (split)
                new_qty_old = qty - amount_to_move
                cursor = conn.cursor()
                cursor.execute(f"UPDATE {table} SET {col_qty} = %s WHERE id = %s", (new_qty_old, actual_pallet_id))
                
                # Utwórz nową paletę z odciętą ilością i nowym numerem SSCC
                insert_data = dict(row)
                del insert_data['id'] # Usuń ID, żeby wygenerowało nowe
                insert_data['lokalizacja'] = new_location
                insert_data[col_qty] = amount_to_move
                insert_data['is_blocked'] = 0
                insert_data['is_loaded'] = 0
                
                # Generujemy nowy unikalny numer SSCC
                new_sscc = generate_pallet_id(linia, pallet_type)
                insert_data['nr_palety'] = new_sscc
                target_pallet_sscc = new_sscc
                
                columns = ', '.join([f"`{k}`" for k in insert_data.keys()])
                placeholders = ', '.join(['%s'] * len(insert_data))
                values = list(insert_data.values())
                
                cursor.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", values)
                new_pallet_id = cursor.lastrowid
                moved_qty = amount_to_move
            
            # Zapisz ruch do historii
            table_ruch = get_table_name('magazyn_ruch', linia)
            mat_name = row.get('nazwa') or row.get('produkt') or ''
            is_lp01 = (str(new_location).strip().upper() == 'LP01')
            typ_ruchu_log = 'WYDANIE_NA_MASZYNE' if is_lp01 else 'PRZESUNIECIE'
            komentarz_lp01 = f"Wydanie materiału na maszynę LP01 z {old_loc or 'Brak'}" + (" (Podział)" if is_split else "")
            komentarz_ruch = komentarz_lp01 if is_lp01 else (f"Z {old_loc or 'Brak'} do {new_location}" + (" (Podział)" if is_split else ""))
            
            try:
                cursor.execute(f"""
                    INSERT INTO {table_ruch} 
                    (surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, lokalizacja, status, autor_login, autor_data, komentarz) 
                    VALUES (%s, %s, %s, %s, %s, %s, 'POTWIERDZONE', %s, %s, %s)
                """, (new_pallet_id, mat_name, typ_ruchu_log, moved_qty, moved_qty, new_location, worker_login, datetime.now(), komentarz_ruch))

                if not mother_sscc or re.match(r'^(SUR|OPK|DOD|PAL)-?\d{1,8}$', str(mother_sscc), re.IGNORECASE):
                    mother_sscc = generate_pallet_id(linia, pallet_type)
                    cursor.execute(f"UPDATE {table} SET nr_palety = %s WHERE id = %s", (mother_sscc, actual_pallet_id))
                now_dt = datetime.now()

                if is_split:
                    # Kopiowanie pełnej historii palety matki do nowo powstałej palety
                    cur_h = conn.cursor(dictionary=True)
                    cur_h.execute("""
                        SELECT linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu
                        FROM palety_historia
                        WHERE (paleta_id = %s OR (nr_palety IS NOT NULL AND nr_palety = %s))
                        ORDER BY data_ruchu ASC, id ASC
                    """, (actual_pallet_id, mother_sscc))
                    for h in cur_h.fetchall() or []:
                        cursor.execute("""
                            INSERT INTO palety_historia
                            (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """, (
                            new_pallet_id,
                            target_pallet_sscc,
                            h.get('linia') or linia,
                            h.get('typ_palety') or pallet_type.lower(),
                            h.get('akcja'),
                            h.get('lokalizacja_zrodlowa'),
                            h.get('lokalizacja_docelowa'),
                            h.get('komentarz'),
                            h.get('user_login'),
                            h.get('data_ruchu') or now_dt
                        ))

                    # Log podziału dla nowo utworzonej palety
                    cursor.execute("""
                        INSERT INTO palety_historia
                        (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        new_pallet_id,
                        target_pallet_sscc,
                        linia,
                        pallet_type.lower(),
                        typ_ruchu_log if is_lp01 else 'PODZIAL_PALETY',
                        old_loc,
                        new_location,
                        f"Utworzono z podziału palety matki {mother_sscc} (odcięto {amount_to_move}). " + (f"Wydano na maszynę LP01" if is_lp01 else f"Przeniesiono na {new_location}"),
                        worker_login,
                        now_dt
                    ))

                    # Log odjęcia ilości z palety matki
                    cursor.execute("""
                        INSERT INTO palety_historia
                        (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu)
                        VALUES (%s, %s, %s, %s, 'PODZIAL_ODJECIE', %s, %s, %s, %s, %s)
                    """, (
                        actual_pallet_id,
                        mother_sscc,
                        linia,
                        pallet_type.lower(),
                        old_loc,
                        old_loc,
                        f"Odcięto {amount_to_move} podczas podziału palety do nowej palety {target_pallet_sscc}" + (f" (Wydanie na maszynę LP01)" if is_lp01 else ""),
                        worker_login,
                        now_dt
                    ))
                else:
                    # Log to palety_historia dla palety przenoszonej w całości
                    cursor.execute("""
                        INSERT INTO palety_historia
                        (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        new_pallet_id,
                        target_pallet_sscc,
                        linia,
                        pallet_type.lower(),
                        typ_ruchu_log,
                        old_loc,
                        new_location,
                        komentarz_lp01 if is_lp01 else f"Przesunięcie z {old_loc or 'Brak'} do {new_location}",
                        worker_login
                    ))
            except Exception as e:
                print("Błąd zapisu ruchu:", e)
            from app.services.inwentaryzacja_service import InwentaryzacjaService
            InwentaryzacjaService.sync_pallet_relocation(
                cursor, actual_pallet_id, pallet_type, linia, old_loc, new_location,
                nr_palety, target_pallet_sscc, split=is_split,
            )

            # --- AUTO-AKCEPTACJA DOSTAWY ZEWNĘTRZNEJ ---
            # Jeśli przenoszona paleta wisiała w "Oczekujące na Przyjęcie", zdejmujemy ją stamtąd.
            if nr_palety and not is_split:
                from app.services.magazyn_dostawy.acceptance_service import AcceptanceService
                AcceptanceService.confirm_moved_pallet(conn.cursor(dictionary=True), conn, nr_palety, new_location, worker_login)

            try:
                from app.services.osip_transfer_service import OsipTransferService
                code_to_check = nr_palety or str(new_pallet_id)
                if not is_split:
                    OsipTransferService.auto_receive_pallet_by_code(code_to_check, new_location, worker_login, external_conn=conn)
            except Exception as osip_e:
                raise RuntimeError("Błąd potwierdzenia transferu OSIP") from osip_e

            # --- AUTO-KOMPLETACJA PRZY PRZESUNIĘCIU NA MP01 LUB PRODUKCJĘ ---
            from app.utils.location_validator import is_production_tank_code
            if not is_split and (new_location == 'MP01' or is_production_tank_code(new_location)):
                from app.repositories.picking_repository import PickingRepository
                PickingRepository.auto_complete_pallet_if_pending(
                    pallet_id=actual_pallet_id, nr_palety=target_pallet_sscc or nr_palety,
                    user_login=worker_login, external_conn=conn)
            
            split_info = {
                'is_split': bool(is_split),
                'new_sscc': target_pallet_sscc if is_split else None,
                'new_pallet_id': new_pallet_id,
                'mother_sscc': mother_sscc,
                'mother_pallet_id': actual_pallet_id,
                'moved_qty': moved_qty,
                'remaining_qty': (qty - amount_to_move) if is_split else qty,
                'new_location': new_location,
                'pallet_type': pallet_type,
            }

            conn.commit()
            if is_in_transfer_acceptance:
                return True, f"✅ Przyjęto w zleceniu {trf_ref} na regał: {new_location}", split_info
            if is_lp01:
                return True, f"✅ Pomyślnie wydano materiał na maszynę LP01 ({moved_qty} szt/kg).", split_info
            if is_split:
                return True, f"✅ Pomyślnie odcięto {moved_qty} kg na nową paletę {target_pallet_sscc} (lokalizacja: {new_location}). Pozostało na matce: {qty - amount_to_move} kg.", split_info
            return True, "Pomyślnie przeniesiono.", split_info
        except Exception as e:
            if conn: conn.rollback()
            print(f"Error in move_pallet: {e}")
            return False, f"Błąd: {str(e)}", None
        finally:
            if conn: conn.close()
            
    @staticmethod
    def toggle_block(pallet_id, pallet_type, worker_login, linia='PSD', sscc=None, reason=None):
        """Przełącza status blokady palety."""
        from app.services.warehouse_v2.pallet_status_service import PalletStatusService
        return PalletStatusService.toggle_block(pallet_id, pallet_type, worker_login, linia=linia, sscc=sscc, reason=reason)

    @staticmethod
    def dispatch_pallet(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Wydaje paletę (przesuwa do archiwum z lokalizacją EXPEDITION)."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
                col_qty = 'stan_magazynowy'
            else:
                table = get_table_name('magazyn_palety', linia)
                col_qty = 'waga_netto'

            # 1. Pobierz dane
            cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (pallet_id,))
            p = cursor.fetchone()
            if not p:
                return False, "Paleta nie znaleziona."
            
            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            from app.utils.location_validator import is_osip_location
            if str(linia).upper() == 'OSIP' and not is_osip_location(p.get('lokalizacja')):
                return False, 'Paleta nie znajduje się w magazynie OSIP.'
            if str(linia).upper() != 'OSIP' and is_osip_location(p.get('lokalizacja')):
                return False, 'Wydaj paletę z panelu magazynu OSIP.'
            if not math.isfinite(float(p.get(col_qty) or 0)) or float(p.get(col_qty) or 0) <= 0 or 'OCZEK' in str(p.get('lokalizacja') or '').upper() or 'TRANZYCIE' in str(p.get('lokalizacja') or '').upper():
                return False, 'Paleta jest zużyta albo oczekuje na odbiór.'
            if PalletLockManager.has_protected_block(cursor, p.get('nr_palety')):
                return False, 'Paleta jest zablokowana albo zarezerwowana w otwartym dokumencie.'
            if p.get('is_blocked'):
                return False, "NIE MOŻNA WYDAĆ ZABLOKOWANEJ PALETY!"
            
            # 2. Wstaw do archiwum z nową lokalizacją
            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                require_no_history(cursor,pallet_id)
            cursor.execute("""
                INSERT INTO magazyn_archiwum (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii, waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (p['id'], p.get('nr_palety'), p.get('nazwa') or p.get('produkt'), pallet_type, p.get('linia', linia), p.get('nr_partii'), p[col_qty], 'EXPEDITION', worker_login, f"Wydanie z {p.get('lokalizacja')}"))

            # 3. Usuń z aktywnego
            cursor.execute(f"DELETE FROM {table} WHERE id = %s", (pallet_id,))
            
            # Zapisz ruch do historii
            try:
                cursor.execute(
                    "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login) VALUES (%s, %s, %s, %s, 'WYDANIE', %s, 'EXPEDITION', %s, %s)",
                    (pallet_id, p.get('nr_palety'), linia, pallet_type.lower(), p.get('lokalizacja'), f"Wydanie palety z {p.get('lokalizacja')}", worker_login)
                )
            except Exception:
                raise

            conn.commit()
            return True, "Paleta została wydana i zarchiwizowana."
        except Exception as error:
            conn.rollback()
            return False, f'Nie udało się wydać palety: {error}'
        finally:
            conn.close()

    @staticmethod
    def archive_pallet(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Archiwizuje paletę (przenosi do magazyn_archiwum i usuwa z aktywnego)."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
                col_qty = 'stan_magazynowy'
            else:
                table = get_table_name('magazyn_palety', linia)
                col_qty = 'waga_netto'

            # 1. Pobierz dane do archiwum
            cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (pallet_id,))
            p = cursor.fetchone()
            if not p:
                return False, "Paleta nie znaleziona."
            from app.core.shared_inventory_permissions import can_archive_stock
            if has_request_context() and not can_archive_stock(p):
                return False, 'Archiwizacja materiału na magazynie wymaga roli admin, masteradmin, zarzad lub lider.'

            if p.get('is_blocked'):
                return False, "NIE MOŻNA ZARCHIWIZOWAĆ ZABLOKOWANEJ PALETY!"

            from app.services.magazyn_dostawy.delivery_queries import DeliveryQueries
            in_trf, trf_ref = DeliveryQueries.is_pallet_in_pending_transfer(pallet_id=pallet_id, nr_palety=p.get('nr_palety'))
            if in_trf:
                return False, f"BŁĄD: Paleta {p.get('nr_palety') or pallet_id} znajduje się na otwartej liście przesunięć #{trf_ref}. Archiwizacja niemożliwa!"

            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                require_no_history(cursor,pallet_id)
            # 2. Wstaw do archiwum
            cursor.execute("""
                INSERT INTO magazyn_archiwum (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii, waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (p['id'], p.get('nr_palety'), p.get('nazwa') or p.get('produkt'), pallet_type, p.get('linia', linia), p.get('nr_partii'), p[col_qty], p.get('lokalizacja'), worker_login, "Ręczna archiwizacja z dashboardu"))

            # 3. Usuń z aktywnego
            cursor.execute(f"DELETE FROM {table} WHERE id = %s", (pallet_id,))
            
            # Log to palety_historia
            try:
                cursor.execute(
                    "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login) VALUES (%s, %s, %s, %s, 'ARCHIWIZACJA', %s, %s)",
                    (pallet_id, p.get('nr_palety'), linia, pallet_type.lower(), "Archiwizacja palety (przeniesienie do archiwum)", worker_login)
                )
            except Exception as e:
                print("Błąd zapisu historii:", e)

            conn.commit()
            return True, "Paleta została przeniesiona do archiwum."
        finally:
            conn.close()

    @staticmethod
    def rename_pallet(pallet_id, pallet_type, new_name, worker_login, linia='PSD'):
        """Zmienia nazwę produktu na palecie."""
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

            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                cursor.execute(f'SELECT id FROM {table} WHERE id=%s FOR UPDATE',(pallet_id,))
                require_no_history(cursor,pallet_id)
            cursor.execute(f"UPDATE {table} SET nazwa = %s WHERE id = %s", (new_name, pallet_id))
            conn.commit()
            return True, "Nazwa zaktualizowana."
        finally:
            conn.close()

    @staticmethod
    def update_weight(pallet_id, pallet_type, new_weight, worker_login, linia='PSD', sscc=None):
        """Aktualizuje wagę/ilość na palecie. Jeśli 0, archiwizuje."""
        from app.services.warehouse_v2.pallet_modification_service import PalletModificationService
        return PalletModificationService.update_weight(pallet_id, pallet_type, new_weight, worker_login, linia=linia, sscc=sscc)

    @staticmethod
    def return_pallet_to_raw(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Zwraca paletę wyrobów gotowych (np. z czyszczenia) jako Surowiec."""
        if pallet_type != 'Wyrób Gotowy':
            return False, "Tylko wyroby gotowe można zwrócić jako surowiec."
            
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_pal = get_table_name('magazyn_palety', linia)
            table_sur = get_table_name('magazyn_surowce', linia)
            
            # 1. Pobierz dane palety
            cursor.execute(f"SELECT nazwa_produktu, waga_netto, numer_palety FROM {table_pal} WHERE id = %s", (pallet_id,))
            pal = cursor.fetchone()
            if not pal:
                return False, "Paleta nie znaleziona."
                
            nazwa = pal['nazwa_produktu']
            waga = pal['waga_netto']
            nr_pal = pal['numer_palety']
            
            # 2. Wyzeruj wagę w wyrobach gotowych (archiwizacja)
            cursor.execute(f"UPDATE {table_pal} SET waga_netto = 0 WHERE id = %s", (pallet_id,))
            
            # 3. Dodaj jako surowiec (lokalizacja OSIP dla zwrotów)
            lokalizacja = 'OSIP' 
            
            cursor.execute(f"""
                INSERT INTO {table_sur} (nazwa, stan_magazynowy, lokalizacja) 
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE stan_magazynowy = stan_magazynowy + VALUES(stan_magazynowy)
            """, (nazwa, waga, lokalizacja))
            
            # 4. Log ruchu
            table_ruch = get_table_name('magazyn_ruch', linia)
            try:
                cursor.execute(f"""
                    INSERT INTO {table_ruch} 
                    (typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, komentarz) 
                    VALUES ('ZWROT_Z_CZYSZCZENIA', %s, %s, 'POTWIERDZONE', %s, %s, %s)
                """, (waga, waga, worker_login, datetime.now(), f"Zwrot palety {nr_pal} ({nazwa}) jako surowiec do {lokalizacja}"))
            except Exception as e:
                print("Błąd zapisu ruchu:", e)

            conn.commit()
            return True, f"Paleta zwrócona jako surowiec do {lokalizacja}."
        except Exception as e:
            return False, str(e)
        finally:
            conn.close()

    @staticmethod
    def update_packaging_type(pallet_id, pallet_type, new_packaging_type, worker_login, linia='PSD'):
        """Aktualizuje rodzaj opakowania na palecie (np. Big Bag (1000kg), Worek (25kg), Karton)."""
        if not new_packaging_type:
            return False, "Nie podano rodzaju opakowania."

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
            else:
                table = get_table_name('magazyn_palety', linia)

            cursor.execute(f"SELECT id, nr_palety, typ_opakowania FROM {table} WHERE id = %s", (pallet_id,))
            row = cursor.fetchone()
            if not row:
                return False, f"Błąd: Paleta o ID {pallet_id} nie istnieje."

            old_pkg = row.get('typ_opakowania') or 'brak'
            cursor.execute(f"UPDATE {table} SET typ_opakowania = %s WHERE id = %s", (new_packaging_type, pallet_id))

            # Audit history log
            try:
                cursor.execute(
                    "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login) VALUES (%s, %s, %s, %s, 'ZMIANA_OPAKOWANIA', %s, %s)",
                    (pallet_id, row.get('nr_palety'), linia, pallet_type.lower(), f"Zmiana opakowania: {old_pkg} -> {new_packaging_type}", worker_login)
                )
            except Exception as e:
                print(f"Błąd logowania historii zmiany opakowania: {e}")

            conn.commit()
            return True, "Rodzaj opakowania został pomyślnie zaktualizowany."
        except Exception as e:
            if conn: conn.rollback()
            return False, f"Błąd bazy danych: {str(e)}"
        finally:
            conn.close()

    @staticmethod
    def restore_pallet_from_archive(archive_id: int = None, nr_palety: str = None, new_weight: float = None, new_location: str = None, user_login: str = 'admin') -> tuple[bool, str, dict]:
        """Przywraca paletę z tabeli magazyn_archiwum z powrotem do aktywnego magazynu."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            # 1. Pobierz rekord z archiwum
            if archive_id:
                cursor.execute("SELECT * FROM magazyn_archiwum WHERE id = %s FOR UPDATE", (archive_id,))
            elif nr_palety:
                cursor.execute("SELECT * FROM magazyn_archiwum WHERE UPPER(TRIM(nr_palety)) = %s ORDER BY id DESC LIMIT 1 FOR UPDATE", (nr_palety.strip().upper(),))
            else:
                return False, "Nie podano identyfikatora ani numeru palety do przywrócenia.", {}
                
            arc_row = cursor.fetchone()
            if not arc_row:
                return False, "Nie znaleziono palety w archiwum (być może została już przywrócona).", {}
                
            actual_archive_id = arc_row['id']
            pallet_nr = str(arc_row.get('nr_palety') or '').strip().upper()
            pallet_name = arc_row.get('nazwa') or 'Surowiec'
            typ_palety = (arc_row.get('typ_palety') or 'surowiec').strip().casefold().replace('wyrób gotowy', 'wyrob_gotowy').replace('wyrob gotowy', 'wyrob_gotowy')
            linia = (arc_row.get('linia') or 'PSD').upper()
            nr_partii = arc_row.get('nr_partii') or ''
            
            loc = (new_location or arc_row.get('lokalizacja_ostatnia') or 'MP01').strip().upper()
            weight = float(new_weight if new_weight is not None else (arc_row.get('waga_ostatnia') or 0.0))
            if not math.isfinite(weight) or weight <= 0:
                raise ValueError('Przywrócenie wymaga dodatniej, skończonej ilości.')
            if typ_palety not in {'surowiec', 'opakowanie', 'dodatek', 'wyrob_gotowy'}:
                raise ValueError('Nieznany typ palety archiwalnej.')
            from app.utils.pallet_receipt_rules import ensure_unique_stock_code, validate_pallet_dates
            from app.utils.location_validator import validate_registered_warehouse_location, check_rack_location_availability
            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            ensure_unique_stock_code(cursor, pallet_nr, active_only=False)
            valid, error = validate_registered_warehouse_location(cursor, loc)
            if not valid:
                raise ValueError(error)
            valid, error = check_rack_location_availability(loc, product_name=pallet_name, cursor=cursor)
            if not valid:
                raise ValueError(error)
            if PalletLockManager.has_protected_block(cursor, pallet_nr):
                raise ValueError('Paleta jest zablokowana lub zarezerwowana. Najpierw wyjaśnij jej blokadę.')
            if has_request_context() and typ_palety == 'surowiec':
                from app.core.shared_raw_stock_permissions import shared_raw_stock_allowed
                from flask import request
                context_line = (request.get_json(silent=True) or {}).get('linia') or 'AGRO'
                if not shared_raw_stock_allowed({'lokalizacja': loc}, context_line, write=True):
                    raise ValueError('Brak uprawnień do docelowego magazynu.')
                
            # 2. Ustal docelową tabelę i kolumny
            if typ_palety == 'surowiec':
                table = get_table_name('magazyn_surowce', linia)
                col_amount = 'stan_magazynowy'
                col_name = 'nazwa'
            elif typ_palety == 'opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
                col_amount = 'stan_magazynowy'
                col_name = 'nazwa'
            elif typ_palety == 'dodatek':
                table = 'magazyn_dodatki'
                col_amount = 'stan_magazynowy'
                col_name = 'nazwa'
            else:
                table = get_table_name('magazyn_palety', linia)
                col_amount = 'waga_netto'
                col_name = 'produkt'
                
            # 4. Pobierz ewentualne metadane (daty, opakowanie)
            dt_prod = None
            dt_przyd = None
            typ_opk = ''
            if pallet_nr:
                try:
                    cursor.execute("SELECT data_produkcji, data_przydatnosci, typ_opakowania FROM magazyn_inwentaryzacja_wpisy WHERE nr_palety = %s ORDER BY id DESC LIMIT 1", (pallet_nr,))
                    meta_row = cursor.fetchone()
                    if meta_row:
                        dt_prod = meta_row.get('data_produkcji')
                        dt_przyd = meta_row.get('data_przydatnosci')
                        typ_opk = meta_row.get('typ_opakowania') or ''
                except Exception:
                    pass

            dt_prod, dt_przyd = validate_pallet_dates(dt_prod, dt_przyd)

            # Keep restored metadata; the raw register has no production-line owner.
            restored_values = {
                'nr_palety': pallet_nr, col_name: pallet_name, col_amount: weight,
                'lokalizacja': loc, 'nr_partii': nr_partii,
                'data_produkcji': dt_prod, 'data_przydatnosci': dt_przyd,
            }
            if typ_palety != 'surowiec':
                restored_values['linia'] = linia
            if typ_palety != 'wyrob_gotowy':
                restored_values['typ_opakowania'] = typ_opk
            cursor.execute(f"INSERT INTO {table} ({','.join(restored_values)}) "
                           f"VALUES ({','.join(['%s'] * len(restored_values))})", tuple(restored_values.values()))

            new_id = cursor.lastrowid
            
            # 6. Rejestracja w palety_historia
            cursor.execute("""
                INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_docelowa, komentarz, user_login)
                VALUES (%s, %s, %s, %s, 'PRZYWROCENIE_Z_ZUZYCIA', %s, %s, %s)
            """, (new_id, pallet_nr, linia, typ_palety, loc, f'Przywrócono z zużycia/archiwum przez {user_login}. Waga: {weight} kg, lokalizacja: {loc}. Partia: {nr_partii}', user_login))
            
            # 7. Usunięcie z magazyn_archiwum
            cursor.execute("DELETE FROM magazyn_archiwum WHERE id = %s", (actual_archive_id,))
            
            conn.commit()
            
            restored_info = {
                'id': new_id,
                'nr_palety': pallet_nr,
                'nazwa': pallet_name,
                'waga': weight,
                'lokalizacja': loc,
                'typ_palety': typ_palety,
                'linia': None if typ_palety == 'surowiec' else linia,
                'nr_partii': nr_partii
            }
            return True, f"Paleta {pallet_nr or pallet_name} została pomyślnie przywrócona na lokalizację {loc} z wagą {weight} kg.", restored_info
        except Exception as e:
            if conn: conn.rollback()
            return False, f"Błąd bazy danych podczas przywracania palety: {str(e)}", {}
        finally:
            conn.close()


