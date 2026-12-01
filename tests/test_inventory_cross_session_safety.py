"""Regression tests for cross-session inventory approval safety (MP01 vs R01)."""
from unittest.mock import MagicMock, patch

from app.services.inwentaryzacja_service import InwentaryzacjaService


def test_apply_inventory_zero_does_not_delete_pallet_relocated_to_another_location():
    """Approving MP01 (0 kg) after R01 already moved the pallet to R010701 must NOT delete it."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {'status': 'CLOSED'},  # session row
        {'id': 4699, 'lokalizacja': 'R010701'},  # current pallet row in magazyn_surowce
    ]
    mock_cur.fetchall.return_value = [
        {
            'id': 3400,
            'sesja_id': 173,
            'paleta_id': 4699,
            'nr_palety': 'SUR000001794310904055',
            'typ_palety': 'surowiec',
            'nazwa': 'Laktoza',
            'lokalizacja': 'MP01',
            'nr_partii': 'LOT1',
            'waga_systemowa': 900.0,
            'waga_faktyczna': 0.0,
            'data_produkcji': None,
            'data_przydatnosci': None,
            'typ_opakowania': 'BigBag',
            'linia': 'PSD',
        }
    ]
    mock_conn.cursor.return_value = mock_cur

    with patch('app.services.inwentaryzacja_service.get_db_connection', return_value=mock_conn), patch(
        'app.services.inwentaryzacja_service.MovementRecorder.record_movement', return_value=True
    ):
        ok, _msg = InwentaryzacjaService.apply_inventory(173, 'admin')

    assert ok is True
    executed_sql = [str(call.args[0]) for call in mock_cur.execute.call_args_list]
    assert not any('DELETE FROM magazyn_surowce' in sql for sql in executed_sql)


def test_apply_inventory_restores_pallet_if_deleted_by_earlier_session():
    """Approving R01 (900 kg) after MP01 already deleted id=4699 must re-insert it at R010701."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {'status': 'CLOSED'},  # session row
        None,  # pallet id=4699 no longer exists (deleted earlier by MP01)
    ]
    mock_cur.fetchall.return_value = [
        {
            'id': 3240,
            'sesja_id': 172,
            'paleta_id': 4699,
            'nr_palety': 'SUR000001794310904055',
            'typ_palety': 'surowiec',
            'nazwa': 'Laktoza',
            'lokalizacja': 'R010701',
            'nr_partii': 'LOT1',
            'waga_systemowa': 900.0,
            'waga_faktyczna': 900.0,
            'data_produkcji': None,
            'data_przydatnosci': None,
            'typ_opakowania': 'BigBag',
            'linia': 'PSD',
        }
    ]
    mock_cur.lastrowid = 9999
    mock_conn.cursor.return_value = mock_cur

    with patch('app.services.inwentaryzacja_service.get_db_connection', return_value=mock_conn), patch(
        'app.services.inwentaryzacja_service.MovementRecorder.record_movement', return_value=True
    ):
        ok, _msg = InwentaryzacjaService.apply_inventory(172, 'admin')

    assert ok is True
    executed_sql = [str(call.args[0]) for call in mock_cur.execute.call_args_list]
    assert any('INSERT INTO magazyn_surowce' in sql for sql in executed_sql)
    assert any('UPDATE magazyn_inwentaryzacja_wpisy SET paleta_id = %s' in sql for sql in executed_sql)


