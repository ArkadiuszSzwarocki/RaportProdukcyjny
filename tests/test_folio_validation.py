"""Tests for AGRO foil settlement validation service, multi-week roll lifecycle, and routes."""
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.services.folio.folio_validation_service import FoilValidationService


class _FakeCursor:
    def __init__(self, handlers):
        self._handlers = handlers
        self._rows = []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        for pred, result in self._handlers:
            if pred(sql, params):
                self._rows = list(result) if isinstance(result, list) else [result]
                return
        self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = False
        self.closed = False

    def cursor(self, dictionary=False):
        return self._cursor

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


def test_evaluate_discrepancy_thresholds():
    # Within ±3 szt and ±1% -> ok
    status, pct = FoilValidationService._evaluate_discrepancy(2, 500, False, False)
    assert status == 'ok'
    assert pct == 0.4

    # Exactly 3 szt and <= 1% -> ok
    status, pct = FoilValidationService._evaluate_discrepancy(3, 400, False, False)
    assert status == 'ok'
    assert pct == 0.75

    # 4 szt (> 3) -> warn
    status, _ = FoilValidationService._evaluate_discrepancy(4, 1000, False, False)
    assert status == 'warn'

    # 2 szt on 100 (2% > 1%) -> warn
    status, pct = FoilValidationService._evaluate_discrepancy(2, 100, False, False)
    assert status == 'warn'
    assert pct == 2.0

    # Critical flag -> error regardless of small diff
    status, _ = FoilValidationService._evaluate_discrepancy(0, 500, True, False)
    assert status == 'error'

    # > 10 szt -> error
    status, _ = FoilValidationService._evaluate_discrepancy(12, 1000, False, False)
    assert status == 'error'


def test_roll_lifecycle_handles_multi_week_reuse_and_inventory(monkeypatch):
    t1_in = datetime(2026, 11, 1, 8, 0)
    t1_out = datetime(2026, 11, 1, 14, 0)
    t_inw = datetime(2026, 11, 10, 10, 0)
    t2_in = datetime(2026, 11, 20, 9, 0)
    t2_out = datetime(2026, 11, 20, 15, 0)

    handlers = [
        (lambda sql, p: 'FROM magazyn_tasmy_przeliczniki' in sql, [
            {'nazwa': 'Folia Mleko 20kg', 'waga_worka_kg': Decimal('0.100')},
        ]),
        (lambda sql, p: 'FROM magazyn_opakowania WHERE id' in sql, [
            {'id': 55, 'nr_palety': 'OPK000055', 'nazwa': 'Folia Mleko 20kg',
             'lokalizacja': 'LP01', 'stan_magazynowy': 170, 'nr_partii': 'P1'},
        ]),
        (lambda sql, p: 'FROM agro_plan_opakowania ap' in sql, [
            {'link_id': 101, 'plan_id': 10, 'stan_poczatkowy': 1000, 'is_active': 0,
             'licznik_start': 1000, 'mount_at': t1_in, 'data_planu': date(2026, 11, 1),
             'produkt': 'Mleko A', 'status_planu': 'zakonczone'},
            {'link_id': 202, 'plan_id': 20, 'stan_poczatkowy': 575, 'is_active': 0,
             'licznik_start': 5000, 'mount_at': t2_in, 'data_planu': date(2026, 11, 20),
             'produkt': 'Mleko B', 'status_planu': 'zakonczone'},
        ]),
        (lambda sql, p: 'FROM agro_workowanie_rozliczenie' in sql, [
            {'id': 1, 'link_id': 101, 'typ_zdarzenia': 'WSADZENIE', 'created_at': t1_in, 'autor_login': 'op1'},
            {'id': 2, 'link_id': 101, 'typ_zdarzenia': 'ZAMKNIECIE', 'created_at': t1_out,
             'licznik_start': 1000, 'licznik_stop': 1400, 'pozostalo_na_rolce': 600, 'autor_login': 'op1'},
            {'id': 3, 'link_id': 202, 'typ_zdarzenia': 'WSADZENIE', 'created_at': t2_in, 'autor_login': 'op2'},
            {'id': 4, 'link_id': 202, 'typ_zdarzenia': 'ZAMKNIECIE', 'created_at': t2_out,
             'licznik_start': 5000, 'licznik_stop': 5398, 'pozostalo_na_rolce': 170, 'autor_login': 'op2'},
        ]),
        (lambda sql, p: 'FROM folio_walidacja_potwierdzenia' in sql, [
            {'link_id': 202, 'system_szt': 575, 'potwierdzone_szt': 570, 'roznica_szt': -5,
             'potwierdzone_kg': 57.0, 'autor_login': 'op2'},
        ]),
        (lambda sql, p: 'FROM palety_historia' in sql, [
            {'id': 900, 'typ_ruchu': 'INWENTARYZACJA_KOREKTA', 'waga_przed': 600, 'waga_po': 575,
             'lokalizacja_przed': 'LP01', 'lokalizacja_po': 'LP01',
             'uzytkownik': 'lider1', 'data_ruchu': t_inw, 'uwagi': 'Inwentaryzacja okresowa'},
        ]),
        (lambda sql, p: 'FROM folio_walidacja_komentarze' in sql, []),
    ]
    cur = _FakeCursor(handlers)
    conn = _FakeConn(cur)
    monkeypatch.setattr('app.services.folio.folio_validation_service.get_db_connection', lambda: conn)
    monkeypatch.setattr('app.services.folio.folio_validation_service._get_live_mqtt_counter', lambda: 6000)

    lifecycle = FoilValidationService.get_roll_lifecycle(55)
    assert lifecycle is not None
    assert lifecycle['uses_count'] == 2
    assert lifecycle['continuity_gaps'] == 0
    assert lifecycle['total_inw_delta_szt'] == -25
    assert lifecycle['total_inw_delta_kg'] == -2.5
    assert lifecycle['total_mqtt_szt'] == 798
    assert lifecycle['total_mqtt_kg'] == 79.8
    assert lifecycle['total_mount_diff_szt'] == -5
    # Cycle 2 effective start is 570 (Variant B), remaining 170 -> physical used 400 vs MQTT 398 -> loss +2
    assert lifecycle['total_prod_loss_szt'] == 2
    assert lifecycle['total_prod_loss_kg'] == 0.2

    kinds = [ev['kind'] for ev in lifecycle['timeline']]
    assert kinds == ['cycle', 'inventory', 'cycle']
    assert lifecycle['timeline'][2]['continuity_status'] == 'inw_explained'
    assert lifecycle['timeline'][2]['gap_days'] == 18


