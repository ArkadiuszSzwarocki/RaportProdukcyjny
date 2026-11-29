"""Stock conservation regressions, including opt-in tests on biblioteka_testowa.

ROLL_TEST_ENV_FILE selects credentials. Integration records stay in one outer
transaction and are rolled back; printing and machine telemetry are intercepted.
"""
import os
import uuid
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from app.dto.packaging_subroll_dto import SubrollDispatchCommand, SubrollReturnCommand
from app.repositories.packaging_subroll_repository import PackagingSubrollRepository as Rolls
from app.repositories.agro_opakowaniaplan_repository import AgroOpakowaniaPlanRepository as Legacy
from app.services.scanner.packaging_subroll_commands import PackagingSubrollCommands as Commands
from app.services.folio_service import FolioService


@pytest.mark.parametrize('engine', ['MyISAM', None])
def test_nontransactional_schema_is_rejected(engine):
    cur = MagicMock()
    cur.fetchone.return_value = {'engine': engine} if engine else None
    with pytest.raises(ValueError, match='InnoDB'):
        Rolls.require_transactional_storage(cur)
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)


@pytest.mark.parametrize('partial,quantity', [(True, 150), (False, 150), (False, 50), (True, float('nan'))])
def test_legacy_return_cannot_change_stock_quantity(partial, quantity):
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = {'stan_magazynowy': 100}
    with patch('app.repositories.agro_opakowaniaplan_repository.get_db_connection', return_value=conn), patch(
            'app.services.warehouse_v2_service.WarehouseV2Service.move_pallet') as move:
        ok, _, _ = Legacy.return_packaging_from_machine(10, quantity, 'MOP01', 'test', is_partial=partial)
    assert not ok
    move.assert_not_called()


def test_legacy_undo_never_recreates_consumed_film():
    with patch('app.repositories.agro_opakowaniaplan_repository.get_db_connection') as connect:
        assert not Legacy.undo_packaging_return(10, 'test')[0]
    connect.assert_not_called()


@pytest.mark.parametrize('reference', [0, 1, 2])
def test_packaging_delete_preserves_production_and_roll_references(reference):
    from app.repositories.agro_opakowania_repository import AgroOpakowaniaRepository
    conn = MagicMock()
    conn.cursor.return_value.fetchone.side_effect = [(10,), *([None] * reference), (99,)]
    with patch('app.repositories.agro_opakowania_repository.get_db_connection', return_value=conn):
        assert not AgroOpakowaniaRepository.delete_packaging(10)
    assert all(not call.args[0].startswith('DELETE') for call in conn.cursor.return_value.execute.call_args_list)
    conn.commit.assert_not_called()


def test_closure_undo_does_not_restore_consumed_quantity():
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = {
        'plan_id': 1, 'opakowanie_id': 2, 'link_id': 3,
        'stan_przed': 700, 'pozostalo_na_rolce': 100, 'straty_worki': 0,
    }
    with patch('app.services.folio_service.get_db_connection', return_value=conn):
        assert not FolioService.undo_close_roll(9, 'test')[0]
    assert all(call.args[0].lstrip().startswith('SELECT') for call in conn.cursor.return_value.execute.call_args_list)


@pytest.mark.parametrize('remaining', [None, '', 'invalid'])
def test_bad_close_form_does_not_consume_the_entire_roll(remaining):
    from flask import Flask, Blueprint
    from app.blueprints.production.folio import register_production_folio_routes
    app = Flask(__name__)
    app.secret_key = 'test'
    blueprint = Blueprint('production', __name__)
    register_production_folio_routes(blueprint, lambda: '/')
    app.register_blueprint(blueprint)
    view = app.view_functions['production.agro_folio_close_roll']
    while hasattr(view, '__wrapped__'):
        view = view.__wrapped__
    data = {'link_id': '1'}
    if remaining is not None:
        data['pozostalo_szt'] = remaining
    with app.test_request_context('/agro/folio/close_roll', method='POST', data=data), patch.object(FolioService, 'close_roll') as close:
        assert view().status_code == 302
    close.assert_not_called()


