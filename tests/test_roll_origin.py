"""A return cannot adopt a roll onto an unrelated, otherwise identical pallet."""
from unittest.mock import MagicMock, patch

import pytest

from app.dto.packaging_subroll_dto import SubrollReturnCommand
from app.services.folio.roll_origin import find_roll_origin
from app.services.scanner.packaging_subroll_commands import PackagingSubrollCommands as Commands


def test_registered_roll_uses_recorded_parent_without_guessing_from_material():
    cur = MagicMock()
    cur.fetchall.return_value = [{'source_id':65,'source_sscc':'OPK-MOTHER'}]
    with patch('app.services.folio.roll_origin.FolioLedgerWriter.find_roll_source_metadata') as metadata:
        assert find_roll_origin(cur,160) == {'source_id':65,'source_sscc':'OPK-MOTHER'}
    metadata.assert_not_called()


@pytest.mark.parametrize('metadata,expected', [
    ({'source_id':65,'source_sscc':'OPK-MOTHER'},65), ({},None),
    ({'source_id':160,'source_sscc':'SELF'},None), ({'source_id':'invalid'},None),
])
def test_loose_roll_origin_comes_only_from_recorded_withdrawal(metadata,expected):
    cur = MagicMock()
    cur.fetchall.return_value = []
    with patch('app.services.folio.roll_origin.FolioLedgerWriter.find_roll_source_metadata',return_value=metadata):
        assert find_roll_origin(cur,160).get('source_id') == expected


def test_conflicting_parentage_is_not_resolved_by_arbitrary_first_row():
    cur = MagicMock()
    cur.fetchall.return_value = [{'source_id':65},{'source_id':66}]
    assert find_roll_origin(cur,160) == {}


@pytest.mark.parametrize('origin,target_id,allowed', [
    ({'source_id':65,'source_sscc':'OPK-MOTHER'},65,True),
    ({'source_id':65,'source_sscc':'OPK-MOTHER'},66,False),
    ({},65,False),
])
def test_return_accepts_only_own_mother_even_when_other_pallet_is_identical(origin,target_id,allowed):
    cur = MagicMock()
    roll = {'id':160,'nazwa':'Biała','stan_magazynowy':100,'lokalizacja':'LP01',
            'nr_palety':'CHILD','nr_partii':'LOT'}
    mother = {**roll,'id':target_id,'lokalizacja':'MOP01','nr_palety':'OPK-MOTHER'}
    cur.fetchone.side_effect = [roll,None,None]
    with patch('app.services.folio.roll_origin.find_roll_origin',return_value=origin), patch.object(
            Commands,'_find_locked_mother_pallet',return_value=mother), patch(
            'app.services.magazyn_dostawy.commands.pallet_lock_manager.PalletLockManager.has_protected_block',return_value=False):
        _, _, qty, error = Commands._validate_lp01_return_pair(cur,SubrollReturnCommand(160,target_id,'operator',100))
    assert (error is None) is allowed
    if allowed:
        assert qty == 100
    assert all(call.args[0].lstrip().startswith('SELECT') for call in cur.execute.call_args_list)
