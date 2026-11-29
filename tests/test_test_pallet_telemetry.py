from unittest.mock import MagicMock, patch
from app.services.test_pallet_telemetry import attach_test_pallet_counts


def test_production_never_uses_database_simulator():
    data = {'counter': 1050}
    with patch('app.services.test_pallet_telemetry.counter_simulator_allowed', return_value=False), patch('app.services.test_pallet_telemetry.get_db_connection') as connect:
        attach_test_pallet_counts(data)
    connect.assert_not_called()
    assert data == {'counter': 1050}


def test_test_pallets_use_real_bag_quantity_and_do_not_change_production_impulses():
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchall.return_value = [{'id': 328}]
    with patch('app.services.test_pallet_telemetry.counter_simulator_allowed', return_value=True), patch('app.services.test_pallet_telemetry.get_db_connection', return_value=connection), patch('app.services.test_pallet_telemetry.FolioQueries.get_plan_produced_bags', return_value={'requires_foil': True, 'expected_bags': 67, 'palety_count': 2}):
        data = {'counter': 1050, 'local_counter': 1050}
        attach_test_pallet_counts(data)
    assert data['test_palletizer_by_plan'] == {'328': {'bags': 67, 'pallets': 2}}
    assert data['counter'] == data['local_counter'] == 1050
    connection.commit.assert_not_called()
    connection.close.assert_called_once()