@pytest.mark.parametrize('change', [
    {'nr_partii': 'OTHER'}, {'data_przydatnosci': date(2030, 1, 1)}, {'is_blocked': 1},
])
def test_return_rejects_incompatible_or_blocked_mother(change):
    cur = MagicMock()
    source = {'id': 1, 'nazwa': 'Film', 'stan_magazynowy': 100, 'lokalizacja': 'LP01',
              'nr_partii': 'LOT', 'nr_palety': 'SOURCE'}
    mother = {**source, 'id': 2, 'lokalizacja': 'MOP01', 'nr_palety': 'MOTHER', **change}
    cur.fetchone.side_effect = [source, None, mother]
    with patch('app.services.folio.roll_origin.find_roll_origin', return_value={'source_id':2,'source_sscc':'MOTHER'}), patch('app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_protected_block', return_value=False):
        _, _, _, error = Commands._validate_lp01_return_pair(cur, SubrollReturnCommand(1, 2, 'test', 100))
    assert error
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)


@pytest.fixture
def real_rolls():
    env_path = os.getenv('ROLL_TEST_ENV_FILE')
    if not env_path:
        pytest.skip('Set ROLL_TEST_ENV_FILE to run rollback-only MariaDB tests')
    from dotenv import dotenv_values
    import mysql.connector
    from contextlib import ExitStack

    env = dotenv_values(env_path)
    raw = mysql.connector.connect(
        host=env['DB_HOST'], port=3307, user=env['DB_USER'], password=env['DB_PASSWORD'],
        database='biblioteka_testowa', use_pure=True, buffered=True, connection_timeout=5,
    )
    cur = raw.cursor(dictionary=True)
    cur.execute('SELECT DATABASE() AS db')
    assert cur.fetchone()['db'] == 'biblioteka_testowa'
    Rolls.require_transactional_storage(cur)
    token = uuid.uuid4().hex
    name = 'ROLL-REGRESSION-' + token
    try:
        cur.execute("INSERT INTO magazyn_opakowania (nazwa,stan_magazynowy,lokalizacja,nr_palety,nr_partii,typ_opakowania,linia) VALUES (%s,1000,'MOP01',%s,'TEST-LOT','Taśma','AGRO')", (name, 'TEST-' + token))
        parent = cur.lastrowid
        # These stock-cycle tests start the order at the fixture's global counter 100.
        # Zero-start late scans are exercised explicitly below.
        cur.execute("INSERT INTO plan_produkcji_agro (data_planu,sekcja,produkt,status,opakowanie_id,start_machine_counter) VALUES (CURRENT_DATE,'Workowanie',%s,'w toku',%s,100)", (name, parent))
        plan = cur.lastrowid
        from app.dto.packaging_subroll_dto import SubrollInsertSpec
        roll = Rolls.insert_subroll(cur, SubrollInsertSpec(parent, 'ROL-TEST-' + token, 1, 300))
        Rolls.insert_subroll(cur, SubrollInsertSpec(parent, 'ROL-OTHER-' + token, 2, 200))

        class Connection:
            def cursor(self, *args, **kwargs):
                return raw.cursor(*args, **kwargs)

            def commit(self):
                # The outer fixture owns all persistent changes.
                pass

            def rollback(self):
                cursor = raw.cursor()
                cursor.execute('ROLLBACK TO SAVEPOINT roll_operation')
                cursor.close()

            def close(self):
                pass

        proxy = Connection()
        counter = [100]
        with ExitStack() as stack:
            # Stock-cycle fixtures model one machine independently of existing user orders.
            stack.enter_context(patch('app.services.folio_assignment_service.require_single_consuming_order'))
            for target in ('app.db.get_db_connection', 'app.services.folio_assignment_service.get_db_connection',
                           'app.services.folio_service.get_db_connection',
                           'app.services.warehouse_v2_service.get_db_connection'):
                stack.enter_context(patch(target, return_value=proxy))
            stack.enter_context(patch('app.services.folio_service._get_mqtt_counter', side_effect=lambda: counter[0]))
            import time
            stack.enter_context(patch('app.services.mqtt_service.get_latest_data',side_effect=lambda: {
                'counter':counter[0],'simulated':True,'last_update':time.time()}))
            stack.enter_context(patch.object(FolioService, 'print_closed_roll_labels'))
            yield {'conn': raw, 'proxy':proxy, 'cur': cur, 'parent': parent, 'plan': plan, 'roll': roll, 'counter': counter}
    finally:
        raw.rollback()
        cur.close()
        raw.close()


