"""Real stock never grows to match an excessive machine count."""
from unittest.mock import MagicMock, patch

import pytest

from app.services.folio.roll_replacement import replacement_counter
from app.services.folio_service import FolioService
from app.services.folio_assignment_service import FolioAssignmentService


@pytest.mark.parametrize('boundary,reason,amount', [
    (501, 'spóźniona wymiana', 450), (-1, 'spóźniona wymiana', 450),
    ('nan', 'spóźniona wymiana', 450), (455.5, 'spóźniona wymiana', 450),
    (455, '', 450), (0, 'spóźniona wymiana', 450),
])
def test_invalid_replacement_boundary_rejected(boundary, reason, amount):
    with pytest.raises(ValueError):
        replacement_counter(500, boundary, reason, amount=amount)


def test_late_boundary_preserves_45_bags_for_next_roll():
    assert replacement_counter(500, 455, 'Wymiana bez rejestracji', amount=450) == 455
    assert replacement_counter(500) == 500


def closure_connection(start=0):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchone.side_effect = [
        {'plan_id': 328, 'opakowanie_id': 160, 'stan_poczatkowy': 455,
         'licznik_start': start, 'opak_nazwa': 'Biała'},
        {'data_planu': '2026-11-27', 'produkt': 'Mleko'},
    ]
    return conn, cur


def test_500_from_455_blocks_before_any_write():
    conn, cur = closure_connection()
    with patch('app.services.folio_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=500):
        ok, error = FolioService.close_roll(68, 0, 'operator')
    assert not ok and '500' in error and '455' in error
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)
    conn.commit.assert_not_called()
    conn.rollback.assert_called_once()


def test_455_minus_250_cannot_be_closed_with_400_remaining():
    conn, cur = closure_connection()
    with patch('app.services.folio_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=250):
        ok, error = FolioService.close_roll(68,400,'operator')
    assert not ok and '250' in error and '55' in error
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)
    conn.commit.assert_not_called()


def test_live_reservation_reduces_available_remainder_without_writing_stock():
    import time
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = [{'link_id':68,'plan_id':328,'opakowanie_id':160,
        'stan_poczatkowy':455,'licznik_start':0,'source_metadata':'{}'}]
    with patch('app.services.folio_service._get_mqtt_counter',return_value=250), patch(
            'app.services.mqtt_service.get_latest_data',return_value={
                'counter':250,'simulated':True,'last_update':time.time()}):
        roll = FolioService.get_active_rolls(328,external_conn=conn)[0]
    assert roll['reserved_szt'] == 250
    assert roll['available_remaining_szt'] == 205
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)
    conn.commit.assert_not_called()


@pytest.mark.parametrize('counter_error', [False, True])
def test_resolved_closure_records_only_455_physical_units(counter_error):
    conn, cur = closure_connection()
    kwargs = {'counter_error_reason': 'Sprawdzono: 45 fałszywych impulsów'} if counter_error else {'custom_licznik_stop': 455}
    with patch('app.services.folio_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=500), patch(
            'app.services.folio_service.FolioLedgerWriter.record_foil_closure'):
        ok, error = FolioService.close_roll(68, 0, 'lider', **kwargs)
    assert ok, error
    history = next(call.args[1] for call in cur.execute.call_args_list
                   if 'INSERT INTO agro_workowanie_rozliczenie' in call.args[0])
    assert history[5:10] == (455.0, 455.0, 0.0, 0, 0.0)
    assert history[11:13] == (0, 500 if counter_error else 455)
    if counter_error:
        audit = next(call.args[1] for call in cur.execute.call_args_list
                     if 'INSERT INTO magazyn_agro_ruch' in call.args[0])
        assert '45' in audit[-1] and 'fałszywych impulsów' in audit[-1]
    conn.commit.assert_called_once()


