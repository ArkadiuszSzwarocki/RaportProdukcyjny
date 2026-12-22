# cspell:words biezacy dodal dzialy edytowal haslo imie konta liderzy nadgodziny nazwisko obecnosc obsada pracownicy pracownik pracownika przelozony raporty rola urlop usunal uzytkownicy widoczny wnioski wolne zalegly zespolu
"""Team management service for atomic employee and account mutations."""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from werkzeug.security import generate_password_hash

from app.core.audit import audit_log
from app.core.hall_roles import hall_for_role
from app.db import deactivate_all_user_sessions, get_db_connection
from app.services.password_policy_service import password_policy_service


@dataclass
class TeamOperationResult:
    """Structured outcome of a team management mutation."""

    success: bool
    message: str
    status_code: int = 200
    extra: Dict[str, Any] = field(default_factory=dict)


def _parse_non_negative_int(raw_value: Any, default: int) -> int:
    try:
        parsed = int(raw_value)
        return max(0, parsed)
    except (ValueError, TypeError):
        return default


def _is_missing_schema_error(error: Exception) -> bool:
    errno = getattr(error, 'errno', None)
    if errno in (1054, 1146):
        return True
    msg = str(error or '').lower()
    return 'unknown column' in msg or "doesn't exist" in msg


class TeamManagementService:
    """Atomic operations for creating, updating, and deleting employees."""

    @staticmethod
    def add_person(
        *,
        imie_nazwisko: str,
        grupa: str = 'ALL',
        explicit_id: Optional[str] = None,
        urlop_biezacy: Any = 26,
        urlop_zalegly: Any = 0,
        create_account: bool = False,
        login: Optional[str] = None,
        haslo: Optional[str] = None,
        rola: str = 'pracownik',
    ) -> TeamOperationResult:
        name = (imie_nazwisko or '').strip()
        if not name:
            return TeamOperationResult(False, 'Imię i nazwisko jest wymagane.', 400)

        parsed_explicit_id: Optional[int] = None
        raw_id = (explicit_id or '').strip()
        if raw_id:
            try:
                parsed_explicit_id = int(raw_id)
                if parsed_explicit_id <= 0:
                    raise ValueError
            except ValueError:
                return TeamOperationResult(
                    False,
                    'ID pracownika musi być dodatnią liczbą całkowitą.',
                    400,
                )

        clean_login = (login or '').strip()
        raw_password = haslo or ''
        clean_role = (rola or 'pracownik').strip() or 'pracownik'
        raw_group = (grupa or 'ALL').strip() or 'ALL'
        effective_group = hall_for_role(clean_role, raw_group) if create_account else raw_group

        if create_account:
            if not clean_login:
                return TeamOperationResult(
                    False,
                    'Podaj login użytkownika lub odznacz tworzenie konta systemowego.',
                    400,
                )
            if not raw_password:
                return TeamOperationResult(
                    False,
                    'Podaj hasło początkowe lub odznacz tworzenie konta systemowego.',
                    400,
                )
            is_valid_pwd, pwd_error = password_policy_service.validate_password(raw_password)
            if not is_valid_pwd:
                return TeamOperationResult(False, f'Błąd hasła: {pwd_error}', 400)

        leave_current = _parse_non_negative_int(urlop_biezacy, 26)
        leave_overdue = _parse_non_negative_int(urlop_zalegly, 0)

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            if parsed_explicit_id is not None:
                cursor.execute('SELECT 1 FROM pracownicy WHERE id = %s', (parsed_explicit_id,))
                if cursor.fetchone():
                    return TeamOperationResult(
                        False,
                        f'ID pracownika {parsed_explicit_id} jest już zajęte.',
                        409,
                    )

            if create_account:
                cursor.execute(
                    'SELECT 1 FROM uzytkownicy WHERE LOWER(login) = LOWER(%s) LIMIT 1',
                    (clean_login,),
                )
                if cursor.fetchone():
                    return TeamOperationResult(
                        False,
                        f'Login „{clean_login}” jest już zajęty.',
                        409,
                    )

            if parsed_explicit_id is not None:
                cursor.execute(
                    'INSERT INTO pracownicy (id, imie_nazwisko, grupa, urlop_biezacy, urlop_zalegly) '
                    'VALUES (%s, %s, %s, %s, %s)',
                    (parsed_explicit_id, name, effective_group, leave_current, leave_overdue),
                )
                new_prac_id = parsed_explicit_id
            else:
                cursor.execute(
                    'INSERT INTO pracownicy (imie_nazwisko, grupa, urlop_biezacy, urlop_zalegly) '
                    'VALUES (%s, %s, %s, %s)',
                    (name, effective_group, leave_current, leave_overdue),
                )
                new_prac_id = int(cursor.lastrowid)

            if create_account:
                hashed = generate_password_hash(raw_password, method='pbkdf2:sha256')
                cursor.execute(
                    'INSERT INTO uzytkownicy (login, haslo, rola, grupa, pracownik_id) '
                    'VALUES (%s, %s, %s, %s, %s)',
                    (clean_login, hashed, clean_role, effective_group, new_prac_id),
                )

            conn.commit()

            if parsed_explicit_id is not None:
                try:
                    cursor.execute('SELECT COALESCE(MAX(id), 0) FROM pracownicy')
                    max_row = cursor.fetchone()
                    next_ai = (int(max_row[0]) if max_row else 0) + 1
                    cursor.execute('ALTER TABLE pracownicy AUTO_INCREMENT = %s', (next_ai,))
                    conn.commit()
                except Exception:
                    conn.rollback()

            account_note = f', login={clean_login}, rola={clean_role}' if create_account else ''
            audit_log('Dodał osobę do zespołu', f'id={new_prac_id}, imie_nazwisko={name}, grupa={effective_group}{account_note}')
            return TeamOperationResult(
                True,
                f'Dodano {name} do zespołu.',
                200,
                extra={'pracownik_id': new_prac_id},
            )
        except Exception as error:
            conn.rollback()
            return TeamOperationResult(False, f'Błąd podczas dodawania: {error}', 500)
        finally:
            conn.close()

    @staticmethod
    def update_person(
        *,
        person_id: Any,
        imie_nazwisko: str,
        grupa: str,
        urlop_biezacy: Any = 0,
        urlop_zalegly: Any = 0,
    ) -> TeamOperationResult:
        name = (imie_nazwisko or '').strip()
        raw_id = str(person_id or '').strip()
        if not raw_id.isdigit() or not name:
            return TeamOperationResult(False, 'Imię i nazwisko oraz ID pracownika są wymagane.', 400)

        pid = int(raw_id)
        clean_group = (grupa or '').strip()
        leave_current = _parse_non_negative_int(urlop_biezacy, 0)
        leave_overdue = _parse_non_negative_int(urlop_zalegly, 0)

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT 1 FROM pracownicy WHERE id = %s', (pid,))
            if not cursor.fetchone():
                return TeamOperationResult(False, 'Nie znaleziono pracownika.', 404)

            cursor.execute(
                'UPDATE pracownicy SET imie_nazwisko = %s, grupa = %s, urlop_biezacy = %s, urlop_zalegly = %s '
                'WHERE id = %s',
                (name, clean_group, leave_current, leave_overdue, pid),
            )
            conn.commit()
            audit_log('Edytował dane pracownika', f'id={pid}, imie_nazwisko={name}, grupa={clean_group}')
            return TeamOperationResult(True, 'Zaktualizowano dane pracownika.', 200)
        except Exception as error:
            conn.rollback()
            return TeamOperationResult(False, f'Błąd aktualizacji danych: {error}', 500)
        finally:
            conn.close()

    @staticmethod
    def delete_person(
        person_id: int,
        *,
        current_user_id: Any = None,
        current_pracownik_id: Any = None,
    ) -> TeamOperationResult:
        if current_pracownik_id is not None and str(current_pracownik_id).isdigit():
            if int(current_pracownik_id) == int(person_id):
                return TeamOperationResult(
                    False,
                    'Nie możesz usunąć własnego rekordu pracownika.',
                    400,
                )

        conn = get_db_connection()
        cursor = conn.cursor()
        deleted_user_ids = []
        deleted_logins = []
        try:
            cursor.execute('SELECT imie_nazwisko FROM pracownicy WHERE id = %s', (person_id,))
            person_row = cursor.fetchone()
            if not person_row:
                return TeamOperationResult(False, 'Nie znaleziono pracownika.', 404)
            person_name = person_row[0]

            cursor.execute('SELECT id, login FROM uzytkownicy WHERE pracownik_id = %s', (person_id,))
            linked_accounts = cursor.fetchall() or []
            for acc_id, acc_login in linked_accounts:
                if current_user_id is not None and str(current_user_id).isdigit() and int(acc_id) == int(current_user_id):
                    return TeamOperationResult(
                        False,
                        'Nie możesz usunąć pracownika powiązanego z aktualnie zalogowanym kontem.',
                        400,
                    )
                deleted_user_ids.append(int(acc_id))
                deleted_logins.append(acc_login)

            for uid in deleted_user_ids:
                cursor.execute('DELETE FROM uzytkownicy_uprawnienia WHERE user_id = %s', (uid,))
                cursor.execute('DELETE FROM uzytkownicy WHERE id = %s', (uid,))

            cleanup_queries = (
                'UPDATE pracownicy SET przelozony_id = NULL WHERE przelozony_id = %s',
                'UPDATE dzialy SET lider_id = NULL WHERE lider_id = %s',
                'UPDATE obsada_liderzy SET lider_psd_id = NULL WHERE lider_psd_id = %s',
                'UPDATE obsada_liderzy SET lider_agro_id = NULL WHERE lider_agro_id = %s',
                'UPDATE raporty_koncowe SET lider_id = NULL WHERE lider_id = %s',
                'DELETE FROM obsada_zmiany WHERE pracownik_id = %s',
                'DELETE FROM obecnosc WHERE pracownik_id = %s',
                'DELETE FROM wnioski_wolne WHERE pracownik_id = %s',
                'DELETE FROM nadgodziny WHERE pracownik_id = %s',
            )
            for sql in cleanup_queries:
                try:
                    cursor.execute(sql, (person_id,))
                except Exception as cleanup_err:
                    if not _is_missing_schema_error(cleanup_err):
                        raise

            cursor.execute('DELETE FROM pracownicy WHERE id = %s', (person_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            return TeamOperationResult(
                False,
                'Nie można usunąć pracownika z powodu powiązanych rekordów historycznych.',
                409,
            )
        finally:
            conn.close()

        for uid in deleted_user_ids:
            try:
                deactivate_all_user_sessions(uid)
            except Exception:
                pass

        accounts_info = f', konta={",".join(deleted_logins)}' if deleted_logins else ''
        audit_log('Usunął pracownika', f'id={person_id}, imie_nazwisko={person_name}{accounts_info}')
        return TeamOperationResult(True, f'Usunięto pracownika {person_name}.', 200)