def test_apply_inventory_moves_missing_pallet_to_inw_braki_instead_of_delete():
    """Unscanned pallet on MP01 moves to INW_BRAKI buffer instead of hard DELETE."""
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {'status': 'CLOSED'},  # session row
        {'id': 4699, 'lokalizacja': 'MP01'},  # still on MP01
        None,  # not found in another session
    ]
    mock_cur.fetchall.return_value = [
        {
            'id': 3400,
            'sesja_id': 173,
            'paleta_id': 4699,
            'nr_palety': 'SUR000001794310904055',
            'typ_palety': 'surowiec',
            'nazwa': 'Laktoza',
            'lokalizacja': 'MP01',
            'nr_partii': 'LOT1',
            'waga_systemowa': 900.0,
            'waga_faktyczna': 0.0,
            'data_produkcji': None,
            'data_przydatnosci': None,
            'typ_opakowania': 'BigBag',
            'linia': 'PSD',
        }
    ]
    mock_conn.cursor.return_value = mock_cur

    with patch('app.services.inwentaryzacja_service.get_db_connection', return_value=mock_conn), patch(
        'app.services.inwentaryzacja_service.MovementRecorder.record_movement', return_value=True
    ):
        ok, _msg = InwentaryzacjaService.apply_inventory(173, 'admin')

    assert ok is True
    executed_sql = [str(call.args[0]) for call in mock_cur.execute.call_args_list]
    assert any("SET lokalizacja = 'INW_BRAKI'" in sql for sql in executed_sql)
    assert not any('DELETE FROM magazyn_surowce' in sql for sql in executed_sql)


def test_missing_buffer_archive_and_restore():
    """Verify confirming archive and restoring a pallet from INW_BRAKI."""
    from app.services.inventory_missing_buffer_service import InventoryMissingBufferService

    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        {'id': 4699, 'nr_palety': 'SUR000001794310904055', 'nazwa': 'Laktoza', 'ilosc': 900.0, 'nr_partii': 'LOT1', 'lokalizacja': 'INW_BRAKI'},
        {'lokalizacja_zrodlowa': 'MP01', 'data_ruchu': None, 'user_login': 'admin', 'komentarz': 'Sesja #173'},
    ]
    mock_conn.cursor.return_value = mock_cur

    with patch('app.services.inventory_missing_buffer_service.get_db_connection', return_value=mock_conn), patch(
        'app.services.inventory_missing_buffer_service.MovementRecorder.record_movement', return_value=True
    ):
        ok, _msg, cnt = InventoryMissingBufferService.archive_pallets(
            [{'id': 4699, 'typ_palety': 'surowiec', 'linia': 'PSD'}], 'admin'
        )
    assert ok is True and cnt == 1

    mock_cur2 = MagicMock()
    mock_cur2.fetchone.return_value = {
        'id': 4699, 'nr_palety': 'SUR000001794310904055', 'nazwa': 'Laktoza', 'ilosc': 900.0, 'lokalizacja': 'INW_BRAKI'
    }
    mock_conn.cursor.return_value = mock_cur2
    with patch('app.services.inventory_missing_buffer_service.get_db_connection', return_value=mock_conn), patch(
        'app.services.inventory_missing_buffer_service.MovementRecorder.record_movement', return_value=True
    ):
        ok2, _msg2 = InventoryMissingBufferService.restore_pallet(
            paleta_id=4699, typ_palety='surowiec', linia='PSD', target_lokalizacja='R010701', user_login='admin'
        )
    assert ok2 is True

    mock_cur3 = MagicMock()
    mock_cur3.fetchone.side_effect = [
        {'id': 4699, 'nr_palety': 'SUR000001794310904055', 'nazwa': 'Laktoza', 'ilosc': 900.0, 'nr_partii': 'LOT1', 'lokalizacja': 'INW_BRAKI'},
        {'lokalizacja_zrodlowa': 'MP01', 'data_ruchu': None, 'user_login': 'admin', 'komentarz': 'Sesja #173'},
    ]
    mock_conn.cursor.return_value = mock_cur3
    with patch('app.services.inventory_missing_buffer_service.get_db_connection', return_value=mock_conn):
        ok3, msg3 = InventoryMissingBufferService.consume_retroactively(
            paleta_id=4699,
            typ_palety='surowiec',
            linia='AGRO',
            zbiornik='BB01',
            data_zasypu='2026-11-30T10:15',
            plan_id=422,
            user_login='admin',
        )
    assert ok3 is True and 'BB01' in msg3
    retro_sql = [str(c.args[0]) for c in mock_cur3.execute.call_args_list]
    assert any("ZASYP_WSTECZNY" in s for s in retro_sql)
    assert any("DELETE FROM magazyn_surowce" in s for s in retro_sql)