def operation(state):
    state['cur'].execute('SAVEPOINT roll_operation')


def stock(state, item_id):
    state['cur'].execute('SELECT stan_magazynowy FROM magazyn_opakowania WHERE id=%s', (item_id,))
    return float(state['cur'].fetchone()['stan_magazynowy'])


def dispatch_and_close(state):
    operation(state)
    ok, message, result = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'], 'roll-regression', state['plan'], 'active'))
    assert ok, message
    lp_id = result['lp01_id']
    assert stock(state, state['parent']) == 700
    state['cur'].execute('SELECT id FROM agro_plan_opakowania WHERE opakowanie_id=%s', (lp_id,))
    link = state['cur'].fetchone()['id']
    state['counter'][0] = 350
    operation(state)
    ok, message = FolioService.close_roll(link, 50, 'roll-regression')
    assert ok, message
    assert stock(state, lp_id) == 50
    return lp_id


def test_real_roll_cycle_conserves_stock_and_nested_quantities(real_rolls):
    state = real_rolls
    lp_id = dispatch_and_close(state)
    operation(state)
    ok, message, _ = Commands.return_lp01_roll_to_mother(SubrollReturnCommand(
        lp_id, state['parent'], 'roll-regression', 50))
    assert ok, message
    assert stock(state, lp_id) == 0
    assert stock(state, state['parent']) == 750
    active = Rolls.list_active_by_parent(state['cur'], state['parent'])
    assert sum(row['ilosc_szt'] for row in active) == 250
    assert stock(state, state['parent']) - sum(row['ilosc_szt'] for row in active) == 500


def test_real_late_first_scan_includes_production_from_global_zero(real_rolls):
    state = real_rolls
    state['cur'].execute('UPDATE plan_produkcji_agro SET start_machine_counter=0 WHERE id=%s', (state['plan'],))
    state['counter'][0] = 250
    operation(state)
    ok, message, result = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'], 'roll-regression', state['plan'], 'active'))
    assert ok, message
    state['cur'].execute('SELECT id,licznik_start FROM agro_plan_opakowania WHERE opakowanie_id=%s', (result['lp01_id'],))
    link = state['cur'].fetchone()
    assert link['licznik_start'] == 0
    operation(state)
    ok, message = FolioService.close_roll(link['id'],50,'roll-regression')
    assert ok, message
    assert stock(state,result['lp01_id']) == 50
    state['cur'].execute("SELECT zuzyte_worki FROM agro_workowanie_rozliczenie WHERE link_id=%s AND typ_zdarzenia='ZAMKNIECIE'",(link['id'],))
    assert float(state['cur'].fetchone()['zuzyte_worki']) == 250


def test_real_late_swap_preserves_counter_continuity_and_stock(real_rolls):
    state = real_rolls
    operation(state)
    ok, message, first = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'],'roll-regression',state['plan'],'active'))
    assert ok, message
    state['cur'].execute("SELECT id FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s AND status='NA_PALECIE'",(state['parent'],))
    next_roll = state['cur'].fetchone()['id']
    state['counter'][0] = 445
    operation(state)
    ok, message, second = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        next_roll,'roll-regression',state['plan'],'replace',previous_remaining=0,
        replacement_at='400',replacement_reason='Wymieniono bez rejestracji'))
    assert ok, message
    assert stock(state,first['lp01_id']) == 0
    assert stock(state,state['parent']) == 500
    state['cur'].execute('SELECT id,licznik_start FROM agro_plan_opakowania WHERE opakowanie_id=%s',(second['lp01_id'],))
    link = state['cur'].fetchone()
    assert link['licznik_start'] == 400
    operation(state)
    ok, message = FolioService.close_roll(link['id'],155,'roll-regression')
    assert ok, message
    assert stock(state,second['lp01_id']) == 155
    state['cur'].execute("SELECT SUM(zuzyte_worki) AS used FROM agro_workowanie_rozliczenie WHERE plan_id=%s AND typ_zdarzenia='ZAMKNIECIE'",(state['plan'],))
    assert float(state['cur'].fetchone()['used']) == 345


