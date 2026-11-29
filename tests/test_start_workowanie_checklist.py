from datetime import date
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def fresh_machine_counter():
    import time
    with patch('app.blueprints.production.orders.get_latest_data', return_value={
            'counter':0,'pallet_counter':0,'broker_connected':True,'last_update':time.time()}):
        yield


@pytest.mark.usefixtures("app", "authorized_workowanie_plan")
class TestStartWorkowanieChecklist:
    @patch("app.blueprints.routes_production_orders.get_table_name", return_value="plan_produkcji_agro")
    @patch("app.blueprints.routes_production_orders.get_db_connection")
    def test_start_agro_workowanie_requires_operator_checklist(self, mock_get_db_connection, _mock_get_table_name, client):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_get_db_connection.return_value = mock_conn

        mock_cursor.fetchone.side_effect = [
            ("AGRO TEST", 1200, "Workowanie", date(2026, 5, 20), "AGRO", "zaplanowane", 0, 7, 3),
            None,
        ]

        with client.session_transaction() as sess:
            sess["zalogowany"] = True
            sess["login"] = "operator1"
            sess["rola"] = "admin"
            sess["selected_hall_view"] = "AGRO"

        response = client.post(
            "/start_zlecenie/123",
            data={"linia": "AGRO", "sekcja": "Workowanie"},
            follow_redirects=False,
        )

        assert response.status_code == 302
        with client.session_transaction() as sess:
            flashes = sess.get("_flashes", [])
        assert any("checklist" in str(message).lower() for _category, message in flashes)

        executed_sql = "\n".join(str(call.args[0]) for call in mock_cursor.execute.call_args_list if call.args)
        assert "SET status='w toku'" not in executed_sql

    @patch("app.blueprints.routes_production_orders.audit_log")
    @patch("app.blueprints.routes_production_orders.get_table_name", return_value="plan_produkcji_agro")
    @patch("app.blueprints.routes_production_orders.get_db_connection")
    def test_start_agro_workowanie_accepts_operator_checklist(
        self,
        mock_get_db_connection,
        _mock_get_table_name,
        mock_audit_log,
        client,
    ):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_get_db_connection.return_value = mock_conn

        mock_cursor.fetchone.side_effect = [
            ("AGRO TEST", 1200, "Workowanie", date(2026, 5, 20), "AGRO", "zaplanowane", 0, 7, 3, "P001"),
            None,
            (0,),  # No already-used roll.
            None,  # No prepared roll to activate.
        ]

        with client.session_transaction() as sess:
            sess["zalogowany"] = True
            sess["login"] = "operator1"
            sess["rola"] = "admin"
            sess["selected_hall_view"] = "AGRO"

        response = client.post(
            "/start_zlecenie/123",
            data={
                "linia": "AGRO",
                "sekcja": "Workowanie",
                "start_checklist_confirmed": "1",
                "nr_partii": "P001",
                "data_produkcji": "2026-05-21",
            },
            follow_redirects=False,
        )

        assert response.status_code == 302

        executed_sql = "\n".join(str(call.args[0]) for call in mock_cursor.execute.call_args_list if call.args)
        assert "SET status='w toku'" in executed_sql
        assert "start_checklist_operator_login" in executed_sql
        assert "start_machine_counter=CASE WHEN real_start IS NULL THEN %s ELSE start_machine_counter END" in executed_sql
        start_update = next(call.args[0] for call in mock_cursor.execute.call_args_list
                            if 'start_checklist_operator_login=%s' in call.args[0])
        assert start_update.index('start_machine_counter=') < start_update.index('real_start=')
        assert "data_produkcji" in executed_sql

        assert mock_audit_log.called
        audit_details = mock_audit_log.call_args[0][1]
        assert "checklist=OK" in audit_details

    @patch("app.blueprints.routes_production_orders.audit_log")
    @patch("app.blueprints.routes_production_orders.get_table_name", return_value="plan_produkcji_agro")
    @patch("app.blueprints.routes_production_orders.get_db_connection")
    def test_start_agro_workowanie_bigbag_allows_missing_opakowanie_id(
        self,
        mock_get_db_connection,
        _mock_get_table_name,
        mock_audit_log,
        client,
    ):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_get_db_connection.return_value = mock_conn

        # Big Bag plan: typ_produkcji = "bigbag", opakowanie_id = None, etykieta_id = 5, nr_partii = "BB100"
        mock_cursor.fetchone.side_effect = [
            ("AGRO BIG BAG", 1200, "Workowanie", date(2026, 5, 20), "bigbag", "zaplanowane", 0, None, 5, "BB100"),
            None,
        ]

        with client.session_transaction() as sess:
            sess["zalogowany"] = True
            sess["login"] = "operator1"
            sess["rola"] = "admin"
            sess["selected_hall_view"] = "AGRO"

        response = client.post(
            "/start_zlecenie/123",
            data={
                "linia": "AGRO",
                "sekcja": "Workowanie",
                "start_checklist_confirmed": "1",
                "nr_partii": "BB100",
                "data_produkcji": "2026-05-21",
            },
            follow_redirects=False,
        )

        assert response.status_code == 302

        executed_sql = "\n".join(str(call.args[0]) for call in mock_cursor.execute.call_args_list if call.args)
        assert "SET status='w toku'" in executed_sql

