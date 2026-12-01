# cspell:words Zakolejkowano
import pytest
import json
from unittest.mock import patch, MagicMock
from flask import Flask

@pytest.fixture(autouse=True)
def mock_print_boundary():
    """No real printer, queue insertion or per-request worker may run."""
    printer = MagicMock()
    printer.build_pallet_label_zpl.return_value = 'test-zpl'
    printer.queue_print_job.return_value = (True, 'queued')
    label = {'nrPalety': 'SUR001', 'nazwa': 'DB product', 'ilosc': 1000.0, 'typ': 'SUROWIEC', 'linia': 'PSD'}
    with patch('app.core.legacy_print_hardening.get_printer', return_value=printer), patch('app.core.legacy_print_hardening.prepare_pallet_label_data', return_value=label), patch('app.core.production_permissions._page_allowed', return_value=True), patch('socket.create_connection', side_effect=AssertionError('Physical printer connections forbidden in tests')):
        yield printer


@pytest.fixture
def app_client():
    from app.blueprints.magazyn_dostawy.base import magazyn_dostawy_bp
    app = Flask(__name__, template_folder='../../templates')
    app.config['SECRET_KEY'] = 'test-secret'
    app.config['TESTING'] = True
    app.register_blueprint(magazyn_dostawy_bp)
    
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['zalogowany'] = True
            session['login'] = 'testuser'
            session['rola'] = 'magazynier'
        with app.app_context():
            yield client

def test_dodruk_etykiet_missing_params(app_client):
    """Test validation when required parameters are missing."""
    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={})
    assert res.status_code == 400
    data = res.get_json()
    assert data['success'] is False

@patch('app.core.legacy_print_hardening.get_db_connection')
def test_dodruk_etykiet_printer_not_found(mock_db, app_client):
    """Test when printer ID is not found in database."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = None
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = mock_conn

    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={
        'nr_palety': 'SUR260819001',
        'printer_id': 999,
        'product_name': 'Cukier',
        'qty': 1000
    })
    assert res.status_code == 404
    data = res.get_json()
    assert data['success'] is False

@patch('app.core.legacy_print_hardening.get_db_connection')
@patch('threading.Thread')
def test_dodruk_etykiet_success(mock_thread, mock_db, app_client, mock_print_boundary):
    """Test successful dodruk_etykiet dispatch."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = {'id': 1, 'ip': '192.168.1.100', 'nazwa': 'Zebra_Magazyn'}
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = mock_conn

    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={
        'nr_palety': 'SUR260819001',
        'printer_id': 1,
        'product_name': 'Cukier Krystaliczny',
        'nr_partii': 'LOT123',
        'data_produkcji': '2026-08-19',
        'data_przydatnosci': '2027-08-19',
        'qty': 1000,
        'p_type': 'surowiec'
    })
    assert res.status_code == 200
    mock_print_boundary.queue_print_job.assert_called_once_with('test-zpl', override_ip='192.168.1.100', override_name='Zebra_Magazyn')
    assert mock_print_boundary.build_pallet_label_zpl.call_args.args[0]['nazwa'] == 'DB product'
    data = res.get_json()
    assert data['success'] is True
    assert 'Zakolejkowano 2 etykiet' in data['message']
    mock_thread.assert_not_called()

@patch('app.core.legacy_print_hardening.get_db_connection')
@patch('threading.Thread')
def test_dodruk_etykiet_batch_success(mock_thread, mock_db, app_client, mock_print_boundary):
    """Test successful batch dodruk_etykiet dispatch."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = {'id': 1, 'ip': '192.168.1.100', 'nazwa': 'Zebra_Magazyn'}
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = mock_conn

    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={
        'printer_id': 1,
        'copies': 2,
        'items': [
            {'nr_palety': 'SUR001', 'product_name': 'Cukier', 'qty': 1000, 'p_type': 'surowiec'},
            {'nr_palety': 'SUR002', 'product_name': 'Sól', 'qty': 500, 'p_type': 'surowiec'}
        ]
    })
    assert res.status_code == 200
    assert res.get_json()["count"] == 2
    assert mock_print_boundary.queue_print_job.call_count == 2
    mock_thread.assert_not_called()

@patch('app.core.legacy_print_hardening.prepare_pallet_label_data')
@patch('app.core.legacy_print_hardening.get_db_connection')
@patch('threading.Thread')
def test_dodruk_etykiet_enriches_weight_from_db(mock_thread, mock_db, mock_prepare, app_client, mock_print_boundary):
    """Test that when qty is missing or 0, dodruk_etykiet enriches weight and attributes from DB."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = {'id': 1, 'ip': '192.168.1.100', 'nazwa': 'Zebra_Magazyn'}
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = mock_conn

    mock_prepare.return_value = {
        'id': 1474,
        'nrPalety': 'SUR000001785219620528',
        'nazwa': 'Makuch Lniany',
        'ilosc': 1000.0,
        'partia': '418B-25',
        'data_produkcji': '2025-11-18',
        'data_przydatnosci': '2026-11-18',
        'typ': 'SUROWIEC'
    }

    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={
        'nr_palety': 'SUR000001785219620528',
        'printer_id': 1
    })
    assert res.status_code == 200
    data = res.get_json()
    assert data['success'] is True
    assert mock_prepare.called
    args = mock_print_boundary.build_pallet_label_zpl.call_args
    assert args.args[0]['ilosc'] == 1000.0
    assert args.args[0]['nazwa'] == 'Makuch Lniany'
    mock_print_boundary.queue_print_job.assert_called_once()
    mock_thread.assert_not_called()