def test_real_recover_first_missing_roll_then_register_actual_next_roll(real_rolls):
    state = real_rolls
    state['counter'][0] = 445  # Order began at 100; first 300-unit roll has already finished.
    operation(state)
    ok, message, first = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'],'roll-regression',state['plan'],'recover_first',
        recovery_reason='Pierwsza rolka założona bez skanu'))
    assert ok, message
    state['cur'].execute('SELECT licznik_start FROM agro_plan_opakowania WHERE opakowanie_id=%s',(first['lp01_id'],))
    assert state['cur'].fetchone()['licznik_start'] == 100
    state['cur'].execute("SELECT id FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s AND status='NA_PALECIE'",(state['parent'],))
    second_id = state['cur'].fetchone()['id']
    operation(state)
    ok, message, second = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        second_id,'roll-regression',state['plan'],'replace',previous_remaining=0,
        replacement_at='400',replacement_reason='Rejestracja pominiętej wymiany'))
    assert ok, message
    assert stock(state,first['lp01_id']) == 0
    state['cur'].execute('SELECT licznik_start FROM agro_plan_opakowania WHERE opakowanie_id=%s',(second['lp01_id'],))
    assert state['cur'].fetchone()['licznik_start'] == 400
    assert stock(state,state['parent']) == 500


def test_real_reusing_and_splitting_remainder_never_deducts_mother_twice(real_rolls):
    from app.services.folio_assignment_service import FolioAssignmentService
    from app.services.folio.roll_origin import find_roll_origin
    state=real_rolls
    lp_id=dispatch_and_close(state)  # 50 units remain on LP01; mother has 700.
    state['cur'].execute("SELECT COUNT(*) AS cnt FROM magazyn_ruch WHERE surowiec_id=%s AND typ_ruchu='POBRANIE_DO_PRODUKCJI'",(state['parent'],))
    before=state['cur'].fetchone()['cnt']
    operation(state)
    ok,message=FolioAssignmentService.assign(lp_id,state['plan'],20,'roll-regression',role='prepared')
    assert ok,message
    state['cur'].execute('SELECT opakowanie_id FROM agro_plan_opakowania WHERE plan_id=%s AND is_active=TRUE',(state['plan'],))
    split_id=state['cur'].fetchone()['opakowanie_id']
    assert stock(state,lp_id)==30 and stock(state,split_id)==20
    assert find_roll_origin(state['cur'],split_id)['source_id']==state['parent']
    operation(state)
    ok,message=FolioAssignmentService.assign(lp_id,state['plan'],30,'roll-regression',role='prepared')
    assert ok,message
    assert stock(state,lp_id)==30 and stock(state,state['parent'])==700
    state['cur'].execute("SELECT COUNT(*) AS cnt FROM magazyn_ruch WHERE surowiec_id=%s AND typ_ruchu='POBRANIE_DO_PRODUKCJI'",(state['parent'],))
    assert state['cur'].fetchone()['cnt']==before


def test_real_empty_mother_retains_rack_and_accepts_own_return(real_rolls):
    state=real_rolls
    state['cur'].execute('UPDATE magazyn_opakowania SET stan_magazynowy=500 WHERE id=%s',(state['parent'],))
    operation(state)
    ok,message,first=Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(state['roll'],'roll-regression'))
    assert ok,message
    state['cur'].execute("SELECT id FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s AND status='NA_PALECIE'",(state['parent'],))
    second=state['cur'].fetchone()['id']
    operation(state)
    assert Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(second,'roll-regression'))[0]
    assert stock(state,state['parent'])==0
    state['cur'].execute('SELECT lokalizacja FROM magazyn_opakowania WHERE id=%s',(state['parent'],))
    assert state['cur'].fetchone()['lokalizacja']=='MOP01'
    operation(state)
    ok,message,_=Commands.return_lp01_roll_to_mother(SubrollReturnCommand(
        first['lp01_id'],state['parent'],'roll-regression',75))
    assert ok,message
    assert stock(state,state['parent'])==75


