"""Operator forms distinguish registered rolls, free stock and measured remainder."""
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from flask import Flask, render_template

from app.services.lp01_service import Lp01Service


class Controls(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.inputs = {}
        self.options = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and 'name' in attrs:
            self.inputs[attrs['name']] = attrs
        if tag == 'option' and 'value' in attrs:
            self.options[attrs['value']] = attrs


def ui_app():
    app = Flask(__name__, template_folder=str(Path(__file__).parents[1] / 'templates'))
    app.jinja_env.globals['_'] = lambda text: text
    for endpoint in ('agro_folio_add_roll', 'agro_folio_rozliczenie', 'koniec_zlecenie'):
        app.add_url_rule('/' + endpoint, endpoint='production.' + endpoint, view_func=lambda: '')
    return app


def test_source_picker_does_not_offer_reserved_stock_as_free_pool():
    app = ui_app()
    with app.test_request_context('/'):
        html = render_template('agro/components/_folio_add_form.html',
            active_plan={'id': 328, 'status': 'w toku'}, active_rolls=[], data_planu=date.today(),
            available_packaging=[{'id': 65, 'nazwa': 'Biała', 'lokalizacja': 'R060403',
                'nr_palety': 'OPK-SOURCE', 'stan_magazynowy': 2399, 'unassigned_szt': 1389,
                'subrolls': [{'id': 5, 'nr_rolki': 1, 'kod_rolki': 'ROL-ONE', 'ilosc_szt': 450},
                             {'id': 7, 'nr_rolki': 3, 'kod_rolki': 'ROL-THREE', 'ilosc_szt': 560}]}])
    controls = Controls(html)
    assert controls.options['roll:5']['data-amount'] == '450'
    assert controls.options['roll:5']['data-fixed'] == '1'
    assert controls.options['stock:65']['data-amount'] == '1389'
    assert '0.842' not in html and 'METRY' not in html


def test_full_order_only_offers_replacement_not_third_prepared_roll():
    app = ui_app()
    with app.test_request_context('/'):
        html = render_template('agro/components/_folio_add_form.html',
            active_plan={'id': 328, 'status': 'w toku'},
            active_rolls=[{'is_prepared': False, 'stan_poczatkowy': 455}, {'is_prepared': True}],
            available_packaging=[], data_planu=date.today())
    controls = Controls(html)
    assert 'replace' in controls.options
    assert 'prepared' not in controls.options and 'active' not in controls.options


def test_order_close_requires_measured_remainder_but_releases_prepared_roll_in_full():
    app = ui_app()
    with app.test_request_context('/'):
        html = render_template('koniec_zlecenie.html', id=328, sekcja='Workowanie', linia='AGRO',
            produkt='Test', tonaz=1000, active_rolls_to_close=[
                {'link_id': 1, 'nazwa': 'Biała', 'stan_poczatkowy': 455,
                 'is_prepared': False, 'telemetry_available': False},
                {'link_id': 2, 'nazwa': 'Biała', 'stan_poczatkowy': 700, 'is_prepared': True}])
    controls = Controls(html)
    used = controls.inputs['pozostalo_szt_1']
    assert 'value' not in used and 'required' in used and used['max'] == '455'
    prepared = controls.inputs['pozostalo_szt_2']
    assert prepared['type'] == 'hidden' and prepared['value'] == '700'
    assert 'Brak aktualnej telemetrii' in html


def test_known_production_film_is_not_classified_as_other_material():
    assert Lp01Service._categorize_item('Biała', 'Taśma', is_film=True)[0] == 'Folia'
    assert Lp01Service._categorize_item('Etykieta biała', 'Rolka', is_film=True)[0] == 'Etykieta'


def test_lp01_archive_blocks_bagging_film_outside_order_settlement():
    from unittest.mock import MagicMock, patch
    conn = MagicMock()
    cursor = conn.cursor.return_value
    cursor.fetchone.side_effect = [
        {'id': 42, 'nazwa': 'Biała', 'typ_opakowania': 'Taśma', 'lokalizacja': 'LP01', 'stan_magazynowy': 180},
        None,
        (1,),
        None,
    ]
    with patch('app.services.lp01_service.get_db_connection', return_value=conn):
        ok, msg = Lp01Service.archive_lp01_item(42, item_type='Opakowanie', user_login='operator', consumed_qty=180)
    assert ok is False
    assert 'poza zleceniem jest zablokowana' in msg
    conn.commit.assert_not_called()
