"""Tests for AGRO planning without label when a batch number (nr_partii) is provided."""
from unittest.mock import MagicMock, patch
from flask import Flask

from app.services.planning.commands.dodaj_plany_batch_command import DodajPlanyBatchCommand
from app.services.planning.commands.edytuj_plan_command import EdytujPlanCommand


def _make_app():
    app = Flask(__name__)
    app.secret_key = 'test'
    return app


def test_batch_plan_agro_allows_no_label_when_nr_partii_provided():
    app = _make_app()
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = None
    cursor.lastrowid = 101

    plans = [{
        'produkt': 'HOLENDER MILK',
        'tonaz': 4000,
        'typ_produkcji': 'worki_zgrzewane_20',
        'typ_opakowania': 'worki',
        'rodzaj_palety': 'krajowa',
        'termin_przydatnosci': '8 miesięcy',
        'sekcja': 'Agro',
        'opakowanie_id': 55,
        'etykieta_id': None,
        'bez_etykiety': True,
        'nr_partii': 'BATCH-NO-LABEL-01',
    }]

    with app.app_context():
        with patch('app.services.folio.folio_queries.FolioQueries.resolve_warehouse_packaging_id', return_value=55), \
             patch('app.services.planning.commands.dodaj_plany_batch_command.notify_workers_about_plan_batch'), \
             patch('app.services.planning.commands.dodaj_plany_batch_command.audit_log'):
            ok, msg = DodajPlanyBatchCommand.execute(conn, cursor, '2026-12-16', plans, {'login': 'planista'})

    assert ok, msg
    inserts = [c.args for c in cursor.execute.call_args_list if 'INSERT INTO' in c.args[0]]
    assert len(inserts) == 2
    # Both Zasyp and Workowanie rows store etykieta_id=None and nr_partii='BATCH-NO-LABEL-01'
    for sql, params in inserts:
        assert 'nr_partii' in sql
        assert params[-1] == 'BATCH-NO-LABEL-01'
        assert None in params


def test_batch_plan_agro_rejects_no_label_without_nr_partii():
    app = _make_app()
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = None

    plans = [{
        'produkt': 'HOLENDER MILK',
        'tonaz': 4000,
        'typ_produkcji': 'worki_zgrzewane_20',
        'typ_opakowania': 'worki',
        'sekcja': 'Agro',
        'opakowanie_id': 55,
        'etykieta_id': None,
        'bez_etykiety': True,
        'nr_partii': '',
    }]

    with app.app_context():
        with patch('app.services.folio.folio_queries.FolioQueries.resolve_warehouse_packaging_id', return_value=55):
            ok, msg = DodajPlanyBatchCommand.execute(conn, cursor, '2026-12-16', plans, {'login': 'planista'})

    assert not ok
    assert 'partii' in msg.lower()


def test_edit_plan_agro_workowanie_allows_no_label_with_nr_partii():
    app = _make_app()
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = (
        200, 'HOLENDER MILK', 4000, 'Workowanie', '2026-12-16', 'zaplanowane',
        'worki_zgrzewane_20', '', 199, '', None, 55, 77, 'krajowa', '', None
    )

    with app.app_context():
        with patch('app.services.folio.folio_queries.FolioQueries.resolve_warehouse_packaging_id', return_value=55), \
             patch('app.services.planning.commands.edytuj_plan_command.log_plan_history'):
            ok, msg, _, code = EdytujPlanCommand.execute(
                conn, cursor, 'AGRO', 200,
                {'opakowanie_id': 55, 'etykieta_id': None, 'bez_etykiety': True, 'nr_partii': 'EDIT-BATCH-99'},
                {'rola': 'planista', 'login': 'planista'},
            )

    assert ok, msg
    assert code == 200
    updates = [c.args for c in cursor.execute.call_args_list if c.args[0].startswith('UPDATE')]
    assert updates
    sql, params = updates[0]
    assert 'etykieta_id=%s' in sql
    assert 'nr_partii=%s' in sql
    assert None in params
    assert 'EDIT-BATCH-99' in params


def test_edit_plan_agro_workowanie_rejects_no_label_without_nr_partii():
    app = _make_app()
    conn = MagicMock()
    cursor = MagicMock()
    cursor.fetchone.return_value = (
        200, 'HOLENDER MILK', 4000, 'Workowanie', '2026-12-16', 'zaplanowane',
        'worki_zgrzewane_20', '', 199, '', None, 55, 77, 'krajowa', '', None
    )

    with app.app_context():
        with patch('app.services.folio.folio_queries.FolioQueries.resolve_warehouse_packaging_id', return_value=55):
            ok, msg, _, code = EdytujPlanCommand.execute(
                conn, cursor, 'AGRO', 200,
                {'opakowanie_id': 55, 'etykieta_id': None, 'bez_etykiety': True, 'nr_partii': ''},
                {'rola': 'planista', 'login': 'planista'},
            )

    assert not ok
    assert code == 400
    assert 'partii' in msg.lower()