def test_real_active_roll_cannot_be_consumed_or_changed_through_side_paths(real_rolls):
    from app.services.lp01_service import Lp01Service
    from app.repositories.agro_opakowania_repository import AgroOpakowaniaRepository
    from app.services.warehouse_v2.pallet_status_service import PalletStatusService
    state=real_rolls
    operation(state)
    ok,message,item=Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'],'roll-regression',state['plan'],'prepared'))
    assert ok,message
    item_id=item['lp01_id']
    with patch('app.services.lp01_service.get_db_connection',return_value=state['proxy']), patch(
            'app.repositories.agro_opakowania_repository.get_db_connection',return_value=state['proxy']), patch(
            'app.services.warehouse_v2.pallet_status_service.get_db_connection',return_value=state['proxy']):
        operation(state)
        assert not Lp01Service.archive_lp01_item(item_id,consumed_qty=100,user_login='roll-regression')[0]
        operation(state)
        with pytest.raises(ValueError,match='przypisana'):
            AgroOpakowaniaRepository.adjust_packaging_inventory(item_id,50,'roll-regression')
        operation(state)
        with pytest.raises(ValueError,match='przypisana'):
            AgroOpakowaniaRepository.edit_packaging(item_id,lokalizacja='MOP01')
        operation(state)
        assert not PalletStatusService.archive_pallet(item_id,'Opakowanie','roll-regression','AGRO')[0]
        assert stock(state,item_id)==300


def test_real_inventory_cannot_reduce_mother_below_registered_rolls(real_rolls):
    from app.repositories.agro_opakowania_repository import AgroOpakowaniaRepository
    state=real_rolls
    with patch('app.repositories.agro_opakowania_repository.get_db_connection',return_value=state['proxy']):
        operation(state)
        with pytest.raises(ValueError,match='sumy zapisanych rolek'):
            AgroOpakowaniaRepository.adjust_packaging_inventory(state['parent'],100,'roll-regression')
    assert stock(state,state['parent'])==1000


def test_real_machine_lock_serializes_independent_database_sessions(real_rolls):
    from dotenv import dotenv_values
    import mysql.connector
    from app.services.folio.machine_guard import acquire_machine,release_machine
    state=real_rolls
    env=dotenv_values(os.environ['ROLL_TEST_ENV_FILE'])
    second=mysql.connector.connect(host=env['DB_HOST'],port=3307,user=env['DB_USER'],
        password=env['DB_PASSWORD'],database='biblioteka_testowa',use_pure=True,buffered=True)
    cur=second.cursor()
    try:
        acquire_machine(state['conn'])
        cur.execute("SELECT GET_LOCK(CONCAT(DATABASE(),':agro-film-counter'),0)")
        assert cur.fetchone()[0] == 0
        release_machine(state['conn'])
        cur.execute("SELECT GET_LOCK(CONCAT(DATABASE(),':agro-film-counter'),0)")
        assert cur.fetchone()[0] == 1
    finally:
        release_machine(state['conn'])
        cur.execute("SELECT RELEASE_LOCK(CONCAT(DATABASE(),':agro-film-counter'))")
        cur.fetchone()
        cur.close()
        second.close()


def test_real_dispatch_failure_rolls_back_stock_link_and_status(real_rolls):
    state = real_rolls
    original = Rolls.mark_dispatched_to_lp01

    def fail_after_status(*args):
        original(*args)
        raise RuntimeError('forced failure after roll status update')

    operation(state)
    with patch.object(Rolls, 'mark_dispatched_to_lp01', side_effect=fail_after_status):
        ok, _, _ = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
            state['roll'], 'roll-regression', state['plan'], 'active'))
    assert not ok
    assert stock(state, state['parent']) == 1000
    assert Rolls.find_by_id(state['cur'], state['roll'])['status'] == 'NA_PALECIE'
    state['cur'].execute('SELECT COUNT(*) AS n FROM agro_plan_opakowania WHERE plan_id=%s', (state['plan'],))
    assert state['cur'].fetchone()['n'] == 0


def test_real_return_failure_rolls_back_new_subroll_and_both_stocks(real_rolls):
    state = real_rolls
    lp_id = dispatch_and_close(state)
    operation(state)
    with patch.object(Commands, '_log_return_history', side_effect=RuntimeError('forced history failure')):
        ok, _, _ = Commands.return_lp01_roll_to_mother(SubrollReturnCommand(
            lp_id, state['parent'], 'roll-regression', 50))
    assert not ok
    assert stock(state, lp_id) == 50
    assert stock(state, state['parent']) == 700
    assert len(Rolls.list_active_by_parent(state['cur'], state['parent'])) == 1


