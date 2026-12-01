"""Tests for MasterAdmin foil loss overrides, full-name attribution, and notes."""
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from app.blueprints.api.pallet_report_foil_loss import (
    register_api_pallet_report_foil_loss_routes,
)


@pytest.fixture
def foil_loss_app():
    from flask import Blueprint

    app = Flask(__name__)
    app.config['SECRET_KEY'] = 'test-secret'
    app.config['TESTING'] = True
    api_bp = Blueprint('api', __name__, url_prefix='/api')
    register_api_pallet_report_foil_loss_routes(api_bp)
    app.register_blueprint(api_bp)
    return app


def test_foil_loss_override_uses_temporary_masteradmin_full_name(foil_loss_app):
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        (1,),  # updated_by_name column exists
        (1,),  # plan exists
        {'imie_nazwisko': 'Arkadiusz Szwarocki'},
    ]
    mock_conn.cursor.return_value = mock_cur

    with foil_loss_app.test_client() as client:
        with client.session_transaction() as sess:
            sess['zalogowany'] = True
            sess['login'] = 'SzwarArk'
            sess['user_id'] = 24
            sess['rola'] = 'masteradmin'
            sess['_temporary_masteradmin'] = {
                'user_id': 24,
                'login': 'szwarark',
            }

        with patch(
            'app.services.warehouse_reports.pallet_report_foil_loss_command.get_db_connection',
            return_value=mock_conn,
        ), patch(
            'app.services.warehouse_reports.pallet_report_foil_loss_command.audit_log'
        ):
            resp = client.post(
                '/api/pallet-report/foil-loss',
                json={'linia': 'AGRO', 'plan_id': 422, 'strata_szt': 5},
            )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data['success'] is True
    assert data['strata_szt'] == 5
    assert data['is_override'] is True
    assert data['updated_by_name'] == 'Arkadiusz Szwarocki'
    assert data['updated_at']


def test_foil_loss_notes_add_and_delete_masteradmin_only(foil_loss_app):
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        (1,),  # updated_by_name column exists
        (1,),  # plan exists
        {'imie_nazwisko': 'Marek Boczkowski'},
        (1,),  # updated_by_name column exists on delete
    ]
    mock_cur.lastrowid = 77
    mock_cur.rowcount = 1
    mock_conn.cursor.return_value = mock_cur

    with foil_loss_app.test_client() as client:
        # Non-masteradmin is rejected
        with client.session_transaction() as sess:
            sess['zalogowany'] = True
            sess['login'] = 'lider1'
            sess['rola'] = 'lider'

        denied_add = client.post(
            '/api/pallet-report/foil-loss/notes',
            json={'linia': 'AGRO', 'plan_id': 422, 'opis': 'Test'},
        )
        assert denied_add.status_code == 403

        denied_del = client.delete(
            '/api/pallet-report/foil-loss/notes/77',
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )
        assert denied_del.status_code == 403

        # MasterAdmin can add and delete
        with client.session_transaction() as sess:
            sess['rola'] = 'masteradmin'
            sess['login'] = 'BoczkMar'
            sess['user_id'] = 11

        with patch(
            'app.services.warehouse_reports.pallet_report_foil_loss_command.get_db_connection',
            return_value=mock_conn,
        ), patch(
            'app.services.warehouse_reports.pallet_report_foil_loss_command.audit_log'
        ):
            res_add = client.post(
                '/api/pallet-report/foil-loss/notes',
                json={'linia': 'AGRO', 'plan_id': 422, 'opis': 'Zerwana taśma przy starcie'},
            )
            assert res_add.status_code == 200
            add_data = res_add.get_json()
            assert add_data['success'] is True
            assert add_data['note']['id'] == 77
            assert add_data['note']['created_by_name'] == 'Marek Boczkowski'
            assert add_data['note']['opis'] == 'Zerwana taśma przy starcie'

            res_del = client.delete('/api/pallet-report/foil-loss/notes/77')
            assert res_del.status_code == 200
            assert res_del.get_json()['deleted_id'] == 77
