# cspell:words sscc zarzad masteradmin podzialu scalenie rolka
from flask import Flask
import pytest

from app.blueprints.agro_warehouse.blueprint import agro_warehouse_bp
from app.services import lp01_service as lp01_mod
from app.services.lp01_service import Lp01Service


class _FakeCursor:
    def __init__(self, state):
        self.state = state
        self._row = None

    def execute(self, sql, params=None):
        sql_norm = ' '.join(sql.split())
        self._row = None

        if sql_norm.startswith('SELECT * FROM magazyn_opakowania WHERE id = %s FOR UPDATE'):
            self._row = dict(self.state['child']) if self.state['child']['id'] == params[0] else None
        elif sql_norm.startswith('SELECT * FROM magazyn_opakowania WHERE UPPER(nr_palety) = %s'):
            if self.state.get('mother') and self.state['mother']['nr_palety'].upper() == str(params[0]).upper():
                self._row = dict(self.state['mother'])
        elif sql_norm.startswith('SELECT id FROM agro_plan_opakowania WHERE opakowanie_id = %s'):
            self._row = {'id': 99} if self.state.get('used_in_order') else None
        elif sql_norm.startswith('SELECT id FROM magazyn_palety_blokady') or 'blokady' in sql_norm.lower():
            self._row = None
        elif sql_norm.startswith('UPDATE magazyn_opakowania SET stan_magazynowy = %s, updated_at = NOW() WHERE id = %s'):
            self.state['mother']['stan_magazynowy'] = params[0]
        elif sql_norm.startswith("UPDATE magazyn_opakowania SET stan_magazynowy = 0, lokalizacja = 'ARCHIWUM'"):
            self.state['child']['stan_magazynowy'] = 0
            self.state['child']['lokalizacja'] = 'ARCHIWUM'
        elif sql_norm.startswith('UPDATE magazyn_opakowania_rolki'):
            self.state['subroll_updated'] = True
        elif sql_norm.startswith('INSERT INTO palety_historia'):
            self.state['history'].append(params)

    def fetchone(self):
        return self._row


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


def _make_state(used_in_order=False, mother_name='Milk Ziel-Żółty'):
    return {
        'child': {
            'id': 331,
            'nr_palety': 'OPK000001797585396266',
            'nazwa': 'Milk Ziel-Żółty',
            'stan_magazynowy': 98.0,
            'lokalizacja': 'LP01',
            'is_blocked': 0,
        },
        'mother': {
            'id': 55,
            'nr_palety': 'OPK080520268220992018',
            'nazwa': mother_name,
            'stan_magazynowy': 4239.0,
            'lokalizacja': 'R060503',
            'is_blocked': 0,
        },
        'used_in_order': used_in_order,
        'history': [],
        'subroll_updated': False,
    }


def test_cancel_split_and_merge_to_mother_success(monkeypatch):
    state = _make_state()
    conn = _FakeConn(state)
    monkeypatch.setattr(lp01_mod, 'get_db_connection', lambda: conn)
    monkeypatch.setattr(
        'app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_quality_or_manual_block',
        lambda cur, nr: False,
    )

    ok, msg = Lp01Service.cancel_split_and_merge_to_mother(
        item_id=331,
        mother_sscc='OPK080520268220992018',
        user_login='szwarark',
    )

    assert ok is True
    assert conn.committed is True
    assert state['mother']['stan_magazynowy'] == 4337.0
    assert state['child']['stan_magazynowy'] == 0
    assert state['child']['lokalizacja'] == 'ARCHIWUM'
    assert len(state['history']) == 2
    assert '4337' in msg


def test_cancel_split_blocks_roll_already_used_in_order(monkeypatch):
    state = _make_state(used_in_order=True)
    conn = _FakeConn(state)
    monkeypatch.setattr(lp01_mod, 'get_db_connection', lambda: conn)
    monkeypatch.setattr(
        'app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_quality_or_manual_block',
        lambda cur, nr: False,
    )

    ok, msg = Lp01Service.cancel_split_and_merge_to_mother(
        item_id=331,
        mother_sscc='OPK080520268220992018',
        user_login='szwarark',
    )

    assert ok is False
    assert conn.committed is False
    assert state['mother']['stan_magazynowy'] == 4239.0
    assert 'zlecenia' in msg.lower()


def test_cancel_split_blocks_mismatched_product_name(monkeypatch):
    state = _make_state(mother_name='Inna Folia')
    conn = _FakeConn(state)
    monkeypatch.setattr(lp01_mod, 'get_db_connection', lambda: conn)
    monkeypatch.setattr(
        'app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_quality_or_manual_block',
        lambda cur, nr: False,
    )

    ok, msg = Lp01Service.cancel_split_and_merge_to_mother(
        item_id=331,
        mother_sscc='OPK080520268220992018',
        user_login='szwarark',
    )

    assert ok is False
    assert 'niezgodność' in msg.lower()


@pytest.mark.parametrize('role,expected_status', [
    ('pracownik', 403),
    ('magazynier', 403),
    ('lider', 200),
    ('admin', 200),
    ('masteradmin', 200),
])
def test_api_lp01_merge_to_mother_role_enforcement(monkeypatch, role, expected_status):
    app = Flask(__name__)
    app.secret_key = 'test-secret'
    app.config['TESTING'] = True
    app.register_blueprint(agro_warehouse_bp)

    monkeypatch.setattr(
        Lp01Service,
        'cancel_split_and_merge_to_mother',
        staticmethod(lambda **kwargs: (True, 'Scalono')),
    )

    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess['zalogowany'] = True
            sess['user_id'] = 1
            sess['login'] = 'tester'
            sess['rola'] = role

        resp = client.post(
            '/api/lp01/merge-to-mother',
            json={'id': 331, 'mother_sscc': 'OPK080520268220992018'},
        )
        assert resp.status_code == expected_status
