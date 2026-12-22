from datetime import date

from flask import current_app, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from app.core.audit import audit_log
from app.core.hall_roles import hall_for_role
from app.db import get_db_connection
from app.decorators import _wants_json_response, dynamic_role_required, masteradmin_required
from app.services.password_policy_service import password_policy_service
from app.services.team_management_service import TeamManagementService, TeamOperationResult


def _team_mutation_response(result: TeamOperationResult, *, flash_category: str = ''):
    if _wants_json_response():
        payload = {'success': result.success, 'message': result.message}
        if result.extra:
            payload.update(result.extra)
        return jsonify(payload), result.status_code

    category = flash_category or ('success' if result.success else 'danger')
    flash(result.message, category)
    return redirect(url_for('admin.admin_ustawienia_zespol'))


def register_admin_team_routes(admin_bp, *, load_roles):
    @admin_bp.route('/admin/ustawienia/zespol')
    @dynamic_role_required('ustawienia')
    def admin_ustawienia_zespol():
        """Unified Team Management: Employees + Optional System Accounts."""
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute(
            "SELECT p.id, p.imie_nazwisko, p.grupa as prac_hall, "
            "       u.id as user_id, u.login, u.rola, u.grupa as user_hall, "
            "       COALESCE(p.urlop_biezacy, 0), COALESCE(p.urlop_zalegly, 0), "
            "       COALESCE(u.email, p.email, '') as email "
            "FROM pracownicy p "
            "LEFT JOIN uzytkownicy u ON p.id = u.pracownik_id "
            "ORDER BY p.imie_nazwisko"
        )
        rows = list(cursor.fetchall())
        cursor.execute(
            "SELECT NULL, u.login, NULL, u.id, u.login, u.rola, u.grupa, 0, 0, "
            "COALESCE(u.email, '') FROM uzytkownicy u "
            "LEFT JOIN pracownicy p ON p.id = u.pracownik_id WHERE p.id IS NULL "
            "ORDER BY u.login"
        )
        rows.extend(cursor.fetchall())
        rows.sort(key=lambda row: (row[1] or '').casefold())

        roles = load_roles(cursor)
        roles_map = {role[0]: role[1] for role in roles}

        team = []
        for row in rows:
            team.append(
                {
                    'id': row[0],
                    'imie_nazwisko': row[1],
                    'prac_hall': row[2],
                    'user_id': row[3],
                    'login': row[4],
                    'rola': row[5],
                    'role_label': roles_map.get(row[5] or '', 'Pracownik'),
                    'user_hall': row[6],
                    'urlop_biezacy': row[7],
                    'urlop_zalegly': row[8],
                    'email': row[9],
                }
            )

        conn.close()
        return render_template('ustawienia_zespol.html', team=team, roles=roles)

    @admin_bp.route('/admin/ustawienia/uzytkownicy')
    @dynamic_role_required('ustawienia')
    def admin_ustawienia_uzytkownicy():
        """Redirect legacy users management to the new unified team view."""
        return redirect(url_for('admin.admin_ustawienia_zespol'))

    @admin_bp.route('/admin/ustawienia/pracownicy')
    @dynamic_role_required('ustawienia')
    def admin_ustawienia_pracownicy():
        """Redirect legacy employees management to the new unified team view."""
        return redirect(url_for('admin.admin_ustawienia_zespol'))

    @admin_bp.route('/api/zespol/person/<int:id>')
    @dynamic_role_required('ustawienia')
    def api_zespol_person(id):
        """Fetch single person data for editing."""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id, imie_nazwisko, grupa, COALESCE(urlop_biezacy, 0), COALESCE(urlop_zalegly, 0) FROM pracownicy WHERE id = %s", (id,))
        row = cursor.fetchone()
        conn.close()
        if not row:
            return jsonify({'success': False, 'message': 'Nie znaleziono osoby'})

        return jsonify(
            {
                'success': True,
                'person': {
                    'id': row[0],
                    'imie_nazwisko': row[1],
                    'grupa': row[2],
                    'urlop_biezacy': row[3],
                    'urlop_zalegly': row[4],
                },
            }
        )

    @admin_bp.route('/api/zespol/person/update', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def api_zespol_person_update():
        """Update personnel basic data (physical record)."""
        result = TeamManagementService.update_person(
            person_id=request.form.get('id'),
            imie_nazwisko=request.form.get('imie_nazwisko', ''),
            grupa=request.form.get('grupa', ''),
            urlop_biezacy=request.form.get('urlop_biezacy', 0),
            urlop_zalegly=request.form.get('urlop_zalegly', 0),
        )
        return _team_mutation_response(result)

    @admin_bp.route('/api/zespol/dodaj', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def api_zespol_dodaj():
        """Unified Add Person helper (optionally creates system account too)."""
        create_acc = str(request.form.get('create_account') or '').lower() in ('on', '1', 'true', 'yes')
        result = TeamManagementService.add_person(
            imie_nazwisko=request.form.get('imie_nazwisko', ''),
            grupa=request.form.get('grupa', 'ALL'),
            explicit_id=request.form.get('explicit_id'),
            urlop_biezacy=request.form.get('urlop_biezacy', 26),
            urlop_zalegly=request.form.get('urlop_zalegly', 0),
            create_account=create_acc,
            login=request.form.get('login'),
            haslo=request.form.get('haslo'),
            rola=request.form.get('rola', 'pracownik'),
        )
        return _team_mutation_response(result)

    @admin_bp.route('/admin/pracownik/dodaj', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def admin_dodaj_pracownika():
        conn = get_db_connection()
        cursor = conn.cursor()
        grupa = request.form.get('grupa', '').strip()
        use_id = request.form.get('use_id')
        explicit_id = request.form.get('explicit_id')
        if use_id and explicit_id:
            try:
                employee_id = int(explicit_id)
            except ValueError:
                flash('Błędne ID.', 'error')
                conn.close()
                return redirect(url_for('admin.admin_ustawienia_zespol'))
            cursor.execute("SELECT 1 FROM pracownicy WHERE id=%s", (employee_id,))
            if cursor.fetchone():
                flash(f'ID {employee_id} już istnieje.', 'error')
                conn.close()
                return redirect(url_for('admin.admin_ustawienia_zespol'))
            try:
                from app.utils.validation import require_field

                imie_nazwisko = require_field(request.form, 'imie_nazwisko').strip()
            except Exception as error:
                flash(str(error), 'danger')
                conn.close()
                return redirect(url_for('admin.admin_ustawienia_zespol'))
            cursor.execute("INSERT INTO pracownicy (id, imie_nazwisko, grupa) VALUES (%s, %s, %s)", (employee_id, imie_nazwisko, grupa))
            conn.commit()
            new_id = employee_id
            try:
                cursor.execute("SELECT COALESCE(MAX(id),0) FROM pracownicy")
                max_row = cursor.fetchone()
                max_id = int(max_row[0]) if max_row else 0
                next_ai = max_id + 1
                cursor.execute("ALTER TABLE pracownicy AUTO_INCREMENT = %s", (next_ai,))
                conn.commit()
            except Exception:
                conn.rollback()
        else:
            try:
                from app.utils.validation import require_field

                imie_nazwisko = require_field(request.form, 'imie_nazwisko').strip()
            except Exception as error:
                flash(str(error), 'danger')
                conn.close()
                return redirect(url_for('admin.admin_ustawienia_zespol'))
            cursor.execute("INSERT INTO pracownicy (imie_nazwisko, grupa) VALUES (%s, %s)", (imie_nazwisko, grupa))
            conn.commit()
            new_id = None

        try:
            if not new_id:
                try:
                    new_id = int(cursor.lastrowid)
                except Exception:
                    new_id = None
            if not new_id:
                cursor.execute("SELECT id FROM pracownicy WHERE imie_nazwisko=%s ORDER BY id DESC LIMIT 1", (imie_nazwisko,))
                row = cursor.fetchone()
                new_id = int(row[0]) if row else None

            if new_id:
                try:
                    cursor.execute(
                        "INSERT INTO obsada_zmiany (data_wpisu, sekcja, pracownik_id) VALUES (%s, %s, %s)",
                        (date.today(), 'Nieprzydzielony', new_id),
                    )
                except Exception:
                    conn.rollback()
            conn.commit()
        except Exception:
            conn.rollback()
        finally:
            conn.close()
        flash('Dodano.', 'success')
        return redirect(url_for('admin.admin_ustawienia_zespol'))

    @admin_bp.route('/admin/pracownik/edytuj', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def admin_edytuj_pracownika():
        conn = get_db_connection()
        cursor = conn.cursor()
        grupa = request.form.get('grupa', '').strip()
        imie_nazwisko = request.form.get('imie_nazwisko', '').strip()
        person_id = request.form.get('id')
        if not imie_nazwisko or not person_id:
            flash('Brak wymaganych pól.', 'danger')
            conn.close()
            return redirect(url_for('admin.admin_ustawienia_zespol'))
        cursor.execute("UPDATE pracownicy SET imie_nazwisko=%s, grupa=%s WHERE id=%s", (imie_nazwisko, grupa, person_id))
        conn.commit()
        conn.close()
        flash('Zaktualizowano.', 'success')
        return redirect(url_for('admin.admin_ustawienia_zespol'))

    @admin_bp.route('/admin/pracownik/usun/<int:id>', methods=['POST'])
    @masteradmin_required
    def admin_usun_pracownika(id):
        result = TeamManagementService.delete_person(
            id,
            current_user_id=session.get('user_id'),
            current_pracownik_id=session.get('pracownik_id'),
        )
        return _team_mutation_response(result, flash_category='info' if result.success else 'danger')

    @admin_bp.route('/admin/konto/dodaj', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def admin_dodaj_konto():
        pwd = request.form.get('haslo', '')
        is_valid_pwd, pwd_error = password_policy_service.validate_password(pwd)
        if not is_valid_pwd:
            return _team_mutation_response(TeamOperationResult(False, f'Błąd hasła: {pwd_error}', 400))

        conn = get_db_connection()
        cursor = conn.cursor()
        login = ''
        rola_field = ''
        result_msg = 'Utworzono konto systemowe.'
        try:
            hashed = generate_password_hash(pwd, method='pbkdf2:sha256')
            grupa = request.form.get('grupa', '').strip()
            imie_nazwisko = request.form.get('imie_nazwisko', '').strip()
            try:
                from app.utils.validation import optional_field, require_field

                login = require_field(request.form, 'login').strip()
                rola_field = optional_field(request.form, 'rola', default='').strip()
            except Exception as error:
                conn.close()
                return _team_mutation_response(TeamOperationResult(False, str(error), 400))

            cursor.execute('SELECT 1 FROM uzytkownicy WHERE LOWER(login) = LOWER(%s) LIMIT 1', (login,))
            if cursor.fetchone():
                conn.close()
                return _team_mutation_response(TeamOperationResult(False, f'Login „{login}” jest już zajęty.', 409))

            grupa = hall_for_role(rola_field, grupa)
            cursor.execute("INSERT INTO uzytkownicy (login, haslo, rola, grupa) VALUES (%s, %s, %s, %s)", (login, hashed, rola_field, grupa))
            try:
                import re

                login_raw = login.lower()
                login_alpha = re.sub(r"[^a-ząćęłńóśżź ]+", ' ', login_raw)
                tokens = [token.strip() for token in re.split(r"\s+|[_\.\-]", login_alpha) if token.strip()]

                cursor.execute("SELECT id FROM pracownicy WHERE LOWER(imie_nazwisko) = %s LIMIT 1", (login_raw,))
                row = cursor.fetchone()
                if not row and tokens:
                    where_clauses = " AND ".join(["LOWER(imie_nazwisko) LIKE %s" for _ in tokens])
                    params = tuple([f"%{token}%" for token in tokens])
                    query = f"SELECT id FROM pracownicy WHERE {where_clauses} LIMIT 2"
                    cursor.execute(query, params)
                    rows = cursor.fetchall()
                    if len(rows) == 1:
                        row = rows[0]
                    else:
                        row = None

                if row:
                    prac_id = int(row[0])
                    cursor.execute("UPDATE uzytkownicy SET pracownik_id=%s WHERE login=%s", (prac_id, login))
                    if imie_nazwisko:
                        try:
                            cursor.execute("UPDATE pracownicy SET imie_nazwisko=%s WHERE id=%s", (imie_nazwisko, prac_id))
                            conn.commit()
                        except Exception:
                            conn.rollback()
                    result_msg = f'Dodano i powiązano z pracownikiem id={prac_id}.'
                assign_prac = request.form.get('assign_prac')
                assign_prac_id = request.form.get('assign_prac_id')
                if assign_prac:
                    assign_id = None
                    if assign_prac_id:
                        try:
                            assign_id = int(assign_prac_id)
                        except Exception:
                            assign_id = None
                    if not assign_id:
                        try:
                            cursor.execute("SELECT id FROM pracownicy ORDER BY id ASC")
                            used = [int(existing_row[0]) for existing_row in cursor.fetchall()]
                            suggested = 1
                            for used_id in used:
                                if used_id == suggested:
                                    suggested += 1
                                elif used_id > suggested:
                                    break
                            assign_id = suggested
                        except Exception:
                            assign_id = None

                    if assign_id:
                        cursor.execute("SELECT id FROM pracownicy WHERE id=%s", (assign_id,))
                        if not cursor.fetchone():
                            try:
                                cursor.execute(
                                    "INSERT INTO pracownicy (id, imie_nazwisko, grupa) VALUES (%s, %s, %s)",
                                    (assign_id, imie_nazwisko if imie_nazwisko else login, ''),
                                )
                                conn.commit()
                                try:
                                    cursor.execute("SELECT COALESCE(MAX(id),0) FROM pracownicy")
                                    max_row = cursor.fetchone()
                                    max_id = int(max_row[0]) if max_row else 0
                                    next_ai = max_id + 1
                                    cursor.execute("ALTER TABLE pracownicy AUTO_INCREMENT = %s", (next_ai,))
                                    conn.commit()
                                except Exception:
                                    conn.rollback()
                            except Exception:
                                conn.rollback()
                        try:
                            cursor.execute("UPDATE uzytkownicy SET pracownik_id=%s WHERE login=%s", (assign_id, login))
                            conn.commit()
                            result_msg = f'Przypisano konto do pracownika id={assign_id}.'
                        except Exception:
                            conn.rollback()
            except Exception:
                pass
            conn.commit()
        except Exception:
            conn.rollback()
            conn.close()
            return _team_mutation_response(TeamOperationResult(False, f'Login „{login}” jest już zajęty.', 409))
        conn.close()
        audit_log('Dodał konto użytkownika', f'login={login}, rola={rola_field}')
        current_app.logger.info('Admin %s dodał konto: login=%s, rola=%s', session.get('login'), login, rola_field)
        return _team_mutation_response(TeamOperationResult(True, result_msg, 200))

    @admin_bp.route('/admin/konto/edytuj', methods=['POST'])
    @dynamic_role_required('ustawienia')
    def admin_edytuj_konto():
        conn = get_db_connection()
        cursor = conn.cursor()
        user_id = request.form.get('id')
        login = request.form.get('login')
        rola = request.form.get('rola')
        grupa = hall_for_role(rola, request.form.get('grupa', '').strip())
        haslo = request.form.get('haslo', '').strip()
        try:
            if haslo:
                is_valid_pwd, pwd_error = password_policy_service.validate_password(haslo)
                if not is_valid_pwd:
                    return _team_mutation_response(TeamOperationResult(False, f'Błąd hasła: {pwd_error}', 400))

                new_haslo = generate_password_hash(haslo, method='pbkdf2:sha256')
                if login:
                    cursor.execute("UPDATE uzytkownicy SET login=%s, haslo=%s, rola=%s, grupa=%s WHERE id=%s", (login, new_haslo, rola, grupa, user_id))
                else:
                    cursor.execute("UPDATE uzytkownicy SET haslo=%s, rola=%s, grupa=%s WHERE id=%s", (new_haslo, rola, grupa, user_id))
            else:
                if login:
                    cursor.execute("UPDATE uzytkownicy SET login=%s, rola=%s, grupa=%s WHERE id=%s", (login, rola, grupa, user_id))
                else:
                    cursor.execute("UPDATE uzytkownicy SET rola=%s, grupa=%s WHERE id=%s", (rola, grupa, user_id))
            conn.commit()
            if haslo and user_id:
                from app.db import deactivate_all_user_sessions
                deactivate_all_user_sessions(int(user_id))

            login_summary = login if login else "(bez zmian)"
            change_summary = f'login={login_summary}, rola={rola}' + (', zmiana hasła' if haslo else '')
            audit_log('Edytował konto użytkownika', change_summary)
            current_app.logger.info('Admin %s edytował konto ID=%s: %s', session.get('login'), user_id, change_summary)
            return _team_mutation_response(TeamOperationResult(True, 'Zaktualizowano konto użytkownika.', 200))
        except Exception as error:
            conn.rollback()
            current_app.logger.error(f'Error updating account: {str(error)}')
            return _team_mutation_response(
                TeamOperationResult(False, 'Błąd aktualizacji (login może być zajęty).', 409)
            )
        finally:
            conn.close()

    @admin_bp.route('/admin/konto/usun/<int:id>', methods=['POST'])
    @masteradmin_required
    def admin_usun_konto(id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT login, rola FROM uzytkownicy WHERE id=%s", (id,))
        row = cursor.fetchone()
        cursor.execute("DELETE FROM uzytkownicy_uprawnienia WHERE user_id=%s", (id,))
        cursor.execute("DELETE FROM uzytkownicy WHERE id=%s", (id,))
        conn.commit()
        conn.close()

        from app.db import deactivate_all_user_sessions
        deactivate_all_user_sessions(id)

        if row:
            audit_log('Usunął konto użytkownika', f'login={row[0]}, rola={row[1]}')
            current_app.logger.info('Admin %s usunął konto ID=%s (login=%s)', session.get('login'), id, row[0])
        flash('Usunięto.', 'info')
        return redirect(url_for('admin.admin_ustawienia_zespol'))
