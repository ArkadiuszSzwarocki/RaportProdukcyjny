"""
Folio routes — zarządzanie rolkami folii dla AGRO Workowanie.

Rejestruje routes:
  GET  /agro/folio                  → strona rozliczenia folii
  POST /agro/folio/close_roll       → zamknięcie rolki przez operatora
  GET  /agro/folio/api/live_status  → JSON live status (AJAX)
"""
from datetime import date

from flask import current_app, flash, jsonify, redirect, render_template, request, session, url_for

from app.db import get_db_connection, get_table_name
from app.decorators import login_required, roles_required
from app.services.folio.folio_queries import FolioQueries
from app.services.folio.label_queries import AgroLabelQueries
from app.services.folio_service import FolioService


def register_production_folio_routes(production_bp, bezpieczny_powrot):

    @production_bp.route('/agro/folio', methods=['GET'])
    @login_required
    @roles_required('lider', 'admin', 'pracownik', 'zarzad')
    def agro_folio_rozliczenie():
        """Strona rozliczenia rolek folii dla AGRO Workowanie."""
        data_planu = request.args.get('data', str(date.today()))
        selected_plan_id = request.args.get('plan_id', type=int)

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            table_plan = get_table_name('plan_produkcji', 'AGRO')

            # Znajdź aktywne zlecenie Workowanie
            if selected_plan_id:
                cursor.execute(
                    f"""
                    SELECT id, produkt, data_planu, status, tonaz, tonaz_rzeczywisty,
                           start_machine_counter, stop_machine_counter, opakowanie_id,
                           typ_produkcji
                    FROM {table_plan}
                    WHERE id = %s AND sekcja IN ('Workowanie', 'Czyszczenie')
                    LIMIT 1
                    """,
                    (selected_plan_id,),
                )
            else:
                cursor.execute(
                    f"""
                    SELECT id, produkt, data_planu, status, tonaz, tonaz_rzeczywisty,
                           start_machine_counter, stop_machine_counter, opakowanie_id,
                           typ_produkcji
                    FROM {table_plan}
                    WHERE sekcja IN ('Workowanie', 'Czyszczenie') AND status IN ('w toku', 'zawieszone')
                    ORDER BY FIELD(status, 'w toku', 'zawieszone') ASC, real_start DESC
                    LIMIT 1
                    """
                )
            active_plan = cursor.fetchone()

            # Jeśli brak aktywnego globally — szukaj pierwszego zaplanowanego lub ostatniego zakończonego z danego dnia
            if not active_plan:
                cursor.execute(
                    f"""
                    SELECT id, produkt, data_planu, status, tonaz, tonaz_rzeczywisty,
                           start_machine_counter, stop_machine_counter, opakowanie_id,
                           typ_produkcji
                    FROM {table_plan}
                    WHERE data_planu = %s AND sekcja IN ('Workowanie', 'Czyszczenie')
                    ORDER BY FIELD(status, 'zaplanowane', 'w toku', 'zawieszone', 'zakonczone') ASC, real_stop DESC, id ASC
                    LIMIT 1
                    """,
                    (data_planu,),
                )
                active_plan = cursor.fetchone()

            active_rolls = []
            history = []
            summary = {'suma_pobranych': 0, 'suma_zuzyto': 0, 'suma_strat': 0, 'suma_pozostalo': 0}
            live_active_used = 0
            palety_count = 0
            palety_kg = 0.0
            bag_kg = 0.0
            worki_z_palet = 0
            label_preview = None

            if active_plan:
                plan_id = active_plan['id']
                active_rolls = FolioService.get_active_rolls(plan_id)
                live_active_used = sum(
                    int(r.get('live_zuzyte') or 0)
                    for r in active_rolls
                    if not r.get('is_prepared') and r.get('telemetry_available')
                )
                history = FolioService.get_plan_folio_history(plan_id)
                summary = FolioService.get_plan_folio_summary(plan_id)

                # Produced pallets and expected bag count for this order
                prod_bags = FolioQueries.get_plan_produced_bags(cursor, plan_id)
                palety_count = prod_bags['palety_count']
                palety_kg = prod_bags['palety_kg']
                bag_kg = prod_bags['bag_kg']
                worki_z_palet = prod_bags['expected_bags']
                label_preview = AgroLabelQueries.get_order_close_label_preview(
                    plan_id,
                    active_rolls=active_rolls,
                )

            # Available LP01 leftover rolls + warehouse stock matching the order's required film
            required_name = None
            if active_plan and active_plan.get('opakowanie_id'):
                cursor.execute("SELECT nazwa FROM magazyn_opakowania WHERE id = %s", (active_plan['opakowanie_id'],))
                req_opak = cursor.fetchone()
                if req_opak:
                    required_name = req_opak['nazwa']
            available_packaging = FolioQueries.get_available_foil_for_plan(cursor, required_name=required_name)

            return render_template(
                'agro_folio_rozliczenie.html',
                active_plan=active_plan,
                data_planu=data_planu,
                active_rolls=active_rolls,
                live_active_used=live_active_used,
                history=history,
                summary=summary,
                palety_count=palety_count,
                palety_kg=palety_kg,
                bag_kg=bag_kg,
                worki_z_palet=worki_z_palet,
                label_preview=label_preview,
                available_packaging=available_packaging,
            )
        except Exception as e:
            current_app.logger.error('Error in agro_folio_rozliczenie: %s', e)
            return 'Błąd ładowania strony rozliczenia folii', 500
        finally:
            conn.close()

    @production_bp.route('/agro/folio/close_roll', methods=['POST'])
    @login_required
    @roles_required('lider', 'admin', 'pracownik', 'zarzad')
    def agro_folio_close_roll():
        """Zamknięcie rolki przez operatora."""
        link_id = request.form.get('link_id', type=int)
        pozostalo_szt = request.form.get('pozostalo_szt')
        data_planu = request.form.get('data_planu', str(date.today()))

        if not link_id:
            flash('❌ Błąd: brak identyfikatora rolki.', 'danger')
            return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu, plan_id=request.form.get('plan_id',type=int)))

        try:
            pozostalo_szt = FolioService.resolve_remaining_pieces(
                link_id,
                pozostalo_szt,
                request.form.get('pozostalo_kg'),
                request.form.get('pozostalo_mode', 'szt'),
            )
        except (ValueError, TypeError) as conv_err:
            flash(f'❌ {conv_err}', 'danger')
            return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu, plan_id=request.form.get('plan_id', type=int)))

        counter_error_reason = None
        if request.form.get('confirm_counter_error') == '1':
            if str(session.get('rola', '')).strip().lower() not in ('lider', 'admin', 'zarzad', 'masteradmin'):
                flash('Potwierdzenie błędu licznika wymaga lidera lub administratora.', 'danger')
                return redirect(url_for('production.agro_folio_rozliczenie', plan_id=request.form.get('plan_id', type=int)))
            counter_error_reason = str(request.form.get('counter_error_reason') or '').strip()
            if len(counter_error_reason) < 10 or len(counter_error_reason) > 500:
                flash('Podaj uzasadnienie błędu licznika: od 10 do 500 znaków.', 'danger')
                return redirect(url_for('production.agro_folio_rozliczenie', plan_id=request.form.get('plan_id', type=int)))
        ok, err = FolioService.close_roll(
            link_id=link_id,
            pozostalo_szt=pozostalo_szt,
            user_login=session.get('login', 'System'),
            counter_error_reason=counter_error_reason,
            # Counter boundaries may only be changed by an atomic roll replacement.
        )

        source = request.form.get('source')

        if ok:
            if pozostalo_szt > 0:
                flash(
                    f'✅ Rolka zamknięta. Pozostało {pozostalo_szt:.0f} szt. na LP01 (gotowa pod kolejne zlecenie lub do zwrotu na magazyn).',
                    'success',
                )
            else:
                flash('✅ Rolka zamknięta i oznaczona jako całkowicie zużyta (0 szt.).', 'success')
        else:
            flash(f'❌ Błąd zamknięcia rolki: {err}', 'danger')

        if source == 'dashboard':
            return redirect(url_for('main.index', sekcja='Workowanie', linia='AGRO', data=data_planu))
        return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu, plan_id=request.form.get('plan_id',type=int)))

    @production_bp.route('/agro/folio/add_roll', methods=['POST'])
    @login_required
    @roles_required('lider', 'admin', 'pracownik', 'zarzad')
    def agro_folio_add_roll():
        """Podpięcie nowej rolki z magazynu do zlecenia."""
        plan_id = request.form.get('plan_id', type=int)
        opakowanie_id = request.form.get('opakowanie_id', type=int)
        source_kind, _, source_id = str(request.form.get('withdrawal_source') or '').partition(':')
        subroll_id = None
        if source_kind in ('stock', 'roll') and source_id.isdigit():
            if source_kind == 'roll':
                subroll_id = int(source_id)
                opakowanie_id = subroll_id  # Validated and resolved by the dispatch service.
            else:
                opakowanie_id = int(source_id)
        data_planu = request.form.get('data_planu', str(date.today()))
        ilosc_pobrana = request.form.get('ilosc_pobrana', type=float)

        if not plan_id or not opakowanie_id:
            flash('❌ Błąd: brak plan_id lub opakowanie_id.', 'danger')
            return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu))

        if not ilosc_pobrana or ilosc_pobrana <= 0:
            flash('❌ Błąd: Podaj ilość do pobrania na maszynę.', 'danger')
            return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu))

        if subroll_id:
            from app.dto.packaging_subroll_dto import SubrollDispatchCommand
            from app.services.scanner.packaging_subroll_commands import PackagingSubrollCommands
            ok, err, _ = PackagingSubrollCommands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
                subroll_id=subroll_id, plan_id=plan_id, user_login=session.get('login', 'System'),
                roll_role=request.form.get('roll_role', 'prepared'),
                previous_remaining=request.form.get('previous_remaining'),
                replacement_at=request.form.get('replacement_at'),
                replacement_reason=request.form.get('replacement_reason'),
                recovery_reason=request.form.get('recovery_reason')))
        else:
            from app.services.folio_assignment_service import FolioAssignmentService
            ok, err = FolioAssignmentService.assign(opakowanie_id, plan_id, ilosc_pobrana,
                session.get('login', 'System'), role=request.form.get('roll_role', 'prepared'),
                previous_remaining=request.form.get('previous_remaining'),
                replacement_at=request.form.get('replacement_at'),
                replacement_reason=request.form.get('replacement_reason'),
                recovery_reason=request.form.get('recovery_reason'))

        if ok:
            flash(err if request.form.get('roll_role') == 'replace' else f'✅ Nowa rolka ({ilosc_pobrana} szt.) została dodana na maszynę.', 'success')
        else:
            flash(f'❌ Błąd dodawania rolki: {err}', 'danger')

        return redirect(url_for('production.agro_folio_rozliczenie', data=data_planu, plan_id=plan_id))

    @production_bp.route('/agro/folio/explanation', methods=['POST'])
    @login_required
    @roles_required('lider', 'admin', 'zarzad')
    def agro_folio_explanation():
        ok, message = FolioService.add_settlement_explanation(
            request.form.get('rozliczenie_id',type=int),session.get('login','System'),request.form.get('reason'))
        flash(message,'success' if ok else 'danger')
        return redirect(url_for('production.agro_folio_rozliczenie',plan_id=request.form.get('plan_id',type=int)))

    @production_bp.route('/agro/folio/api/live_status', methods=['GET'])
    @login_required
    def agro_folio_live_status():
        """JSON endpoint: live status rolek (AJAX polling)."""
        plan_id = request.args.get('plan_id', type=int)
        if not plan_id:
            return jsonify({'error': 'Brak plan_id'}), 400
        try:
            data = FolioService.get_live_status(plan_id)
            return jsonify(data)
        except Exception as e:
            current_app.logger.error('Error in agro_folio_live_status: %s', e)
            return jsonify({'error': str(e)}), 500

    @production_bp.route('/agro/folio/activate_roll', methods=['POST'])
    @login_required
    @roles_required('lider', 'admin', 'pracownik', 'zarzad')
    def agro_folio_activate_roll():
        from app.services.folio_assignment_service import FolioAssignmentService
        link_id = request.form.get('link_id', type=int)
        close_link_id = request.form.get('close_link_id', type=int)
        poz_val = request.form.get('pozostalo_szt')
        if close_link_id and (request.form.get('pozostalo_mode') == 'kg' or (not poz_val and request.form.get('pozostalo_kg'))):
            try:
                poz_val = FolioService.resolve_remaining_pieces(
                    close_link_id,
                    poz_val,
                    request.form.get('pozostalo_kg'),
                    request.form.get('pozostalo_mode', 'szt'),
                )
            except (ValueError, TypeError) as conv_err:
                flash(f'❌ {conv_err}', 'danger')
                return redirect(url_for('production.agro_folio_rozliczenie',
                    plan_id=request.form.get('plan_id', type=int), data=request.form.get('data_planu')))
        ok, message = FolioAssignmentService.activate(link_id, session.get('login','System'), close_link_id,
            poz_val, replacement_at=request.form.get('replacement_at'),
            replacement_reason=request.form.get('replacement_reason'))
        flash(message, 'success' if ok else 'danger')
        return redirect(url_for('production.agro_folio_rozliczenie',
            plan_id=request.form.get('plan_id',type=int), data=request.form.get('data_planu')))

    @production_bp.route('/agro/folio/walidacja', methods=['GET'])
    @login_required
    @roles_required('lider', 'masteradmin')
    def agro_folio_walidacja():
        """Strona walidacyjna rozliczania folii AGRO (pod zlecenie oraz historia wielokrotnego użycia rolki)."""
        from app.services.folio.folio_validation_service import COMMENT_CATEGORIES, FoilValidationService

        tab = request.args.get('tab', 'orders')
        if tab not in ('orders', 'rolls'):
            tab = 'orders'
        date_from = request.args.get('date_from') or None
        date_to = request.args.get('date_to') or None
        status_filter = request.args.get('status', 'all')
        query = request.args.get('q', '').strip()
        roll_ref = request.args.get('roll', '').strip()
        only_reused = request.args.get('only_reused') in ('1', 'true', 'on')

        overview = FoilValidationService.get_validation_overview(
            date_from=date_from,
            date_to=date_to,
            status_filter=status_filter,
            query=query,
        )
        rolls_list = FoilValidationService.list_rolls_summary(
            query=query if tab == 'rolls' else '',
            only_reused=only_reused,
        )
        selected_roll = FoilValidationService.get_roll_lifecycle(roll_ref) if roll_ref else None
        if selected_roll:
            tab = 'rolls'

        return render_template(
            'agro_folio_walidacja.html',
            tab=tab,
            overview=overview,
            rolls_list=rolls_list,
            selected_roll=selected_roll,
            roll_ref=roll_ref,
            status_filter=status_filter,
            query=query,
            only_reused=only_reused,
            comment_categories=COMMENT_CATEGORIES,
            linia='AGRO',
        )

    @production_bp.route('/agro/folio/walidacja/comment', methods=['POST'])
    @login_required
    @roles_required('lider', 'masteradmin')
    def agro_folio_walidacja_comment():
        from app.services.folio.folio_validation_service import FoilValidationService

        payload = request.get_json(silent=True) if request.is_json else request.form
        ok, message = FoilValidationService.add_comment(
            user_login=session.get('login', 'System'),
            tresc=payload.get('tresc', ''),
            kategoria=payload.get('kategoria', 'INNE'),
            plan_id=int(payload['plan_id']) if str(payload.get('plan_id') or '').isdigit() else None,
            link_id=int(payload['link_id']) if str(payload.get('link_id') or '').isdigit() else None,
            opakowanie_id=int(payload['opakowanie_id']) if str(payload.get('opakowanie_id') or '').isdigit() else None,
            sscc=payload.get('sscc') or None,
        )
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify(success=ok, message=message), 200 if ok else 400
        flash(message, 'success' if ok else 'danger')
        return redirect(request.form.get('return_url') or url_for('production.agro_folio_walidacja'))

    @production_bp.route('/agro/folio/walidacja/status', methods=['POST'])
    @login_required
    @roles_required('lider', 'masteradmin')
    def agro_folio_walidacja_status():
        from app.services.folio.folio_validation_service import FoilValidationService

        payload = request.get_json(silent=True) if request.is_json else request.form
        scope_id_raw = str(payload.get('scope_id') or '')
        if not scope_id_raw.isdigit():
            if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify(success=False, message='Brak poprawnego scope_id.'), 400
            flash('Brak poprawnego identyfikatora.', 'danger')
            return redirect(url_for('production.agro_folio_walidacja'))

        ok, message = FoilValidationService.set_verification_status(
            scope_type=payload.get('scope_type', 'plan'),
            scope_id=int(scope_id_raw),
            status=payload.get('status', 'ZWERYFIKOWANE'),
            user_login=session.get('login', 'System'),
            notatka=payload.get('notatka', ''),
        )
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify(success=ok, message=message), 200 if ok else 400
        flash(message, 'success' if ok else 'danger')
        return redirect(request.form.get('return_url') or url_for('production.agro_folio_walidacja'))
