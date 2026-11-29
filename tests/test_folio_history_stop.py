from pathlib import Path
from jinja2 import Environment


def render(history):
    template=Environment().from_string(Path('templates/agro/components/_folio_history_table.html').read_text(encoding='utf-8'))
    defaults=dict(opakowanie_nazwa='Biała',licznik_start=700,stan_przed=520,zuzyte_worki=0,pozostalo_na_rolce=0,straty_worki=0,created_at=None,autor_login='operator')
    return template.render(history=[dict(defaults,**row) for row in history],active_plan={'id':570},session={})


def test_loading_shows_its_own_closing_stop_and_open_roll_has_dash():
    result=render([dict(link_id=306,typ_zdarzenia='WSADZENIE',licznik_stop=0),dict(link_id=307,typ_zdarzenia='WSADZENIE',licznik_stop=0),dict(link_id=306,typ_zdarzenia='ZAMKNIECIE',licznik_stop=1240)])
    assert 'title="STOP z rozliczenia zamknięcia tej rolki">1240</td>' in result
    assert 'title="STOP nie został jeszcze zapisany — rolka nie jest zamknięta">—</td>' in result


def test_actual_zero_closing_boundary_is_preserved():
    result=render([dict(link_id=306,typ_zdarzenia='WSADZENIE',licznik_stop=0),dict(link_id=306,typ_zdarzenia='ZAMKNIECIE',licznik_stop=0)])
    assert 'title="STOP z rozliczenia zamknięcia tej rolki">0</td>' in result
