from unittest.mock import MagicMock, patch
import json
from app.services.folio_service import FolioService
from app.repositories.agro_opakowaniaplan_repository import AgroOpakowaniaPlanRepository


def test_explanation_appends_an_audit_record_without_rewriting_history_or_stock():
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchone.return_value = {'id':7,'plan_id':328,'opakowanie_id':160}
    with patch('app.services.folio_service.get_db_connection',return_value=conn):
        assert FolioService.add_settlement_explanation(7,'lider','Sprawdzono stan fizyczny rolki')[0]
    writes = [call.args for call in cur.execute.call_args_list if not call.args[0].startswith('SELECT')]
    assert len(writes) == 1 and writes[0][0].startswith('INSERT INTO magazyn_agro_ruch')
    assert writes[0][1][1:3] == ('lider',328)
    assert json.loads(writes[0][1][-1])['settlement_id'] == 7
    conn.commit.assert_called_once()


def test_old_undo_and_edit_paths_never_delete_or_restore_historical_stock():
    with patch('app.services.folio_service.get_db_connection') as folio_db, patch(
            'app.repositories.agro_opakowaniaplan_repository.get_db_connection') as legacy_db:
        assert not FolioService.undo_close_roll(7,'lider')[0]
        assert not FolioService.edit_active_roll(7,999,'lider')[0]
        assert not AgroOpakowaniaPlanRepository.undo_packaging_link(7)[0]
    folio_db.assert_not_called()
    legacy_db.assert_not_called()