def test_record_mount_confirmation_computes_szt_from_kg():
    handlers = [
        (lambda sql, p: 'FROM magazyn_tasmy_przeliczniki' in sql, [
            {'nazwa': 'Folia Test', 'waga_worka_kg': Decimal('0.100')},
        ]),
    ]
    cur = _FakeCursor(handlers)
    res = FoilValidationService.record_mount_confirmation(
        cur,
        link_id=77,
        plan_id=12,
        opakowanie_id=55,
        sscc='OPK000055',
        roll_name='Folia Test',
        system_szt=420,
        confirmed_szt=None,
        confirmed_kg=40.0,
        user_login='op1',
        uwagi='Zważono przed założeniem',
    )
    assert res is not None
    assert res['potwierdzone_szt'] == 400
    assert res['roznica_szt'] == -20
    assert res['roznica_kg'] == -2.0


def test_walidacja_route_role_access(monkeypatch):
    from pathlib import Path
    from flask import Blueprint, Flask
    from app.blueprints.production.folio import register_production_folio_routes

    app = Flask(__name__, template_folder=str(Path(__file__).parents[1] / 'templates'))
    app.secret_key = 'test-secret'
    app.config['TESTING'] = True
    app.jinja_env.globals['static_version'] = 'test'

    bp = Blueprint('production', __name__)
    register_production_folio_routes(bp, lambda: '/')
    app.register_blueprint(bp)

    monkeypatch.setattr(
        FoilValidationService,
        'get_validation_overview',
        staticmethod(lambda **kwargs: {
            'date_from': '2026-11-18', 'date_to': '2026-12-02', 'orders': [],
            'kpi': {'total_orders': 0, 'ok_count': 0, 'warn_count': 0, 'error_count': 0,
                    'verified_count': 0, 'total_mqtt_szt': 0, 'total_mqtt_kg': 0.0,
                    'total_strata_szt': 0, 'total_strata_kg': 0.0},
            'tolerance_szt': 3, 'tolerance_pct': 1.0,
        }),
    )
    monkeypatch.setattr(FoilValidationService, 'list_rolls_summary', staticmethod(lambda **kwargs: []))
    monkeypatch.setattr(
        'app.blueprints.production.folio.render_template',
        lambda tpl, **ctx: f"{tpl}|{ctx['tab']}|{ctx['overview']['tolerance_szt']}",
    )

    client = app.test_client()
    with client.session_transaction() as sess:
        sess['zalogowany'] = True
        sess['login'] = 'prac1'
        sess['rola'] = 'pracownik'
    assert client.get('/agro/folio/walidacja', headers={'Accept': 'application/json'}).status_code == 403

    with client.session_transaction() as sess:
        sess['zalogowany'] = True
        sess['login'] = 'lider1'
        sess['rola'] = 'lider'
    resp = client.get('/agro/folio/walidacja')
    assert resp.status_code == 200
    assert 'agro_folio_walidacja.html|orders|3' in resp.get_data(as_text=True)

    with client.session_transaction() as sess:
        sess['zalogowany'] = True
        sess['login'] = 'master1'
        sess['rola'] = 'masteradmin'
    assert client.get('/agro/folio/walidacja').status_code == 200
