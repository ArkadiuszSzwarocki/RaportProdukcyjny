# cspell:words TIMESTAMPDIFF zerowanieLicznikow agroPakowaczka
import glob
import logging
import os
from flask import current_app, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from app.core.hall_roles import worker_role
from app.core.audit import audit_log
from app.db import get_db_connection, get_table_name
from app.decorators import login_required
from app.repositories.production_repository import log_plan_history
from app.services.zasyp_etapy_service import ZasypEtapyService
from werkzeug.security import check_password_hash
from app.services.mqtt_service import get_latest_data

def register_production_order_routes(production_bp, bezpieczny_powrot):

    def _is_truthy(value):
        return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}

    @production_bp.route('/api/opakowania/folie', methods=['GET'])
    @login_required
    def api_get_folie():
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT MIN(id) as id, nazwa, SUM(stan_magazynowy) as stan_magazynowy FROM magazyn_opakowania WHERE stan_magazynowy > 0 GROUP BY nazwa ORDER BY nazwa")
            return jsonify(cursor.fetchall())
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            conn.close()

    @production_bp.route('/start_zlecenie/<int:id>', methods=['POST'], strict_slashes=False)
    @login_required
    def start_zlecenie(id):
        """Rozpocznij wykonywanie zlecenia (zmiana statusu na 'w toku')

        Workowanie może startować niezależnie - Zasyp to przygotowanie wsadu,
        Workowanie workuje z bufora. Jeśli na Zasyp jest inne zlecenie - pokaż info.
        """
        conn = get_db_connection()
        machine_release=None
        try:
            role_lc = str(session.get('rola') or '').strip().lower()
            override_start_rule = request.form.get('override_start_rule') == '1'
            if override_start_rule and role_lc != 'masteradmin':
                return jsonify(success=False, message='Pominięcie blokady jest dostępne tylko dla MasterAdmina.'), 403
            if role_lc in ['laborant', 'laboratorium']:
                flash('❌ Brak uprawnień: laborant nie może uruchamiać zleceń.', 'warning')
                return redirect(bezpieczny_powrot())

            linia_input = request.args.get('linia') or request.form.get('linia') or session.get('selected_hall_view') or 'PSD'
            linia = str(linia_input).upper()
            table_plan = get_table_name('plan_produkcji', linia)
            cursor = conn.cursor()
            opakowanie_id = None
            etykieta_id = None
            db_nr_partii = None
            typ_opakowania = ''
            if linia == 'AGRO':
                cursor.execute(
                    f"SELECT produkt, tonaz, sekcja, data_planu, typ_produkcji, status, COALESCE(tonaz_rzeczywisty, 0), opakowanie_id, etykieta_id, nr_partii, COALESCE(typ_opakowania, '') FROM {table_plan} WHERE id=%s",
                    (id,),
                )
            else:
                cursor.execute(
                    f"SELECT produkt, tonaz, sekcja, data_planu, typ_produkcji, status, COALESCE(tonaz_rzeczywisty, 0) FROM {table_plan} WHERE id=%s",
                    (id,),
                )
            z = cursor.fetchone()

            warning_info = None

            if z:
                if linia == 'AGRO':
                    produkt = z[0]
                    tonaz = z[1]
                    sekcja = z[2]
                    data_planu = z[3]
                    typ = z[4]
                    status_obecny = z[5]
                    tonaz_rzeczywisty_zasyp = z[6]
                    opakowanie_id = z[7] if len(z) > 7 else None
                    etykieta_id = z[8] if len(z) > 8 else None
                    db_nr_partii = z[9] if len(z) > 9 else None
                    typ_opakowania = z[10] if len(z) > 10 else ''
                else:
                    produkt, tonaz, sekcja, data_planu, typ, status_obecny, tonaz_rzeczywisty_zasyp = z[:7]
                    typ_opakowania = ''

                from app.services.planning.status import COMPLETED_ORDER_RESTORE_ROLES, COMPLETED_ORDER_STATUSES
                if status_obecny in COMPLETED_ORDER_STATUSES and role_lc not in COMPLETED_ORDER_RESTORE_ROLES:
                    return jsonify(success=False, message='Brak uprawnień do przywrócenia zakończonego zlecenia.'), 403

                is_czyszczenie = (sekcja == 'Czyszczenie') or (produkt and 'czyszczenie' in produkt.lower())
                if override_start_rule and sekcja not in ('Zasyp', 'Workowanie'):
                    return jsonify(success=False, message='Pominięcie blokady jest dostępne na Zasypie i Workowaniu.'), 400
                from app.services.planning.start_guard import guard_section_start
                blocked = guard_section_start(cursor, table_plan, id, sekcja, override=override_start_rule)
                if blocked:
                    flash(blocked, 'error')
                    return redirect(bezpieczny_powrot())
                is_big_bag = (
                    str(typ_opakowania or '').strip().lower() in ('bigbag', 'big_bag', 'big-bag', 'big bag') or
                    str(typ or '').strip().lower() in ('bigbag', 'big_bag', 'big-bag', 'big bag') or
                    'big bag' in str(produkt or '').lower() or
                    'bigbag' in str(produkt or '').lower()
                )

                if is_czyszczenie:
                    skan_sscc = str(request.form.get('skan_sscc') or '').strip()
                    if sekcja in ('Zasyp', 'Czyszczenie') and status_obecny != 'w toku' and not skan_sscc:
                        # Resuming an identified pallet must not consume it a second time.
                        saved_sscc = None
                        if status_obecny in ('zawieszone', 'wstrzymane'):
                            cursor.execute(f"SELECT skan_sscc FROM {table_plan} WHERE id=%s", (id,))
                            saved_row = cursor.fetchone()
                            saved_sscc = saved_row[0] if saved_row else None
                        if not str(saved_sscc or '').strip():
                            flash('❌ Start zablokowany: zeskanuj lub wpisz SSCC palety do czyszczenia. Pominięcie kolejki nie pomija tego wymagania.', 'error')
                            return redirect(bezpieczny_powrot())

                    typ_pakowania = request.form.get('typ_pakowania')
                    if typ_pakowania == 'Worki':
                        nowe_opakowanie_id = request.form.get('opakowanie_id')
                        if nowe_opakowanie_id:
                            cursor.execute(f"UPDATE {table_plan} SET opakowanie_id=%s WHERE id=%s", (nowe_opakowanie_id, id))
                            opakowanie_id = nowe_opakowanie_id
                        elif not opakowanie_id:
                            flash('❌ Start zablokowany: dla Czyszczenia w workach musisz wybrać rolkę folii.', 'error')
                            return redirect(bezpieczny_powrot())

                    skan_sscc_waga = request.form.get('skan_sscc_waga')
                    if skan_sscc and skan_sscc.strip():
                        sscc_clean = skan_sscc.strip()
                        waga_val = None
                        if skan_sscc_waga:
                            try:
                                waga_val = float(str(skan_sscc_waga).replace(',', '.').strip())
                            except (ValueError, TypeError):
                                waga_val = None

                        if waga_val is not None and waga_val > 0:
                            cursor.execute(
                                f"UPDATE {table_plan} SET skan_sscc=%s, tonaz_rzeczywisty=%s WHERE id=%s",
                                (sscc_clean, waga_val, id)
                            )
                            current_app.logger.info(
                                'Ustawiono skan_sscc %s oraz tonaz_rzeczywisty %s dla zlecenia %s',
                                sscc_clean, waga_val, id
                            )

                            # Automatyczne odliczenie kg z palety w magazynie
                            try:
                                from app.services.production_consumption_service import ProductionConsumptionService
                                pallet_info = ProductionConsumptionService.lookup_pallet_for_consumption(sscc_clean, preferred_line=linia)
                                worker_login = session.get('login') or session.get('username') or session.get('user') or 'produkcja'

                                if pallet_info:
                                    p_id = pallet_info['id']
                                    p_type = pallet_info.get('type')
                                    p_linia = pallet_info.get('linia') or linia
                                    p_name = pallet_info.get('productName') or 'Surowiec'
                                    p_loc = pallet_info.get('location') or ''
                                    p_amount = float(pallet_info.get('amount') or 0.0)
                                    new_amount = max(0.0, round(p_amount - waga_val, 2))

                                    if p_type == 'Surowiec':
                                        cursor.execute("UPDATE magazyn_surowce SET stan_magazynowy = %s WHERE id = %s", (new_amount, p_id))
                                        
                                        cursor.execute(
                                            """INSERT INTO magazyn_ruch 
                                            (surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, potwierdzil_login, potwierdzil_data, plan_id, komentarz, lokalizacja)
                                            VALUES (%s, %s, 'PRODUKCJA', %s, %s, 'POTWIERDZONE', %s, NOW(), %s, NOW(), %s, %s, %s)""",
                                            (p_id, p_name, -waga_val, new_amount, worker_login, worker_login, id, f"Zużycie na czyszczenie (zlecenie #{id})", p_loc)
                                        )

                                        cursor.execute(
                                            """INSERT INTO palety_historia 
                                            (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login)
                                            VALUES (%s, %s, %s, 'surowiec', 'ROZLICZENIE_CZYSZCZENIA', %s, %s, %s, %s)""",
                                            (p_id, sscc_clean, p_linia, p_loc, p_loc, f"Pobrano {waga_val} kg na czyszczenie w zleceniu #{id}. Na palecie pozostaje {new_amount} kg.", worker_login)
                                        )
                                        flash(f"✅ Pobrano {waga_val} kg z palety {sscc_clean} ({p_name}). Na stanie magazynowym pozostało: {new_amount} kg.", "info")

                                    elif p_type in ('Wyrób gotowy', 'Paleta'):
                                        t_pal = get_table_name('magazyn_palety', p_linia)
                                        cursor.execute(f"UPDATE {t_pal} SET waga_netto = %s WHERE id = %s", (new_amount, p_id))

                                        cursor.execute(
                                            """INSERT INTO palety_historia 
                                            (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login)
                                            VALUES (%s, %s, %s, 'wyrób gotowy', 'ROZLICZENIE_CZYSZCZENIA', %s, %s, %s, %s)""",
                                            (p_id, sscc_clean, p_linia, p_loc, p_loc, f"Pobrano {waga_val} kg na czyszczenie w zleceniu #{id}. Na palecie pozostaje {new_amount} kg.", worker_login)
                                        )
                                        flash(f"✅ Pobrano {waga_val} kg z palety {sscc_clean}. Na stanie magazynowym pozostało: {new_amount} kg.", "info")
                                    else:
                                        current_app.logger.warning("Nieobsługiwany typ palety do rozliczenia czyszczenia: %s", p_type)
                                else:
                                    # Fallback bezpośrednio w magazyn_surowce
                                    cursor.execute("SELECT id, nazwa, stan_magazynowy, lokalizacja FROM magazyn_surowce WHERE nr_palety = %s LIMIT 1", (sscc_clean,))
                                    s_row = cursor.fetchone()
                                    if s_row:
                                        s_id, s_nazwa, s_stan, s_loc = s_row
                                        new_amount = max(0.0, round(float(s_stan or 0.0) - waga_val, 2))
                                        cursor.execute("UPDATE magazyn_surowce SET stan_magazynowy = %s WHERE id = %s", (new_amount, s_id))

                                        cursor.execute(
                                            """INSERT INTO magazyn_ruch 
                                            (surowiec_id, surowiec_nazwa, typ_ruchu, ilosc, ilosc_po, status, autor_login, autor_data, potwierdzil_login, potwierdzil_data, plan_id, komentarz, lokalizacja)
                                            VALUES (%s, %s, 'PRODUKCJA', %s, %s, 'POTWIERDZONE', %s, NOW(), %s, NOW(), %s, %s, %s)""",
                                            (s_id, s_nazwa, -waga_val, new_amount, worker_login, worker_login, id, f"Zużycie na czyszczenie (zlecenie #{id})", s_loc)
                                        )

                                        cursor.execute(
                                            """INSERT INTO palety_historia 
                                            (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login)
                                            VALUES (%s, %s, %s, 'surowiec', 'ROZLICZENIE_CZYSZCZENIA', %s, %s, %s, %s)""",
                                            (s_id, sscc_clean, linia, s_loc, s_loc, f"Pobrano {waga_val} kg na czyszczenie w zleceniu #{id}. Na palecie pozostaje {new_amount} kg.", worker_login)
                                        )
                                        flash(f"✅ Pobrano {waga_val} kg z palety {sscc_clean} ({s_nazwa}). Na stanie magazynowym pozostało: {new_amount} kg.", "info")
                                    else:
                                        flash(f"⚠️ Zapisano kod SSCC {sscc_clean}, lecz nie odnaleziono palety w magazynie do odliczenia wagi.", "warning")
                            except Exception as ex_deduct:
                                current_app.logger.error("Błąd podczas rozliczania palety do czyszczenia: %s", ex_deduct, exc_info=True)
                        else:
                            cursor.execute(f"UPDATE {table_plan} SET skan_sscc=%s WHERE id=%s", (sscc_clean, id))
                            current_app.logger.info('Ustawiono skan_sscc %s dla zlecenia %s (bez podania wagi)', sscc_clean, id)

                if sekcja in ('Workowanie', 'Czyszczenie'):
                    cursor.execute(
                        f"SELECT id, produkt FROM {table_plan} "
                        "WHERE sekcja='Zasyp' AND status='w toku' AND DATE(data_planu)=%s LIMIT 1",
                        (data_planu,),
                    )
                    active_on_zasyp = cursor.fetchone()

                    if active_on_zasyp and active_on_zasyp[0] != id:
                        warning_info = {
                            'message': f"Na Zasyp trwa zlecenie: {active_on_zasyp[1]}",
                            'zasyp_order_id': active_on_zasyp[0],
                            'zasyp_order_name': active_on_zasyp[1],
                        }

                if sekcja in ('Workowanie', 'Czyszczenie'):
                    from app.services.workowanie_validation_service import WorkowanieValidationService
                    
                    is_valid, error_msg = WorkowanieValidationService.validate_start(
                        plan_id=id, linia=linia, sekcja=sekcja, produkt=produkt, data_planu=data_planu, role_lc=role_lc
                    )
                    if not is_valid:
                        flash(error_msg, 'error')
                        return redirect(bezpieczny_powrot())

                if status_obecny != 'w toku':
                    quality_login_used = None
                    quality_role_used = None

                    if sekcja == 'Workowanie' and linia == 'AGRO' and not is_czyszczenie and not is_big_bag and status_obecny not in ('zawieszone', 'wstrzymane'):
                        nr_partii_candidate = (request.form.get('nr_partii') or request.args.get('nr_partii') or db_nr_partii or '').strip()
                        if not opakowanie_id or (not etykieta_id and not nr_partii_candidate):
                            flash('❌ Start zablokowany: w planie AGRO musi być ustawiona folia oraz etykieta (lub plan bez etykiety z podanym nr partii).', 'error')
                            return redirect(bezpieczny_powrot())

                        if status_obecny == 'zaplanowane':
                            if not _is_truthy(request.form.get('start_checklist_confirmed')):
                                flash('❌ Start zablokowany: operator musi potwierdzić checklistę folii i etykiety.', 'error')
                                return redirect(bezpieczny_powrot())

                        current_app.logger.info(
                            '[START-CHECKLIST] plan_id=%s operator=%s opakowanie_id=%s etykieta_id=%s',
                            id,
                            session.get('login'),
                            opakowanie_id,
                            etykieta_id,
                        )

                    # Capture machine counter for AGRO Workowanie
                    start_counter = 0
                    start_pallet_counter = 0
                    nr_partii_cleaned = None
                    if sekcja == 'Workowanie' and linia in ('AGRO', 'PSD'):
                        # Validate batch number (required for Workowanie)
                        nr_partii_post = request.form.get('nr_partii') or request.args.get('nr_partii')
                        if not is_czyszczenie and not (nr_partii_post and nr_partii_post.strip()):
                            if db_nr_partii and str(db_nr_partii).strip():
                                nr_partii_post = str(db_nr_partii).strip()
                            else:
                                flash('❌ Start zablokowany: Nr Partii jest obowiązkowy.', 'error')
                                return redirect(bezpieczny_powrot())
                        nr_partii_cleaned = nr_partii_post.strip() if nr_partii_post else 'CZYSZCZENIE'
                        
                        if linia == 'AGRO':
                            try:
                                from app.services.folio.counter_snapshot import require_global_counter
                                latest_d = get_latest_data()
                                start_counter = require_global_counter(latest_d)
                                start_pallet_counter = latest_d.get('pallet_counter', 0)
                            except (ValueError, TypeError) as counter_error:
                                flash(f'Start / wznowienie zablokowane: {counter_error}', 'error')
                                return redirect(bezpieczny_powrot())

                    # Ensure only one active plan per section in this hall
                    if sekcja == 'Workowanie' and linia == 'AGRO':
                        from app.services.folio.machine_guard import acquire_machine,release_machine,require_single_consuming_order
                        acquire_machine(conn)
                        machine_release=release_machine
                        require_single_consuming_order(cursor,id)
                    if not override_start_rule:
                        cursor.execute(f"UPDATE {table_plan} SET status='zaplanowane', real_stop=NULL WHERE sekcja=%s AND status='w toku'", (sekcja,))
                    if sekcja == 'Workowanie' and linia == 'AGRO':
                        operator_login = str(session.get('login') or '').strip()
                        cursor.execute(
                            f"""
                            UPDATE {table_plan}
                            SET status='w toku',
                                start_machine_counter=CASE WHEN real_start IS NULL THEN %s ELSE start_machine_counter END,
                                real_start=COALESCE(real_start, NOW()),
                                real_stop=NULL,
                                ostatnie_wznowienie=NOW(),
                                start_pallet_counter=COALESCE(NULLIF(start_pallet_counter, 0), %s),
                                start_checklist_operator_login=%s,
                                start_checklist_operator_at=COALESCE(start_checklist_operator_at, NOW())
                            WHERE id=%s
                            """,
                            (start_counter, start_pallet_counter, operator_login, id),
                        )
                        # Auto-activate first prepared roll when starting an order so bag counting has no gap
                        cursor.execute(
                            "SELECT COUNT(*) FROM agro_plan_opakowania WHERE plan_id=%s AND is_active=TRUE AND licznik_start IS NOT NULL",
                            (id,),
                        )
                        active_cnt_row = cursor.fetchone()
                        if not (active_cnt_row and active_cnt_row[0]):
                            cursor.execute(
                                """
                                SELECT id, opakowanie_id
                                FROM agro_plan_opakowania
                                WHERE plan_id=%s AND is_active=TRUE AND licznik_start IS NULL
                                ORDER BY id ASC LIMIT 1
                                """,
                                (id,),
                            )
                            prep_row = cursor.fetchone()
                            if prep_row:
                                from app.services.folio.folio_ledger_writer import FolioLedgerWriter
                                from app.services.folio.folio_queries import FolioQueries
                                cursor.execute(f"SELECT start_machine_counter FROM {table_plan} WHERE id=%s", (id,))
                                anchor_row = cursor.fetchone()
                                saved_start = anchor_row[0] if anchor_row else None
                                effective_start = FolioQueries.resolve_effective_start_counter(
                                    cursor, id, saved_start, start_counter)
                                cursor.execute(
                                    "UPDATE agro_plan_opakowania SET licznik_start=%s WHERE id=%s",
                                    (effective_start, prep_row[0]),
                                )
                                cursor.execute(
                                    "UPDATE agro_workowanie_rozliczenie SET licznik_start=%s WHERE link_id=%s AND typ_zdarzenia='WSADZENIE'",
                                    (effective_start, prep_row[0]),
                                )
                                FolioLedgerWriter.record_foil_activation(
                                    cursor,
                                    opakowanie_id=int(prep_row[1]),
                                    plan_id=int(id),
                                    user_login=operator_login or 'System',
                                )
                    else:
                        if linia == 'AGRO':
                            cursor.execute(
                                f"UPDATE {table_plan} SET status='w toku', real_start=COALESCE(real_start, NOW()), real_stop=NULL, ostatnie_wznowienie=NOW(), start_machine_counter=COALESCE(NULLIF(start_machine_counter, 0), %s), start_pallet_counter=COALESCE(NULLIF(start_pallet_counter, 0), %s) WHERE id=%s",
                                (start_counter, start_pallet_counter, id),
                            )
                        else:
                            cursor.execute(
                                f"UPDATE {table_plan} SET status='w toku', real_start=COALESCE(real_start, NOW()), real_stop=NULL, start_machine_counter=COALESCE(NULLIF(start_machine_counter, 0), %s), start_pallet_counter=COALESCE(NULLIF(start_pallet_counter, 0), %s) WHERE id=%s",
                                (start_counter, start_pallet_counter, id),
                            )
                    
                    # Update custom production date if provided
                    data_prod_post = request.form.get('data_produkcji') or request.args.get('data_produkcji')
                    if data_prod_post and data_prod_post.strip():
                        cursor.execute(f"UPDATE {table_plan} SET data_produkcji = %s WHERE id = %s", (data_prod_post.strip(), id))
                        current_app.logger.info('Ustawiono własną datę produkcji %s dla zlecenia ID=%s', data_prod_post.strip(), id)

                    # Update batch number if provided
                    if nr_partii_cleaned:
                        cursor.execute(f"UPDATE {table_plan} SET nr_partii = %s WHERE id = %s", (nr_partii_cleaned, id))
                        current_app.logger.info('Ustawiono nr partii %s dla zlecenia ID=%s', nr_partii_cleaned, id)
                        log_plan_history(id, 'batch_number_set', f'nr_partii={nr_partii_cleaned}', user_login=session.get('login'))

                    current_app.logger.info('Uruchomiono zlecenie ID=%s, produkt=%s przez %s', id, produkt, session.get('login'))

                    audit_details = f'ID={id}, produkt={produkt}, sekcja={sekcja}'
                    if override_start_rule:
                        audit_details += ', pominięto blokadę jednego aktywnego zlecenia (MasterAdmin)'
                    if sekcja == 'Workowanie' and linia == 'AGRO':
                        audit_details += (
                            f', operator={session.get("login")}, checklist=OK, nr_partii={nr_partii_cleaned}'
                        )
                    audit_log('Uruchomił zlecenie', audit_details)
                    flash(f"✅ Uruchomiono: {produkt}", 'success')
                    try:
                        status_logger = logging.getLogger('status_changes')
                        status_logger.info(f"action=start_zlecenie plan_id={id} old={status_obecny} new=w_toku user={session.get('login')} endpoint={request.path} caller=production.start_zlecenie sekcja={sekcja}")
                    except Exception:
                        pass

                    try:
                        from app.db import create_notifications
                        create_notifications(
                            typ='start_zlecenie',
                            tytul=f"▶ Rozpoczęto: {produkt}",
                            tresc=f"Linia {linia}, Sekcja {sekcja}: Rozpoczęto zlecenie {produkt} ({int(tonaz)} kg).",
                            recipient_roles=['planista', 'admin', 'masteradmin'],
                            link_url=url_for('planista.panel_planisty', linia=linia)
                        )
                    except Exception as e:
                        current_app.logger.warning(f"Failed to create start notification: {e}")

                    if warning_info:
                        flash(f"ℹ️ {warning_info['message']}", 'info')

                    if sekcja == 'Zasyp':
                        try:
                            from app.db import refresh_bufor_queue

                            conn.commit()
                            refresh_bufor_queue(linia=linia)
                            current_app.logger.info('[BUFOR] refresh po starcie Zasypu id=%s produkt=%s', id, produkt)
                        except Exception as _rb_err:
                            current_app.logger.warning('[BUFOR] refresh_bufor_queue po starcie Zasypu failed: %s', _rb_err)

            conn.commit()
            if z and str(linia).upper() == 'AGRO' and sekcja in ('Workowanie', 'Czyszczenie') and status_obecny == 'zaplanowane':
                try:
                    from app.services.mqtt_service import publish_command
                    from datetime import datetime
                    topic = "iot-2/type/cMT2108X2/id/agroPakowaczka/send"
                    payload = {
                        "d": {"zerowanieLicznikow": [1]},
                        "ts": datetime.now().isoformat(),
                    }
                    publish_command(topic, payload)
                    current_app.logger.info(f"[MQTT] Polecenie zerowania liczników wysłane przy starcie zlecenia: {id}")
                except Exception as mqtt_err:
                    current_app.logger.warning(f"[MQTT] Nie udało się wysłać komendy zerowania liczników przy starcie zlecenia {id}: {mqtt_err}")
        except Exception as e:
            current_app.logger.error(f'Error starting order {id}: {e}', exc_info=True)
            try:
                conn.rollback()
            except Exception:
                pass
            flash('❌ Błąd uruchamiania zlecenia', 'danger')
        finally:
            try:
                try:
                    if machine_release:
                        machine_release(conn)
                finally:
                    conn.close()
            except Exception:
                pass

        return redirect(bezpieczny_powrot())

    @production_bp.route('/status_zlecenia', methods=['POST'], strict_slashes=False)
    @login_required
    def status_zlecenia():
        """Uniwersalna zmiana statusu zlecenia (fallback formularzy z dashboardu)."""
        plan_id = request.form.get('plan_id')
        status = request.form.get('status')
        linia = request.form.get('linia') or request.args.get('linia') or session.get('selected_hall_view') or 'PSD'

        if not plan_id:
            flash('Brak identyfikatora zlecenia', 'warning')
            return redirect(bezpieczny_powrot())

        try:
            plan_id_int = int(plan_id)
        except (ValueError, TypeError):
            flash('Nieprawidłowy identyfikator zlecenia', 'warning')
            return redirect(bezpieczny_powrot())

        if status == 'w toku':
            return start_zlecenie(plan_id_int)
        elif status == 'zakonczone':
            return koniec_zlecenie(plan_id_int)
        elif status in ('zawieszone', 'wstrzymane'):
            return zawies_zlecenie(plan_id_int)
        else:
            from app.services.planning.status import PlanningStatusService
            success, message = PlanningStatusService.change_status(plan_id_int, status, linia=linia)
            flash(message, 'success' if success else 'warning')
            return redirect(bezpieczny_powrot())

    @production_bp.route('/zawies_zlecenie/<int:id>', methods=['POST'], strict_slashes=False)
    @login_required
    def zawies_zlecenie(id):
        """Pauzuj/Zawieś zlecenie (dla AGRO)"""
        linia_input = request.args.get('linia') or request.form.get('linia') or session.get('selected_hall_view') or 'AGRO'
        linia = str(linia_input).upper()
        
        from app.services.planning.status import PlanningStatusService
        success, message = PlanningStatusService.suspend_plan(id, linia=linia)
        
        if success:
            flash(f"⏸️ {message}", 'success')
            try:
                from app.core.audit import audit_log
                audit_log('Zawiesił zlecenie', f'ID={id}, linia={linia}')
            except Exception:
                pass
        else:
            flash(f"❌ {message}", 'danger')
            
        return redirect(bezpieczny_powrot())


    @production_bp.route('/koniec_zlecenie/<int:id>', methods=['POST'], strict_slashes=False)
    @login_required
    def koniec_zlecenie(id):
        """Zakończ wykonywanie zlecenia"""
        conn = get_db_connection()
        roll_label_jobs = []
        try:
            cursor = conn.cursor()
            final_tonaz = request.form.get('final_tonaz')
            wyjasnienie = request.form.get('wyjasnienie')
            uszkodzone_worki = request.form.get('uszkodzone_worki')
            odrzuty_przesiewacz = request.form.get('odrzuty_przesiewacz')
            sekcja = getattr(g, 'production_section', None) or request.form.get('sekcja')
            linia = request.args.get('linia') or request.form.get('linia') or session.get('selected_hall_view') or 'PSD'
            table_plan = get_table_name('plan_produkcji', linia)

            if str(linia).upper() == 'AGRO':
                cursor.execute(
                    f"SELECT produkt, data_planu, status, sekcja, COALESCE(typ_produkcji, ''), "
                    f"COALESCE(typ_opakowania, ''), etykieta_id FROM {table_plan} WHERE id=%s FOR UPDATE",
                    (id,),
                )
            else:
                cursor.execute(
                    f"SELECT produkt, data_planu, status FROM {table_plan} WHERE id=%s FOR UPDATE",
                    (id,),
                )
            plan_meta = cursor.fetchone() or (None, None)
            produkt, data_planu = plan_meta[0], plan_meta[1]
            plan_label_ctx = {
                'sekcja': plan_meta[3] if len(plan_meta) > 3 else sekcja,
                'produkt': produkt,
                'typ_produkcji': plan_meta[4] if len(plan_meta) > 4 else '',
                'typ_opakowania': plan_meta[5] if len(plan_meta) > 5 else '',
                'etykieta_id': plan_meta[6] if len(plan_meta) > 6 else None,
            }
            if len(plan_meta) > 2 and plan_meta[2] == 'zakonczone':
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return jsonify(success=True, message='Zlecenie jest już zakończone.')
                return redirect(bezpieczny_powrot())

            if sekcja == 'Zasyp' and str(linia).upper() == 'AGRO':
                if odrzuty_przesiewacz is None or str(odrzuty_przesiewacz).strip() == '':
                    msg = 'Podaj odrzuty na przesiewaczu przed zamknięciem zlecenia.'
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                        return jsonify(success=False, message=msg), 400
                    flash(msg, 'error')
                    return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))
                try:
                    odrzuty_przesiewacz = float(str(odrzuty_przesiewacz).replace(',', '.'))
                    if not (0 <= odrzuty_przesiewacz < float('inf')):
                        raise ValueError
                except (TypeError, ValueError):
                    msg = 'Odrzuty muszą być liczbą większą lub równą 0.'
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                        return jsonify(success=False, message=msg), 400
                    flash(msg, 'error')
                    return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))

            zasyp_excel_kg = None
            if sekcja == 'Zasyp' and str(linia).upper() == 'AGRO':
                from app.services.zasyp_excel_service import ZasypExcelService
                try:
                    zasyp_excel_kg = ZasypExcelService.parse(request.form.get('zasyp_excel_kg'))
                except ValueError as error:
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                        return jsonify(success=False, message=str(error)), 400
                    flash(str(error), 'error')
                    return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))

            rzeczywista_waga = None
            if final_tonaz is not None and str(final_tonaz).strip() != '':
                try:
                    parsed_waga = round(float(str(final_tonaz).strip().replace(',', '.')), 3)
                    if parsed_waga >= 0:
                        rzeczywista_waga = parsed_waga
                except Exception:
                    pass

            timing_update = ''
            if str(linia).upper() == 'AGRO':
                timing_update = "czas_pracy_sekundy=COALESCE(czas_pracy_sekundy,0)+CASE WHEN status='w toku' AND ostatnie_wznowienie IS NOT NULL THEN GREATEST(0,TIMESTAMPDIFF(SECOND,ostatnie_wznowienie,NOW())) ELSE 0 END, ostatnie_wznowienie=NULL, "
            sql = f"UPDATE {table_plan} SET {timing_update}status='zakonczone', real_stop=NOW()"
            params = []
            if rzeczywista_waga is not None and rzeczywista_waga >= 0:
                sql += ', tonaz_rzeczywisty=%s'
                params.append(rzeczywista_waga)
            if wyjasnienie:
                sql += ', wyjasnienie_rozbieznosci=%s'
                params.append(wyjasnienie)
            if sekcja == 'Zasyp' and str(linia).upper() == 'AGRO':
                sql += ', odrzuty_przesiewacz=%s'
                params.append(odrzuty_przesiewacz)
                sql += ', zasyp_excel_kg=%s'
                params.append(zasyp_excel_kg)
            if uszkodzone_worki and sekcja in ('Workowanie', 'Czyszczenie'):
                try:
                    uszkodzone_count = int(uszkodzone_worki)
                    sql += ', uszkodzone_worki=%s'
                    params.append(uszkodzone_count)
                except (ValueError, TypeError):
                    pass
            sql += ' WHERE id=%s'
            params.append(id)
            cursor.execute(sql, tuple(params))

            if sekcja == 'Zasyp' and rzeczywista_waga > 0:
                try:
                    if str(linia).upper() == 'AGRO':
                        cursor.execute(
                            f"UPDATE {table_plan} SET tonaz = %s WHERE produkt = %s AND data_planu = %s AND sekcja IN ('Workowanie', 'Czyszczenie') AND status != 'zakonczone'",
                            (rzeczywista_waga, produkt, data_planu),
                        )
                    else:
                        cursor.execute(
                            f"UPDATE {table_plan} SET tonaz = %s WHERE zasyp_id = %s AND sekcja IN ('Workowanie', 'Czyszczenie') AND status != 'zakonczone'",
                            (rzeczywista_waga, id),
                        )
                    current_app.logger.info('[SYNC] Zaktualizowano tonaz Workowania na %s kg po zakończeniu Zasypu id=%s', rzeczywista_waga, id)
                except Exception as _sync_err:
                    current_app.logger.warning('[SYNC] Błąd synchronizacji tonaz Workowania: %s', _sync_err)

            if str(linia).upper() == 'AGRO' and sekcja in ('Workowanie', 'Czyszczenie'):
                from app.decorators import _normalize_role
                from app.core.hall_roles import worker_role
                from app.services.folio.folio_queries import FolioQueries
                from app.services.folio_service import FolioService
                from app.services.mqtt_service import get_latest_data
                from app.services.folio.counter_snapshot import require_global_counter
                closing_snapshot = get_latest_data()
                closing_counter = require_global_counter(closing_snapshot)

                curr_role = _normalize_role(session.get('rola'))
                can_override_close = curr_role in ('lider', 'admin', 'masteradmin') or worker_role(curr_role) == 'lider'
                allow_foil_override = bool(
                    can_override_close and request.form.get('override_foil_mismatch') in ('1', 'true', 'on')
                )

                # Close any remaining active rolls for this plan
                active_rolls = FolioService.get_active_rolls(id, external_conn=conn)
                for roll in active_rolls:
                    link_id = roll['link_id']
                    try:
                        if roll.get('is_prepared'):
                            pozostalo_szt = float(roll['stan_poczatkowy'])
                        else:
                            pozostalo_szt = FolioService.resolve_remaining_pieces(
                                link_id,
                                request.form.get(f'pozostalo_szt_{link_id}'),
                                request.form.get(f'pozostalo_kg_{link_id}'),
                                request.form.get(f'pozostalo_mode_{link_id}', 'szt'),
                                external_conn=conn,
                            )
                    except (TypeError, ValueError) as conv_err:
                        raise ValueError(str(conv_err) or 'Wpisz faktyczną pozostałość na każdej używanej rolce folii, również 0.')

                    close_kwargs = dict(
                        link_id=link_id,
                        pozostalo_szt=pozostalo_szt,
                        user_login=session.get('login', 'System'),
                        custom_licznik_stop=closing_counter,
                        external_conn=conn,
                        label_jobs=roll_label_jobs,
                    )
                    if allow_foil_override:
                        close_kwargs['counter_error_reason'] = 'Zamknięcie zlecenia mimo niezgodności folii (Lider / Admin)'

                    closed, close_error = FolioService.close_roll(**close_kwargs)
                    if not closed:
                        current_app.logger.error('Roll closure failed: %s', close_error)
                        conn.rollback()
                        roll_label_jobs.clear()
                        err_text = f'Nie rozliczono rolki folii: {close_error}'
                        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                            return jsonify({'success': False, 'message': err_text}), 400
                        flash(f'❌ {err_text}', 'error')
                        return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))

                # Fetch stop counter
                stop_counter = closing_counter
                stop_local = closing_snapshot.get('local_counter',0)

                # Save stop_machine_counter and stop_local_counter
                cursor.execute(
                    f"UPDATE {table_plan} SET stop_machine_counter=%s, stop_local_counter=%s WHERE id=%s",
                    (stop_counter, stop_local, id),
                )

                # Hard block order completion if settled film bags do not cover produced bags on pallets
                # (unless Lider / Admin / MasterAdmin explicitly overrides)
                cov_ok, cov_error, cov_metrics = FolioQueries.validate_plan_foil_coverage(cursor, id)
                if not cov_ok:
                    if allow_foil_override:
                        audit_log(
                            'Zamknięcie zlecenia mimo niezgodności folii',
                            f"ID={id}, komunikat={cov_error}",
                        )
                    else:
                        conn.rollback()
                        roll_label_jobs.clear()
                        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                            return jsonify({'success': False, 'message': cov_error}), 400
                        flash(f'❌ {cov_error}', 'error')
                        return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))

                # Automatic 1:1 bag-to-label FIFO deduction from LP01
                from app.services.folio.label_settlement_service import AgroLabelSettlementService

                can_override_labels = can_override_close
                override_requested = request.form.get('override_missing_labels') in ('1', 'true', 'on')
                allow_label_shortfall = bool(can_override_labels and override_requested)

                lbl_ok, lbl_error, _lbl_metrics = AgroLabelSettlementService.settle_order_labels(
                    cursor,
                    id,
                    session.get('login', 'System'),
                    plan_context=plan_label_ctx,
                    closing_counter=closing_counter,
                    allow_shortfall=allow_label_shortfall,
                )
                if not lbl_ok:
                    conn.rollback()
                    roll_label_jobs.clear()
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                        return jsonify({'success': False, 'message': lbl_error}), 400
                    flash(f'❌ {lbl_error}', 'error')
                    return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))
                if _lbl_metrics.get('override_shortfall'):
                    audit_log(
                        'Zamknięcie zlecenia mimo braku etykiet LP01',
                        f"ID={id}, etykieta={_lbl_metrics.get('label_name')}, brak={_lbl_metrics.get('deficit_szt')} szt., rozliczono={_lbl_metrics.get('settled_szt')} szt.",
                    )

                manual_damaged = 0
                if uszkodzone_worki:
                    try:
                        manual_damaged = max(int(uszkodzone_worki), 0)
                    except (ValueError, TypeError):
                        manual_damaged = 0
                effective_damaged = max(manual_damaged, int(cov_metrics.get('uszkodzone_worki') or 0))
                cursor.execute(
                    f"UPDATE {table_plan} SET uszkodzone_worki=%s WHERE id=%s",
                    (effective_damaged, id),
                )

            conn.commit()
            if roll_label_jobs:
                FolioService.print_closed_roll_labels(roll_label_jobs)
            
            if str(linia).upper() == 'AGRO' and sekcja in ('Workowanie', 'Czyszczenie'):
                try:
                    from app.services.mqtt_service import publish_command
                    from datetime import datetime
                    topic = "iot-2/type/cMT2108X2/id/agroPakowaczka/send"
                    payload = {
                        "d": {"zerowanieLicznikow": [1]},
                        "ts": datetime.now().isoformat(),
                    }
                    publish_command(topic, payload)
                    current_app.logger.info(f"[MQTT] Polecenie zerowania liczników wysłane przy zakończeniu zlecenia: {id}")
                except Exception as mqtt_err:
                    current_app.logger.warning(f"[MQTT] Nie udało się wysłać komendy zerowania liczników przy zakończeniu zlecenia {id}: {mqtt_err}")
            current_app.logger.info('Zakończono zlecenie ID=%s przez %s', id, session.get('login'))
            audit_log('Zakończył zlecenie', f'ID={id}, tonaz_rz={rzeczywista_waga} kg' + (f', zasypy_excel={zasyp_excel_kg} kg' if zasyp_excel_kg is not None else ''))
            try:
                status_logger = logging.getLogger('status_changes')
                status_logger.info(f"action=koniec_zlecenie plan_id={id} new=zakonczone user={session.get('login')} endpoint={request.path} caller=production.koniec_zlecenie sekcja={sekcja}")
                
                try:
                    from app.db import create_notifications
                    create_notifications(
                        typ='koniec_zlecenie',
                        tytul=f"■ Zakończono: {produkt}",
                        tresc=f"Linia {linia}, Sekcja {sekcja}: Zakończono zlecenie {produkt}. Wykonano {rzeczywista_waga} kg.",
                        recipient_roles=['planista', 'admin', 'masteradmin'],
                        link_url=url_for('planista.panel_planisty', linia=linia)
                    )
                except Exception as e:
                    current_app.logger.warning(f"Failed to create end notification: {e}")
            except Exception:
                pass

            if sekcja == 'Zasyp':
                try:
                    ZasypEtapyService.stop_any_running_etap(
                        plan_id=id,
                        linia=linia,
                        user_login=session.get('login') or 'system',
                    )
                except Exception as e:
                    current_app.logger.warning('stop_any_running_etap failed for id=%s: %s', id, e)

            # --- Automatyczny wydruk raportu na drukarce biurowej ---
            try:
                table_pal = get_table_name('palety_workowanie', linia)
                cursor.execute(f"SELECT COUNT(id) FROM {table_pal} WHERE plan_id=%s", (id,))
                total_pallets = cursor.fetchone()[0] or 0
                
                cursor.execute(f"SELECT COUNT(id) FROM {table_pal} WHERE plan_id=%s AND status IN ('przyjeta', 'w_magazynie')", (id,))
                accepted_pallets = cursor.fetchone()[0] or 0
                
                if total_pallets > 0 and total_pallets == accepted_pallets:
                    current_app.logger.info("Zlecenie %s zamkniete i wszystkie palety przyjete. Wyzwalanie wydruku biurowego.", id)
                    from app.services.office_print_service import trigger_office_print
                    typ = 'raport_palet_agro' if linia == 'AGRO' else 'raport_palet_psd'
                    trigger_office_print(id, typ_raportu=typ)
                    flash('Automatycznie wysłano raport na drukarkę.', 'success')
                elif total_pallets > 0 and accepted_pallets < total_pallets:
                    flash(f'Zlecenie zamknięte, ale magazyn nie przyjął jeszcze {total_pallets - accepted_pallets} palet. Raport wydrukuje się automatycznie, gdy magazynier przyjmie ostatnią.', 'info')
            except Exception as auto_print_err:
                current_app.logger.error("Auto print err na zamknieciu: %s", auto_print_err)
            # --------------------------------------------------------

            try:
                from app.db import refresh_bufor_queue

                refresh_bufor_queue(conn, linia=linia)
            except Exception as e:
                current_app.logger.warning(f'Failed to refresh bufor after koniec_zlecenie: {e}')
        except Exception as e:
            current_app.logger.error(f'Error completing order {id}: {e}', exc_info=True)
            try:
                conn.rollback()
            except Exception:
                pass
            error_message = str(e) if isinstance(e, ValueError) else 'Błąd zakończenia zlecenia'
            flash(f'❌ {error_message}', 'danger')
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            if is_ajax:
                return jsonify({'success': False, 'message': error_message}), (400 if isinstance(e, ValueError) else 500)
            return redirect(url_for('production.koniec_zlecenie_page', id=id, sekcja=sekcja, linia=linia))
        finally:
            try:
                conn.close()
            except Exception:
                pass

        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        if is_ajax:
            return jsonify({'success': True, 'message': f'Zlecenie {produkt or id} zakończone.'})

        if linia == 'AGRO' and sekcja in ('Workowanie', 'Czyszczenie'):
            return redirect(url_for('agro_warehouse.raport_palet', plan_id=id))

        return redirect(bezpieczny_powrot())

    @production_bp.route('/zapisz_wyjasnienie/<int:id>', methods=['POST'])
    @login_required
    def zapisz_wyjasnienie(id):
        """Zapisz wyjaśnienie rozbieżności"""
        conn = get_db_connection()
        try:
            linia = getattr(g, 'production_line', None) or request.args.get('linia') or request.form.get('linia', 'PSD')
            table_plan = get_table_name('plan_produkcji', linia)
            cursor = conn.cursor()
            cursor.execute(f"UPDATE {table_plan} SET wyjasnienie_rozbieznosci=%s WHERE id=%s", (request.form.get('wyjasnienie'), id))
            conn.commit()
        except Exception as e:
            current_app.logger.error(f'Error saving explanation for {id}: {e}', exc_info=True)
            try:
                conn.rollback()
            except Exception:
                pass
            flash('❌ Błąd zapisania wyjaśnienia', 'danger')
        finally:
            try:
                conn.close()
            except Exception:
                pass

        return redirect(bezpieczny_powrot())

    @production_bp.route('/koniec_zlecenie_page/<int:id>', methods=['GET'])
    @login_required
    def koniec_zlecenie_page(id):
        """Widok potwierdzenia zakończenia zlecenia (analogicznie do dawnego modalu)."""
        linia_input = request.args.get('linia') or request.form.get('linia') or session.get('selected_hall_view') or 'PSD'
        linia = str(linia_input).upper()
        sekcja = request.args.get('sekcja', request.form.get('sekcja', 'Zasyp'))
        produkt = None
        tonaz_rzeczywisty = None
        unused_buckets = []
        dumped_buckets_count = 0
        conn = get_db_connection()
        try:
            table_plan = get_table_name('plan_produkcji', linia)
            cursor = conn.cursor()
            cursor.execute(f"SELECT produkt, tonaz_rzeczywisty FROM {table_plan} WHERE id=%s", (id,))
            row = cursor.fetchone()
            if row:
                produkt, tonaz_rzeczywisty = row[0], row[1]

            if sekcja == 'Zasyp':
                try:
                    cursor.execute(
                        """SELECT kod_wiadra, status, DATE_FORMAT(data_rozpoczecia, '%%H:%%i') as czas
                           FROM wiaderka_maluchy
                           WHERE plan_id = %s AND status IN ('w_trakcie_nawazania', 'skompletowane')
                           ORDER BY kod_wiadra ASC""",
                        (id,)
                    )
                    unused_buckets = [
                        {'kod': r[0], 'status': r[1], 'czas': r[2]}
                        for r in cursor.fetchall()
                    ]
                    cursor.execute(
                        "SELECT COUNT(*) FROM wiaderka_maluchy WHERE plan_id = %s AND status = 'wrzucone_do_mieszalnika'",
                        (id,)
                    )
                    dumped_row = cursor.fetchone()
                    dumped_buckets_count = int(dumped_row[0]) if dumped_row else 0
                except Exception as e:
                    current_app.logger.warning('Failed to check buckets for plan %s: %s', id, e)

        except Exception as e:
            current_app.logger.error(f'Failed to fetch plan {id} for koniec_zlecenie_page: {e}', exc_info=True)
        finally:
            try:
                conn.close()
            except Exception:
                pass
                
        active_rolls_to_close = []
        linked_packaging = []
        foil_coverage = None
        label_coverage = None
        if linia == 'AGRO' and sekcja in ('Workowanie', 'Czyszczenie'):
            from app.services.folio.folio_queries import FolioQueries
            from app.services.folio.label_queries import AgroLabelQueries
            from app.services.folio_service import FolioService
            from app.services.agro.agro_opakowaniaplan_service import AgroOpakowaniaPlanService
            active_rolls_to_close = FolioService.get_active_rolls(id)
            linked_packaging = AgroOpakowaniaPlanService.get_linked_packaging(id)
            foil_coverage = FolioQueries.get_order_close_foil_preview(id, active_rolls=active_rolls_to_close)
            label_coverage = AgroLabelQueries.get_order_close_label_preview(id, active_rolls=active_rolls_to_close)

        from app.decorators import _normalize_role
        from app.core.hall_roles import worker_role
        curr_role = _normalize_role(session.get('rola'))
        can_override_close = curr_role in ('lider', 'admin', 'masteradmin') or worker_role(curr_role) == 'lider'

        return render_template(
            'koniec_zlecenie.html',
            id=id,
            sekcja=sekcja,
            produkt=produkt,
            tonaz=tonaz_rzeczywisty,
            linked_packaging=linked_packaging,
            active_rolls_to_close=active_rolls_to_close,
            foil_coverage=foil_coverage,
            label_coverage=label_coverage,
            can_override_close=can_override_close,
            linia=linia,
            unused_buckets=unused_buckets,
            dumped_buckets_count=dumped_buckets_count
        )

    @production_bp.route('/test-pobierz-raport', methods=['GET'])
    @login_required
    def api_test_pobierz_raport():
        """Test endpoint: return most recent file from raporty/ directory as attachment"""
        try:
            rap_dir = os.path.join(current_app.root_path, 'raporty')
            if not os.path.isdir(rap_dir):
                current_app.logger.warning(f'Reports directory not found: {rap_dir}')
                return jsonify({'error': 'raporty directory not found'}), 404
            files = glob.glob(os.path.join(rap_dir, '*'))
            if not files:
                current_app.logger.warning('No reports available in raporty directory')
                return jsonify({'error': 'no reports available'}), 404
            latest = max(files, key=os.path.getmtime)
            return send_file(latest, as_attachment=True, download_name=os.path.basename(latest))
        except Exception as e:
            current_app.logger.error(f'Failed to send report: {e}', exc_info=True)
            return jsonify({'error': 'failed to send file'}), 500

    @production_bp.route('/szarza_page/<int:plan_id>', methods=['GET'], endpoint='szarza_page')
    @production_bp.route('/zasyp_page/<int:plan_id>', methods=['GET'], endpoint='zasyp_page')
    @login_required
    def szarza_page(plan_id):
        """Strona dodawania nowego zasypu dla konkretnego planu."""
        linia_input = request.args.get('linia') or request.form.get('linia') or session.get('selected_hall_view') or 'PSD'
        linia = str(linia_input).upper()
        role = (session.get('rola') or '').lower().strip()
        is_admin_role = role in ['admin', 'zarzad', 'planista', 'masteradmin', 'master admin', 'master_admin']
        is_ops_role = worker_role(role) in ['operator', 'pracownik', 'lider', 'stepnpio']
        if not is_admin_role and not is_ops_role:
            flash('Brak uprawnień do dodawania zasypów.', 'warning')
            return redirect('/')
        current_app.logger.debug(f'[SZARZA_PAGE] Called with plan_id={plan_id}')

        conn = get_db_connection()
        try:
            table_plan = get_table_name('plan_produkcji', linia)
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT produkt, typ_produkcji FROM {table_plan} WHERE id=%s AND sekcja IN ('Zasyp', 'Czyszczenie')",
                (plan_id,),
            )
            plan = cursor.fetchone()
            if not plan:
                current_app.logger.warning(f'[SZARZA_PAGE] Plan {plan_id} not found')
                flash('Plan nie znaleziony', 'error')
                return redirect('/')

            produkt, typ_produkcji = plan[0], plan[1]

            table_szarze = get_table_name('szarze', linia)
            cursor.execute(f"SELECT MAX(nr_szarzy) FROM {table_szarze} WHERE plan_id=%s", (plan_id,))
            max_nr = cursor.fetchone()[0]
            next_nr = (max_nr or 0) + 1

            current_app.logger.debug(f'[SZARZA_PAGE] Rendering form for plan_id={plan_id}, produkt={produkt}, typ={typ_produkcji}, linia={linia}, next_nr={next_nr}')
            return render_template(
                'warehouse/popups/add_pallet.html',
                plan_id=plan_id,
                sekcja='Zasyp',
                produkt=produkt,
                typ=typ_produkcji,
                linia=linia,
                next_nr_szarzy=next_nr,
            )
        except Exception as e:
            current_app.logger.error(f'[SZARZA_PAGE] Error in szarza_page: {e}', exc_info=True)
            flash('Błąd pobierania danych planu', 'error')
            return redirect('/')
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @production_bp.route('/wyjasnij_page/<int:id>', methods=['GET'])
    @login_required
    def wyjasnij_page(id):
        """Render form to submit explanation via zapisz_wyjasnienie"""
        if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
            return redirect(bezpieczny_powrot())
        return render_template('wyjasnij.html', id=id)

    # ─────────────────────────────────────────────────────────────────────────
    # BIG BAG REPACK & SETTLEMENT API (Workowanie AGRO)
    # ─────────────────────────────────────────────────────────────────────────

    @production_bp.route('/agro/wsad-bigbag', methods=['GET'])
    @login_required
    def agro_bigbag_scanner():
        from flask import abort
        from app.core.production_permissions import _page_allowed
        if not _page_allowed('AGRO', 'workowanie', write=False):
            abort(403)
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""SELECT id,produkt,status,data_planu FROM plan_produkcji_agro
                WHERE sekcja='Workowanie' AND COALESCE(is_deleted,0)=0
                AND status IN ('zaplanowane','w toku','zawieszone')
                AND (status<>'zaplanowane' OR data_planu BETWEEN CURRENT_DATE - INTERVAL 6 DAY AND CURRENT_DATE)
                ORDER BY FIELD(status,'w toku','zawieszone','zaplanowane'),data_planu DESC,id DESC""")
            orders = cursor.fetchall()
        finally:
            conn.close()
        selected_id = request.args.get('plan_id', type=int)
        selected = next((order for order in orders if order['id']==selected_id), None)
        if selected_id and not selected:
            abort(404)
        if not selected_id:
            running = [order for order in orders if order['status']=='w toku']
            if len(running)==1:
                selected = running[0]
        from app.services.agro_workowanie_bigbag_service import AgroWorkowanieBigBagService
        settlement = AgroWorkowanieBigBagService.get_plan_bigbag_settlement(selected['id'] if selected else None, linia='AGRO')
        return render_template('agro/bigbag_scanner.html', orders=orders, selected=selected, settlement=settlement)

    @production_bp.route('/agro/workowanie/bigbag/lookup', methods=['POST'])
    @login_required
    def api_workowanie_bigbag_lookup():
        data = request.get_json(silent=True) or {}
        code = str(data.get('code') or '').strip()
        linia = str(data.get('linia') or 'AGRO').upper()
        if not code:
            return jsonify({'success': False, 'error': 'Brak kodu'}), 400

        from app.services.agro_workowanie_bigbag_service import AgroWorkowanieBigBagService
        item = AgroWorkowanieBigBagService.lookup_bigbag(code, linia=linia)
        if not item:
            return jsonify({'success': False, 'error': f'Nie znaleziono Big Baga dla kodu: {code}'}), 404

        return jsonify({'success': True, 'item': item})

    @production_bp.route('/agro/workowanie/bigbag/add', methods=['POST'])
    @login_required
    def api_workowanie_bigbag_add():
        data = request.get_json(silent=True) or {}
        plan_id = data.get('plan_id')
        code = str(data.get('code') or '').strip()
        linia = str(data.get('linia') or 'AGRO').upper()
        ilosc = data.get('ilosc')

        if not plan_id or not code:
            return jsonify({'success': False, 'error': 'Brak plan_id lub kodu Big Baga'}), 400

        worker_login = session.get('login', 'Operator')
        from app.services.agro_workowanie_bigbag_service import AgroWorkowanieBigBagService
        ok, msg, settlement = AgroWorkowanieBigBagService.add_bigbag_to_plan(
            plan_id=int(plan_id),
            code=code,
            worker_login=worker_login,
            linia=linia,
            ilosc=float(ilosc) if ilosc is not None and str(ilosc).strip() != '' else None
        )
        return jsonify({'success': ok, 'message': msg, 'settlement': settlement}), (200 if ok else 400)

    @production_bp.route('/agro/workowanie/bigbag/remove', methods=['POST'])
    @login_required
    def api_workowanie_bigbag_remove():
        data = request.get_json(silent=True) or {}
        entry_id = data.get('entry_id')
        linia = str(data.get('linia') or 'AGRO').upper()

        if not entry_id:
            return jsonify({'success': False, 'error': 'Brak identyfikatora Big Baga'}), 400

        worker_login = session.get('login', 'Operator')
        from app.services.agro_workowanie_bigbag_service import AgroWorkowanieBigBagService
        ok, msg, settlement = AgroWorkowanieBigBagService.remove_bigbag_from_plan(
            entry_id=int(entry_id),
            worker_login=worker_login,
            linia=linia
        )
        return jsonify({'success': ok, 'message': msg, 'settlement': settlement}), (200 if ok else 400)

    @production_bp.route('/agro/workowanie/bigbag/settlement/<int:plan_id>', methods=['GET'])
    @login_required
    def api_workowanie_bigbag_settlement(plan_id):
        linia = str(request.args.get('linia') or 'AGRO').upper()
        from app.services.agro_workowanie_bigbag_service import AgroWorkowanieBigBagService
        settlement = AgroWorkowanieBigBagService.get_plan_bigbag_settlement(plan_id, linia=linia)
        return jsonify({'success': True, 'settlement': settlement})
