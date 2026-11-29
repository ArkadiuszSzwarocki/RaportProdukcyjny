"""Regressions found by following complete film cycles rather than isolated forms."""
import time
from unittest.mock import MagicMock, patch
import pytest
from app.services.folio_service import FolioService, _get_mqtt_counter
from app.dto.folio_events import FoilSourceSnapshot, FoilRollTarget, FoilWithdrawalEvent
from app.services.folio.folio_ledger_writer import FolioLedgerWriter


def test_missing_counter_is_not_usable_zero_for_writes():
    with patch('app.services.mqtt_service.get_latest_data',return_value={
            'counter':0,'last_update':0,'broker_connected':False}):
        with pytest.raises(ValueError,match='Brak aktualnego'):
            _get_mqtt_counter()


def test_display_survives_missing_counter_and_marks_remaining_unknown():
    conn=MagicMock()
    conn.cursor.return_value.fetchall.return_value=[{
        'link_id':1,'plan_id':2,'opakowanie_id':3,'stan_poczatkowy':455,
        'licznik_start':0,'source_metadata':'[]'}]
    with patch('app.services.mqtt_service.get_latest_data',return_value={
            'counter':0,'broker_connected':False,'last_update':0}):
        roll=FolioService.get_active_rolls(2,external_conn=conn)[0]
    assert roll['current_counter'] is None
    assert roll['available_remaining_szt'] is None
    assert not roll['telemetry_available']


def test_counter_reset_does_not_report_entire_roll_as_available():
    conn=MagicMock()
    conn.cursor.return_value.fetchall.return_value=[{
        'link_id':1,'plan_id':2,'opakowanie_id':3,'stan_poczatkowy':455,
        'licznik_start':1000,'source_metadata':'{}'}]
    with patch('app.services.mqtt_service.get_latest_data',return_value={
            'counter':10,'broker_connected':True,'last_update':time.time()}):
        roll=FolioService.get_active_rolls(2,external_conn=conn)[0]
    assert not roll['telemetry_available']
    assert roll['available_remaining_szt'] is None


def test_reusing_lp01_roll_keeps_origin_without_second_warehouse_deduction():
    cur=MagicMock()
    event=FoilWithdrawalEvent(
        source=FoilSourceSnapshot(160,'CHILD','Film','LP01',50,50),
        roll=FoilRollTarget(160,'CHILD',50),plan_id=328,link_id=68,user_login='operator',
        origin_source_id=65,origin_source_sscc='MOTHER')
    FolioLedgerWriter.record_foil_withdrawal(cur,event)
    assert event.reused_lp01_roll
    assert not any('POBRANIE_DO_PRODUKCJI' in call.args[0] for call in cur.execute.call_args_list)
    import json
    entry=next(call.args[1] for call in cur.execute.call_args_list if 'POBRANIE_NA_MASZYNE' in call.args[0])
    assert json.loads(entry[-1])['source_id'] == 65


def test_splitting_lp01_remainder_deducts_child_not_mother_in_ledger():
    cur=MagicMock()
    event=FoilWithdrawalEvent(
        source=FoilSourceSnapshot(160,'CHILD','Film','LP01',50,30),
        roll=FoilRollTarget(170,'NEW-CHILD',20),plan_id=328,link_id=68,user_login='operator',
        origin_source_id=65,origin_source_sscc='MOTHER')
    FolioLedgerWriter.record_foil_withdrawal(cur,event)
    physical=next(call.args[1] for call in cur.execute.call_args_list if 'POBRANIE_DO_PRODUKCJI' in call.args[0])
    assert physical[0] == 160 and physical[3:5] == (-20.0,30.0)
