import pytest
from unittest.mock import patch
from printer_server.server import app

@pytest.fixture
def printer_client():
    app.config['TESTING'] = True
    with app.test_client() as client:
        yield client

@patch('printer_server.server.wyslij_do_drukarki')
def test_drukuj_zpl_single_copy(mock_send, printer_client):
    mock_send.return_value = True
    res = printer_client.post('/drukuj-zpl', json={
        'ip': '192.168.1.100',
        'copies': 1,
        'dane': {
            'palletData': {
                'nrPalety': 'PAL123',
                'productName': 'Testowy Produkt',
                'currentWeight': 500
            }
        }
    })
    assert res.status_code == 200
    assert mock_send.called
    zpl = mock_send.call_args[0][0]
    assert '^PQ' not in zpl
    assert '^XZ' in zpl

@patch('printer_server.server.wyslij_do_drukarki')
def test_drukuj_zpl_multiple_copies(mock_send, printer_client):
    mock_send.return_value = True
    res = printer_client.post('/drukuj-zpl', json={
        'ip': '192.168.1.100',
        'copies': 2,
        'dane': {
            'palletData': {
                'nrPalety': 'PAL123',
                'productName': 'Testowy Produkt',
                'currentWeight': 500
            }
        }
    })
    assert res.status_code == 200
    assert mock_send.called
    zpl = mock_send.call_args[0][0]
    assert '^PQ2' in zpl
    assert '^XZ' in zpl


def test_load_printer_map_falls_back_to_local_cache_when_db_offline(tmp_path, monkeypatch):
    import json
    cache_file = tmp_path / '.printer_map_cache.json'
    cache_file.write_text(json.dumps({'Zebra AGRO': '192.168.1.50'}), encoding='utf-8')
    monkeypatch.delenv('DB_HOST', raising=False)
    monkeypatch.delenv('PRINTER_IP_MAP_JSON', raising=False)
    monkeypatch.delenv('PRINTER_IP', raising=False)

    loaded = ps._load_printer_map(cache_path=str(cache_file))
    assert loaded == {'Zebra AGRO': '192.168.1.50'}

@patch('printer_server.server.wyslij_do_drukarki')
def test_drukuj_zpl_raw_string_with_copies(mock_send, printer_client):
    mock_send.return_value = True
    raw_zpl = "^XA^FO50,50^ADN,36,20^FDRAW TEST^FS^XZ"
    res = printer_client.post('/drukuj-zpl', json={
        'ip': '192.168.1.100',
        'copies': 2,
        'dane': raw_zpl
    })
    assert res.status_code == 200
    assert mock_send.called
    zpl = mock_send.call_args[0][0]
    assert '^PQ2' in zpl
    assert '^XZ' in zpl


def test_load_printer_map_falls_back_to_local_cache_when_db_offline(tmp_path, monkeypatch):
    import json
    cache_file = tmp_path / '.printer_map_cache.json'
    cache_file.write_text(json.dumps({'Zebra AGRO': '192.168.1.50'}), encoding='utf-8')
    monkeypatch.delenv('DB_HOST', raising=False)
    monkeypatch.delenv('PRINTER_IP_MAP_JSON', raising=False)
    monkeypatch.delenv('PRINTER_IP', raising=False)

    loaded = ps._load_printer_map(cache_path=str(cache_file))
    assert loaded == {'Zebra AGRO': '192.168.1.50'}
