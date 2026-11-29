"""Prepared rolls only start at the operator-confirmed boundary."""
from unittest.mock import MagicMock, patch
import pytest
from app.services.folio_assignment_service import FolioAssignmentService
from app.services.folio_service import FolioService

@pytest.mark.parametrize('current', [430,450,460,700])
def test_confirmed_swap_uses_real_boundary_and_requests_empty_reconciliation(current):
    conn=MagicMock();cur=conn.cursor.return_value
    cur.fetchone.side_effect=[{'plan_id':328},{'status':'w toku','start_machine_counter':0}]
    cur.fetchall.return_value=[{'id':68,'licznik_start':0,'stan_poczatkowy':450}, {'id':233,'licznik_start':None,'stan_poczatkowy':500}]
    with patch('app.services.folio_assignment_service.get_db_connection',return_value=conn), patch('app.services.folio_assignment_service.require_single_consuming_order'), patch('app.services.folio_service._get_mqtt_counter',return_value=current), patch.object(FolioService,'close_roll',return_value=(True,None)) as close:
        assert FolioAssignmentService.activate(233,'operator',68,0)[0]
    assert close.call_args.kwargs['custom_licznik_stop']==current
    assert close.call_args.kwargs['reconcile_empty'] is True
    assert any(c.args[1]==(current,233) for c in cur.execute.call_args_list)
    conn.commit.assert_called_once()

@pytest.mark.parametrize('current,delta', [(430,-20),(450,0),(460,10)])
def test_empty_roll_preserves_declaration_and_records_signed_correction(current,delta):
    conn=MagicMock();cur=conn.cursor.return_value
    cur.fetchone.side_effect=[{'plan_id':328,'opakowanie_id':160,'stan_poczatkowy':450,'stan_na_maszynie':450,'licznik_start':0,'opak_nazwa':'Biała'}, {'data_planu':None,'produkt':'Milk'}]
    with patch('app.services.folio_service.get_db_connection',return_value=conn), patch('app.services.folio_service._get_mqtt_counter',return_value=current), patch('app.services.folio_service.FolioLedgerWriter.record_foil_closure'):
        ok,error=FolioService.close_roll(68,0,'operator',reconcile_empty=True)
    assert ok,error
    corrections=[c.args[1] for c in cur.execute.call_args_list if "'KOREKTA_ILOSCI'" in c.args[0]]
    assert len(corrections)==int(delta!=0)
    if delta: assert corrections[0][5:7]==(delta,current)
    closed=next(c.args[1] for c in cur.execute.call_args_list if "'ZAMKNIECIE'" in c.args[0])
    assert closed[5:10]==(current,current,0,0,0)
    assert not any('SET stan_poczatkowy' in c.args[0] for c in cur.execute.call_args_list)
    conn.commit.assert_called_once()


def test_failed_empty_roll_closure_rolls_back_activation():
    conn=MagicMock();cur=conn.cursor.return_value
    cur.fetchone.side_effect=[{'plan_id':328},{'status':'w toku'}]
    cur.fetchall.return_value=[{'id':68,'licznik_start':0,'stan_poczatkowy':450},{'id':233,'licznik_start':None,'stan_poczatkowy':500}]
    with patch('app.services.folio_assignment_service.get_db_connection',return_value=conn),patch('app.services.folio_assignment_service.require_single_consuming_order'),patch('app.services.folio_service._get_mqtt_counter',return_value=460),patch.object(FolioService,'close_roll',return_value=(False,'ledger failure')):
        assert not FolioAssignmentService.activate(233,'operator',68,0)[0]
    conn.commit.assert_not_called();conn.rollback.assert_called_once()
