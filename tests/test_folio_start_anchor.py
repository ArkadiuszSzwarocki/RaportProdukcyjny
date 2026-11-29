"""A late first scan uses the global counter saved at order start, including zero."""
from unittest.mock import MagicMock, patch

import pytest

from app.services.folio.folio_queries import FolioQueries
from app.services.folio_assignment_service import FolioAssignmentService


@pytest.mark.parametrize('start,current,last_stop,prior,expected', [
    (0,250,None,0,0), (1000,1250,None,0,1000),
    (0,500,455,1,455), (0,250,0,1,0), (None,250,None,0,250),
    (1000,1250,0,0,1000),  # Releasing an unused prepared roll stores a zero stop.
])
def test_counter_anchor(start,current,last_stop,prior,expected):
    cur = MagicMock()
    cur.fetchone.side_effect = [{'last_stop':last_stop},{'cnt':prior}]
    assert FolioQueries.resolve_effective_start_counter(cur,328,start,current) == expected


@pytest.mark.parametrize('start,last_stop', [(1000,None),(0,1000)])
def test_counter_reset_cannot_silently_discard_earlier_production(start,last_stop):
    cur = MagicMock()
    cur.fetchone.side_effect = [{'last_stop':last_stop},{'cnt':0}]
    with pytest.raises(ValueError,match='cofnął'):
        FolioQueries.resolve_effective_start_counter(cur,328,start,250)


def test_late_first_scan_at_250_installs_first_roll_with_saved_zero():
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.lastrowid = 999
    cur.fetchall.return_value = []
    cur.fetchone.side_effect = [
        {'id':328,'produkt':'Milk','data_planu':'2026-11-27','status':'w toku',
         'opakowanie_id':65,'start_machine_counter':0},
        {'id':65,'nazwa':'Film','stan_magazynowy':1000,'nr_palety':'SOURCE'},
        None, {'nazwa':'Film'}, {'last_stop':None}, {'cnt':0},
    ]
    with patch('app.services.folio_assignment_service.get_db_connection',return_value=conn), patch(
            'app.repositories.packaging_subroll_repository.PackagingSubrollRepository.require_transactional_storage'), patch(
            'app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_protected_block',return_value=False), patch(
            'app.services.folio_service._get_mqtt_counter',return_value=250), patch(
            'app.utils.pallet_id.generate_pallet_id',return_value='CHILD'):
        ok, message = FolioAssignmentService.assign(65,328,455,'operator',role='active')
    assert ok, message
    link = next(call.args[1] for call in cur.execute.call_args_list
                if call.args[0].startswith('INSERT INTO agro_plan_opakowania'))
    assert link == (328,999,455.0,0)