def test_real_no_plan_dispatch_cannot_issue_the_same_roll_twice(real_rolls):
    state = real_rolls
    operation(state)
    command = SubrollDispatchCommand(state['roll'], 'roll-regression')
    ok, message, first = Commands.dispatch_subroll_to_lp01(command)
    assert ok, message
    operation(state)
    assert not Commands.dispatch_subroll_to_lp01(command)[0]
    assert stock(state, state['parent']) == 700
    assert stock(state, first['lp01_id']) == 300


def test_real_generic_assignment_cannot_consume_registered_rolls(real_rolls):
    from app.services.folio_assignment_service import FolioAssignmentService
    state = real_rolls
    operation(state)
    ok, message = FolioAssignmentService.assign(state['parent'], state['plan'], 600, 'roll-regression')
    assert not ok and 'ROL' in message
    assert stock(state, state['parent']) == 1000


def test_real_scanner_move_cannot_return_an_assigned_roll(real_rolls):
    from app.services.warehouse_v2_service import WarehouseV2Service
    state = real_rolls
    operation(state)
    ok, message, result = Commands.dispatch_subroll_to_lp01(SubrollDispatchCommand(
        state['roll'], 'roll-regression', state['plan'], 'prepared'))
    assert ok, message
    operation(state)
    ok, message, _ = WarehouseV2Service.move_pallet(
        result['lp01_id'], 'Opakowanie', 'MOP01', 'roll-regression', linia='AGRO')
    assert not ok and 'Folia' in message
    assert stock(state, result['lp01_id']) == 300


def test_real_repeated_plan_dispatch_returns_the_same_roll_without_second_deduction(real_rolls):
    state = real_rolls
    cmd = SubrollDispatchCommand(state['roll'], 'roll-regression', state['plan'],
                                'prepared', request_key=str(uuid.uuid4()))
    operation(state)
    ok, message, first = Commands.dispatch_subroll_to_lp01(cmd)
    assert ok, message
    operation(state)
    ok, message, second = Commands.dispatch_subroll_to_lp01(cmd)
    assert ok, message
    assert first['lp01_id'] == second['lp01_id']
    assert stock(state, state['parent']) == 700



@pytest.mark.parametrize('actual,delta', [(430,-20),(450,0),(460,10)])
def test_real_confirmed_empty_swap_corrects_quantity_without_loss(real_rolls,actual,delta):
    from app.services.folio_assignment_service import FolioAssignmentService
    state=real_rolls
    state['cur'].execute('DELETE FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s',(state['parent'],))
    operation(state)
    assert FolioAssignmentService.assign(state['parent'],state['plan'],450,'operator',role='active')[0]
    operation(state)
    assert FolioAssignmentService.assign(state['parent'],state['plan'],450,'operator',role='prepared')[0]
    state['counter'][0]=100+actual
    rolls=FolioService.get_active_rolls(state['plan'])
    assert len(rolls)==2 and sum(r['is_prepared'] for r in rolls)==1
    used=next(r for r in rolls if not r['is_prepared'])
    prepared=next(r for r in rolls if r['is_prepared'])
    operation(state)
    ok,message=FolioAssignmentService.activate(prepared['link_id'],'operator',used['link_id'],0)
    assert ok,message
    rolls=FolioService.get_active_rolls(state['plan'])
    assert len(rolls)==1 and rolls[0]['licznik_start']==100+actual
    assert rolls[0]['live_zuzyte']==0
    assert stock(state,used['opakowanie_id'])==0
    assert stock(state,state['parent'])==100
    summary=FolioService.get_plan_folio_summary(state['plan'])
    assert summary['suma_strat']==0
    assert summary['suma_zuzyto']==actual
    assert summary['suma_pobranych']==900+delta
    state['cur'].execute('SELECT stan_poczatkowy FROM agro_plan_opakowania WHERE id=%s',(used['link_id'],))
    assert state['cur'].fetchone()['stan_poczatkowy']==450
    operation(state)
    assert not FolioAssignmentService.activate(prepared['link_id'],'operator',used['link_id'],0)[0]
    state['cur'].execute("SELECT COUNT(*) AS n FROM agro_workowanie_rozliczenie WHERE plan_id=%s AND typ_zdarzenia='ZAMKNIECIE'",(state['plan'],))
    assert state['cur'].fetchone()['n']==1