def test_remaining_on_roll_also_participates_in_discrepancy_check():
    conn, cur = closure_connection()
    with patch('app.services.folio_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=450):
        ok, error = FolioService.close_roll(68, 10, 'operator')
    assert not ok and '445' in error
    conn.commit.assert_not_called()


@pytest.mark.parametrize('boundary', [455, 555])
def test_late_prepared_swap_uses_one_shared_counter_boundary(boundary):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchone.side_effect = [{'plan_id':328}, {'status':'w toku'}]
    cur.fetchall.return_value = [
        {'id':68, 'licznik_start':boundary-455, 'stan_poczatkowy':455},
        {'id':69, 'licznik_start':None, 'stan_poczatkowy':450},
    ]
    with patch('app.services.folio_assignment_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=boundary+45), patch.object(
            FolioService, 'close_roll', return_value=(True,None)) as close, patch.object(
            FolioService, 'print_closed_roll_labels'):
        ok, error = FolioAssignmentService.activate(69, 'operator', 68, 0,
            replacement_at=boundary, replacement_reason='Wymieniono bez rejestracji')
    assert ok, error
    assert close.call_args.kwargs['custom_licznik_stop'] == boundary
    assert close.call_args.kwargs['external_conn'] is conn
    assert any(call.args[1] == (boundary,69) for call in cur.execute.call_args_list)
    assert any('Wymieniono bez rejestracji' in str(call.args) for call in cur.execute.call_args_list)
    assert not any('UPDATE magazyn_opakowania' in call.args[0] for call in cur.execute.call_args_list)
    conn.commit.assert_called_once()


def test_failed_late_swap_rolls_back_and_never_activates_next_roll():
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchone.side_effect = [{'plan_id':328}, {'status':'w toku'}]
    cur.fetchall.return_value = [
        {'id':68,'licznik_start':0,'stan_poczatkowy':455},
        {'id':69,'licznik_start':None,'stan_poczatkowy':450}]
    with patch('app.services.folio_assignment_service.get_db_connection', return_value=conn), patch(
            'app.services.folio_service._get_mqtt_counter', return_value=500), patch.object(
            FolioService, 'close_roll', return_value=(False,'Rozbieżność')):
        assert not FolioAssignmentService.activate(69,'operator',68,0,
            replacement_at=455,replacement_reason='Wymieniono bez rejestracji')[0]
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    assert all(call.args[0].startswith('SELECT') for call in cur.execute.call_args_list)


@pytest.mark.parametrize('role,reason,allowed', [
    ('pracownik','Sprawdzono: fałszywe impulsy',False),
    ('lider','',False), ('lider','Sprawdzono: fałszywe impulsy',True),
])
def test_only_leader_can_confirm_counter_error_with_reason(role,reason,allowed):
    from flask import Blueprint, Flask
    from app.blueprints.production.folio import register_production_folio_routes
    app = Flask(__name__)
    app.secret_key = 'unit-test'
    bp = Blueprint('production',__name__)
    register_production_folio_routes(bp,lambda: None)
    app.register_blueprint(bp)
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(zalogowany=True,rola=role,login='tester')
    with patch.object(FolioService,'close_roll',return_value=(True,None)) as close:
        result = client.post('/agro/folio/close_roll',data={
            'link_id':68,'plan_id':328,'pozostalo_szt':0,
            'confirm_counter_error':'1','counter_error_reason':reason,
            'licznik_start':'9999','licznik_stop':'9999'})
    assert result.status_code == 302
    assert close.called is allowed
    if allowed:
        assert close.call_args.kwargs['counter_error_reason'] == reason
        assert 'custom_licznik_start' not in close.call_args.kwargs
        assert 'custom_licznik_stop' not in close.call_args.kwargs


def test_counter_exception_does_not_make_500_pallet_bags_covered_by_455_film():
    from app.services.folio.folio_queries import FolioQueries
    with patch.object(FolioQueries,'get_plan_produced_bags',return_value={
            'requires_foil':True,'expected_bags':500,'palety_kg':10000}), patch.object(
            FolioQueries,'get_settled_foil_totals',return_value={'suma_zuzyto':455}):
        ok, error, metrics = FolioQueries.validate_plan_foil_coverage(MagicMock(),328)
    assert not ok and metrics['missing_bags'] == 45


def test_live_counter_is_not_reported_as_settled_usage_or_automatic_losses():
    from flask import Blueprint, Flask
    from app.blueprints.production.folio import register_production_folio_routes
    app = Flask(__name__)
    app.secret_key = 'unit-test'
    bp = Blueprint('production',__name__)
    register_production_folio_routes(bp,lambda: None)
    app.register_blueprint(bp)
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = {'id':328,'status':'w toku'}
    settled = {'suma_pobranych':455,'suma_zuzyto':0,'suma_strat':0,'suma_pozostalo':0}
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(zalogowany=True,rola='pracownik')
    with patch('app.blueprints.production.folio.get_db_connection',return_value=conn), patch.object(
            FolioService,'get_active_rolls',return_value=[{'link_id':68,'live_zuzyte':500,'counter_excess':45}]), patch.object(
            FolioService,'get_plan_folio_history',return_value=[]), patch.object(
            FolioService,'get_plan_folio_summary',return_value=settled), patch(
            'app.blueprints.production.folio.FolioQueries.get_plan_produced_bags',return_value={
                'palety_count':1,'palety_kg':1000,'bag_kg':20,'expected_bags':50}), patch(
            'app.blueprints.production.folio.FolioQueries.get_available_foil_for_plan',return_value=[]), patch(
            'app.blueprints.production.folio.render_template',return_value='ok') as render:
        assert client.get('/agro/folio?plan_id=328').status_code == 200
    assert render.call_args.kwargs['summary']['suma_zuzyto'] == 0
    assert render.call_args.kwargs['summary']['suma_strat'] == 0