def test_prepare_pallet_label_data_sur_material():
    """Test that prepare_pallet_label_data correctly retrieves raw material with 1000kg from mock cursor."""
    from app.utils.pallet_label import prepare_pallet_label_data
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = {
        'id': 1474,
        'nr_palety': 'SUR000001785219620528',
        'nazwa': 'Makuch Lniany',
        'stan_magazynowy': 1000.0,
        'nr_partii': '418B-25',
        'data_produkcji': '2025-11-18',
        'data_przydatnosci': '2026-11-18',
        'lokalizacja': 'MS01'
    }
    label = prepare_pallet_label_data(mock_cursor, 'SUR000001785219620528')
    assert label is not None
    assert label['nazwa'] == 'Makuch Lniany'
    assert label['ilosc'] == 1000.0
    assert label['partia'] == '418B-25'
    assert label['typ'] == 'SUROWIEC'
    assert label['jednostka'] == 'kg'


@patch('app.core.logistics_permissions.get_db_connection')
@patch('app.core.legacy_print_hardening.prepare_pallet_label_data', return_value=None)
@patch('app.core.legacy_print_hardening.get_db_connection')
def test_dodruk_etykiet_batch_from_pending_delivery(mock_db, _mock_prepare, mock_perm_db, app_client, mock_print_boundary):
    """Bulk printing labels for a pending delivery falls back to authoritative magazyn_dostawy rows."""
    perm_conn = MagicMock()
    perm_conn.cursor.return_value.fetchone.return_value = {'linia': 'AGRO'}
    mock_perm_db.return_value = perm_conn
    delivery_items = [
        {
            'nr_palety': 'SUR000001780000000001',
            'productName': 'Laktoza',
            'nr_partii': 'LOT-A1',
            'data_produkcji': '2026-12-01',
            'data_przydatnosci': '2027-12-01',
            'netWeight': 1000,
            'packageForm': 'bigbag',
        },
        {
            'nr_palety': 'SUR000001780000000002',
            'productName': 'Laktoza',
            'nr_partii': 'LOT-A2',
            'data_produkcji': '2026-12-01',
            'data_przydatnosci': '2027-12-01',
            'netWeight': 950,
            'packageForm': 'bigbag',
        },
    ]
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.side_effect = [
        {'id': 1, 'ip': '192.168.1.100', 'nazwa': 'Zebra_Magazyn'},
        {'id': 'dost-123', 'linia': 'AGRO', 'items': json.dumps(delivery_items)},
        {'id': 'dost-123', 'linia': 'AGRO', 'items': json.dumps(delivery_items)},
    ]
    mock_conn.cursor.return_value = mock_cursor
    mock_db.return_value = mock_conn

    res = app_client.post('/magazyn-dostawy/api/dodruk-etykiet', json={
        'dostawa_id': 'dost-123',
        'linia': 'AGRO',
        'printer_id': 1,
        'copies': 2,
        'items': [
            {'nr_palety': 'SUR000001780000000001'},
            {'nr_palety': 'SUR000001780000000002'},
        ],
    })
    assert res.status_code == 200
    data = res.get_json()
    assert data['success'] is True
    assert data['count'] == 2
    assert mock_print_boundary.queue_print_job.call_count == 2
    first_label = mock_print_boundary.build_pallet_label_zpl.call_args_list[0].args[0]
    assert first_label['nazwa'] == 'Laktoza'
    assert first_label['partia'] == 'LOT-A1'
    assert first_label['ilosc'] == 1000.0


def test_przyjecie_ruchu_template_has_valid_jinja_config():
    """Ensure przyjecie_ruchu.html has no split '{ {' Jinja delimiters breaking bulk print config."""
    from pathlib import Path
    from jinja2 import Environment

    template_path = Path(__file__).resolve().parents[1] / 'templates' / 'magazyn_dostawy' / 'przyjecie_ruchu.html'
    source = template_path.read_text(encoding='utf-8')
    assert '{ {' not in source
    assert '} }' not in source
    Environment().parse(source)


