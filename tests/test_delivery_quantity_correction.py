# cspell:words sscc zarzad masteradmin korekta ilosci dostawy
import json

from flask import Flask
import pytest

from app.blueprints.magazyn_dostawy import magazyn_dostawy_bp
from app.services.magazyn_dostawy.commands import delivery_correction_service as dcs_mod
from app.services.magazyn_dostawy.commands.delivery_correction_service import DeliveryCorrectionService


class _FakeCursor:
    def __init__(self, state):
        self.state = state
        self._last_row = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        sql_norm = ' '.join(sql.split())
        self.rowcount = 0
        self._last_row = None

        if sql_norm.startswith('SELECT id, linia, status, items, order_ref, supplier FROM magazyn_dostawy'):
            self._last_row = dict(self.state['dostawa']) if self.state.get('dostawa') else None
        elif sql_norm.startswith('SELECT linia FROM magazyn_dostawy'):
            self._last_row = {'linia': self.state['dostawa']['linia']} if self.state.get('dostawa') else None
        elif sql_norm.startswith('SELECT id, nr_palety, stan_magazynowy AS current_qty, lokalizacja FROM magazyn_opakowania'):
            pallet = self.state.get('pallet')
            if pallet and (
                (params and pallet['id'] == params[0])
                or (params and pallet['nr_palety'] == params[0])
            ):
                self._last_row = {
                    'id': pallet['id'],
                    'nr_palety': pallet['nr_palety'],
                    'current_qty': pallet['stan_magazynowy'],
                    'lokalizacja': pallet['lokalizacja'],
                }
        elif sql_norm.startswith('UPDATE magazyn_opakowania SET stan_magazynowy = %s WHERE id = %s'):
            self.state['pallet']['stan_magazynowy'] = params[0]
            self.rowcount = 1
        elif sql_norm.startswith('INSERT INTO palety_historia'):
            self.state['history'].append(params)
            self.rowcount = 1
        elif sql_norm.startswith('UPDATE magazyn_dostawy SET items = %s WHERE id = %s'):
            self.state['dostawa']['items'] = params[0]
            self.rowcount = 1

    def fetchone(self):
        return self._last_row

    def close(self):
        pass


class _FakeConn:
    def __init__(self, state):
        self.state = state
        self.committed = False
        self.rolled_back = False

    def cursor(self, dictionary=False):
        return _FakeCursor(self.state)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


def _sample_state(pallet_stock=16000.0, status='COMPLETED', rejected=False):
    items = [{
        'id': 'item_0_1797578196',
        'productName': 'Etykieta Biała',
        'quantity': 16000,
        'unitsPerPallet': 16000,
        'unit': 'szt',
        'packageForm': 'packaging',
        'nr_palety': 'OPK000001797578278223',
        'sourceTable': 'magazyn_opakowania',
        'sourcePalletId': 329,
        'accepted': True,
        'rejected': rejected,
        'lokalizacja_przyjecia': 'R090303',
    }]
    return {
        'dostawa': {
            'id': 'ba5ddc54-8455-4f59',
            'linia': 'ALL',
            'status': status,
            'order_ref': '16,12,2026',
            'supplier': 'VE',
            'items': json.dumps(items),
        },
        'pallet': {
            'id': 329,
            'nr_palety': 'OPK000001797578278223',
            'stan_magazynowy': pallet_stock,
            'lokalizacja': 'R090303',
        },
        'history': [],
    }


