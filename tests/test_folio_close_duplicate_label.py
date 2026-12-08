"""Tests for duplicate sub-roll label on LP01 dismount and kg/szt remaining conversion."""
from datetime import date
from decimal import Decimal

from app.services.folio_service import FolioService


class _MockCursor:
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

    def close(self):
        pass


class _MockConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, dictionary=False):
        return self._cursor

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def test_close_roll_prints_duplicate_subroll_label_with_same_sscc_and_mother_link(monkeypatch):
    handlers = [
        (lambda sql, p: 'FROM agro_plan_opakowania ap' in sql, [{
            'plan_id': 454, 'opakowanie_id': 284, 'stan_poczatkowy': 600.0,
            'licznik_start': 1000, 'opak_nazwa': 'Polmlek Pomarańczowy',
            'stan_na_maszynie': 600.0, 'opak_sscc': 'OPK000001796300939780',
            'subroll_id': 8, 'subroll_kod': 'ROL000179629683048562', 'subroll_nr': 1,
            'parent_sscc': 'OPK000001791538893835', 'parent_partia': 'PART-42',
            'parent_data_produkcji': date(2026, 11, 10),
            'parent_data_przydatnosci': date(2027, 11, 10),
            'waga_worka_kg': Decimal('0.152'),
        }]),
        (lambda sql, p: 'FROM plan_produkcji_agro WHERE id' in sql, [{
            'data_planu': date(2026, 12, 3), 'produkt': 'Polmlek 25kg',
        }]),
        (lambda sql, p: 'FROM magazyn_tasmy_przeliczniki' in sql, [{
            'nazwa': 'Polmlek Pomarańczowy', 'waga_worka_kg': Decimal('0.152'),
        }]),
        (lambda sql, p: 'FROM magazyn_opakowania_rolki WHERE lp01_opakowanie_id' in sql, [{
            'id': 8, 'parent_opakowanie_id': 175,
            'kod_rolki': 'ROL000179629683048562', 'nr_rolki': 1,
        }]),
        (lambda sql, p: 'FROM magazyn_opakowania WHERE id = %s LIMIT 1' in sql, [{
            'id': 175, 'nr_palety': 'OPK000001791538893835',
            'nr_partii': 'PART-42', 'data_produkcji': date(2026, 11, 10),
            'data_przydatnosci': date(2027, 11, 10), 'linia': 'AGRO',
        }]),
        (lambda sql, p: 'FROM drukarki' in sql, [{'ip': '10.0.0.10', 'nazwa': 'Zebra LP01'}]),
        (lambda sql, p: 'SELECT nr_palety, nr_partii, data_produkcji' in sql, [{
            'nr_palety': 'OPK000001796300939780', 'nr_partii': None,
            'data_produkcji': None, 'data_przydatnosci': None,
        }]),
    ]
    cur = _MockCursor(handlers)
    conn = _MockConn(cur)
    monkeypatch.setattr('app.services.folio_service._get_mqtt_counter', lambda: 1361)

    labels = []
    ok, err = FolioService.close_roll(
        link_id=50,
        pozostalo_szt=239,
        user_login='boczkmar',
        external_conn=conn,
        label_jobs=labels,
    )
    assert ok is True, err
    assert len(labels) == 1
    lbl, target_ip, target_name = labels[0]
    assert target_ip == '10.0.0.10'
    assert target_name == 'Zebra LP01'
    # Exact same SSCC as the mounted sub-roll, NOT the temporary OPK number
    assert lbl['nr_palety'] == 'ROL000179629683048562'
    assert lbl['sscc'] == 'ROL000179629683048562'
    assert lbl['nr_rolki'] == 1
    assert 'OPK000001791538893835' in lbl['partia']
    assert 'PART-42' in lbl['partia']
    assert lbl['data'] == '10.11.2026'
    assert lbl['termin'] == '10.11.2027'
    assert lbl['ilosc'] == 239.0
    assert lbl['weight_kg'] == round(239 * 0.152, 3)

    # Verify sub-roll table updated and history records ROL + mother SSCC
    subroll_updates = [p for sql, p in cur.executed if 'UPDATE magazyn_opakowania_rolki' in sql]
    assert subroll_updates and subroll_updates[0][0] == 239

    hist_inserts = [p for sql, p in cur.executed if 'INSERT INTO palety_historia' in sql]
    assert hist_inserts
    assert hist_inserts[0][1] == 'ROL000179629683048562'
    assert 'OPK000001791538893835' in hist_inserts[0][4]


def test_resolve_remaining_pieces_supports_kg_and_szt():
    handlers = [
        (lambda sql, p: 'FROM agro_plan_opakowania ap' in sql, [{'nazwa': 'Polmlek Pomarańczowy'}]),
        (lambda sql, p: 'FROM magazyn_tasmy_przeliczniki' in sql, [{'waga_worka_kg': Decimal('0.152')}]),
    ]
    conn = _MockConn(_MockCursor(handlers))
    assert FolioService.resolve_remaining_pieces(50, '239', None, 'szt', external_conn=conn) == 239.0
    assert FolioService.resolve_remaining_pieces(50, '', '36.328', 'kg', external_conn=conn) == 239.0
    assert FolioService.resolve_remaining_pieces(50, '999', '15.2', 'kg', external_conn=conn) == 100.0
