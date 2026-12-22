# cspell:words biezacy haslo imie kowalski nazwisko pracownicy pracownik pracownika przelozony rola urlop uzytkownicy vlad zalegly
"""Unit tests for TeamManagementService (employee adding, updating, and deletion)."""

import sys
import types
import unittest
from unittest.mock import MagicMock, patch


def _ensure_stub_modules():
    """Provide minimal stubs ONLY when running under base Python without packages installed."""
    try:
        import werkzeug.security  # noqa: F401
    except ModuleNotFoundError:
        werkzeug_mod = types.ModuleType('werkzeug')
        sec_mod = types.ModuleType('werkzeug.security')
        sec_mod.generate_password_hash = lambda pwd, method='pbkdf2:sha256': f'hashed:{method}:{pwd}'
        werkzeug_mod.security = sec_mod
        sys.modules['werkzeug'] = werkzeug_mod
        sys.modules['werkzeug.security'] = sec_mod

    try:
        import flask  # noqa: F401
    except ModuleNotFoundError:
        flask_mod = types.ModuleType('flask')
        flask_mod.session = {}
        flask_mod.request = MagicMock()
        flask_mod.current_app = MagicMock()
        flask_mod.jsonify = lambda *a, **kw: (a, kw)
        flask_mod.redirect = lambda u: u
        flask_mod.render_template = lambda *a, **kw: ''
        flask_mod.flash = lambda *a, **kw: None
        flask_mod.url_for = lambda *a, **kw: '/admin/ustawienia/zespol'
        sys.modules['flask'] = flask_mod

    try:
        import mysql.connector  # noqa: F401
    except ModuleNotFoundError:
        db_mod = types.ModuleType('app.db')
        db_mod.get_db_connection = MagicMock()
        db_mod.deactivate_all_user_sessions = MagicMock()
        sys.modules['app.db'] = db_mod


_ensure_stub_modules()

from app.services.team_management_service import TeamManagementService  # noqa: E402


class TestTeamManagementService(unittest.TestCase):
    def _mock_conn(self):
        conn = MagicMock()
        cursor = MagicMock()
        conn.cursor.return_value = cursor
        return conn, cursor

    @patch('app.services.team_management_service.audit_log')
    @patch('app.services.team_management_service.get_db_connection')
    def test_add_person_rejects_weak_password_before_touching_db(self, mock_get_db, _mock_audit):
        result = TeamManagementService.add_person(
            imie_nazwisko='Vlad',
            grupa='AGRO',
            create_account=True,
            login='vlad',
            haslo='short1',
            rola='pracownik',
        )
        self.assertFalse(result.success)
        self.assertEqual(result.status_code, 400)
        self.assertIn('Błąd hasła', result.message)
        mock_get_db.assert_not_called()

    @patch('app.services.team_management_service.audit_log')
    @patch('app.services.team_management_service.get_db_connection')
    def test_add_person_requires_login_and_password_when_create_account_checked(self, mock_get_db, _mock_audit):
        no_login = TeamManagementService.add_person(
            imie_nazwisko='Vlad',
            create_account=True,
            login='   ',
            haslo='Vlad2026!',
        )
        self.assertFalse(no_login.success)
        self.assertEqual(no_login.status_code, 400)

        no_pwd = TeamManagementService.add_person(
            imie_nazwisko='Vlad',
            create_account=True,
            login='vlad',
            haslo='',
        )
        self.assertFalse(no_pwd.success)
        self.assertEqual(no_pwd.status_code, 400)
        mock_get_db.assert_not_called()

    @patch('app.services.team_management_service.audit_log')
    @patch('app.services.team_management_service.get_db_connection')
    def test_add_person_rejects_duplicate_login_before_inserting_employee(self, mock_get_db, _mock_audit):
        conn, cursor = self._mock_conn()
        cursor.fetchone.return_value = (1,)
        mock_get_db.return_value = conn

        result = TeamManagementService.add_person(
            imie_nazwisko='Vlad Kowalski',
            grupa='AGRO',
            create_account=True,
            login='VladKow',
            haslo='Vlad2026!',
            rola='pracownik',
        )
        self.assertFalse(result.success)
        self.assertEqual(result.status_code, 409)
        executed_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(all('INSERT INTO pracownicy' not in sql for sql in executed_sql))

    @patch('app.services.team_management_service.audit_log')
    @patch('app.services.team_management_service.get_db_connection')
    def test_add_person_with_account_commits_atomically(self, mock_get_db, mock_audit):
        conn, cursor = self._mock_conn()
        cursor.fetchone.return_value = None
        cursor.lastrowid = 109
        mock_get_db.return_value = conn

        result = TeamManagementService.add_person(
            imie_nazwisko='Vlad Kowalski',
            grupa='AGRO',
            create_account=True,
            login='VladKow',
            haslo='Vlad2026!',
            rola='pracownik',
        )
        self.assertTrue(result.success)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.extra.get('pracownik_id'), 109)
        conn.commit.assert_called_once()
        mock_audit.assert_called_once()

    @patch('app.services.team_management_service.deactivate_all_user_sessions')
    @patch('app.services.team_management_service.audit_log')
    @patch('app.services.team_management_service.get_db_connection')
    def test_delete_person_removes_linked_accounts_and_deactivates_sessions(
        self, mock_get_db, mock_audit, mock_deactivate
    ):
        conn, cursor = self._mock_conn()
        cursor.fetchone.return_value = ('Karol Testowy',)
        cursor.fetchall.return_value = [(104, 'TestKar')]
        mock_get_db.return_value = conn

        result = TeamManagementService.delete_person(101, current_user_id=24, current_pracownik_id=24)
        self.assertTrue(result.success)
        self.assertEqual(result.status_code, 200)
        conn.commit.assert_called_once()
        mock_deactivate.assert_called_once_with(104)
        mock_audit.assert_called_once()

        executed_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn('DELETE FROM uzytkownicy_uprawnienia WHERE user_id = %s', executed_sql)
        self.assertIn('DELETE FROM uzytkownicy WHERE id = %s', executed_sql)
        self.assertIn('DELETE FROM pracownicy WHERE id = %s', executed_sql)

    @patch('app.services.team_management_service.get_db_connection')
    def test_delete_person_blocks_self_deletion(self, mock_get_db):
        res_self = TeamManagementService.delete_person(24, current_user_id=13, current_pracownik_id=24)
        self.assertFalse(res_self.success)
        self.assertEqual(res_self.status_code, 400)
        mock_get_db.assert_not_called()


if __name__ == '__main__':
    unittest.main()