def test_correct_completed_delivery_updates_delivery_pallet_and_history(monkeypatch):
    state = _sample_state(pallet_stock=16000.0)
    conn = _FakeConn(state)
    monkeypatch.setattr(dcs_mod, 'get_db_connection', lambda: conn)

    ok, res = DeliveryCorrectionService.correct_item_quantity(
        'ba5ddc54-8455-4f59',
        14000,
        item_id='item_0_1797578196',
        reason='Mniejsza ilość przy rozkładaniu',
        login='szwarark',
    )

    assert ok is True
    assert conn.committed is True
    assert res['old_qty'] == 16000.0
    assert res['new_qty'] == 14000.0
    assert res['pallet_updated'] is True
    assert res['pallet_old_stock'] == 16000.0
    assert res['pallet_new_stock'] == 14000.0
    assert state['pallet']['stan_magazynowy'] == 14000.0

    updated_items = json.loads(state['dostawa']['items'])
    assert updated_items[0]['quantity'] == 14000
    assert updated_items[0]['unitsPerPallet'] == 14000
    assert len(updated_items[0]['quantity_corrections']) == 1
    assert updated_items[0]['quantity_corrections'][0]['reason'] == 'Mniejsza ilość przy rozkładaniu'
    assert len(state['history']) == 1


def test_correct_delivery_applies_delta_when_pallet_partially_consumed(monkeypatch):
    state = _sample_state(pallet_stock=15500.0)
    conn = _FakeConn(state)
    monkeypatch.setattr(dcs_mod, 'get_db_connection', lambda: conn)

    ok, res = DeliveryCorrectionService.correct_item_quantity(
        'ba5ddc54-8455-4f59',
        14000,
        item_index=0,
        login='szwarark',
    )

    assert ok is True
    assert res['delta'] == -2000.0
    assert state['pallet']['stan_magazynowy'] == 13500.0


def test_correct_delivery_blocks_negative_warehouse_stock(monkeypatch):
    state = _sample_state(pallet_stock=1000.0)
    conn = _FakeConn(state)
    monkeypatch.setattr(dcs_mod, 'get_db_connection', lambda: conn)

    ok, res = DeliveryCorrectionService.correct_item_quantity(
        'ba5ddc54-8455-4f59',
        14000,
        item_index=0,
        login='szwarark',
    )

    assert ok is False
    assert conn.rolled_back is True
    assert conn.committed is False
    assert 'stan palety' in res['error'].lower()
    assert state['pallet']['stan_magazynowy'] == 1000.0


def test_correct_delivery_rejects_cancelled_and_invalid_values(monkeypatch):
    state = _sample_state(status='CANCELLED')
    conn = _FakeConn(state)
    monkeypatch.setattr(dcs_mod, 'get_db_connection', lambda: conn)

    ok, res = DeliveryCorrectionService.correct_item_quantity('ba5ddc54-8455-4f59', 12000, item_index=0)
    assert ok is False
    assert 'anulowanej' in res['error'].lower()

    ok_zero, _ = DeliveryCorrectionService.correct_item_quantity('ba5ddc54-8455-4f59', 0, item_index=0)
    assert ok_zero is False


@pytest.mark.parametrize('role,expected_status', [
    ('pracownik', 403),
    ('magazynier', 403),
    ('lider', 403),
    ('admin', 200),
    ('masteradmin', 200),
    ('zarzad', 200),
])
def test_api_korekta_ilosci_role_enforcement(monkeypatch, role, expected_status):
    app = Flask(__name__)
    app.secret_key = 'test-secret'
    app.config['TESTING'] = True
    app.register_blueprint(magazyn_dostawy_bp)
    state = _sample_state(pallet_stock=16000.0)

    import app.core.logistics_permissions as lp_mod
    monkeypatch.setattr(lp_mod, 'get_db_connection', lambda: _FakeConn(state))
    monkeypatch.setattr(dcs_mod, 'get_db_connection', lambda: _FakeConn(state))

    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess['zalogowany'] = True
            sess['user_id'] = 1
            sess['login'] = 'tester'
            sess['rola'] = role

        resp = client.post(
            '/magazyn-dostawy/api/korekta-ilosci/ba5ddc54-8455-4f59',
            json={'item_index': 0, 'new_quantity': 14500, 'reason': 'Test'},
        )
        assert resp.status_code == expected_status
        if expected_status == 200:
            body = resp.get_json()
            assert body['success'] is True
            assert body['pallet_new_stock'] == 14500.0
