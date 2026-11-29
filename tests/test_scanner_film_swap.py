from unittest.mock import MagicMock, patch
import pytest
from app.services.scanner.film_swap import preview_swap, confirm_swap


def setup_cursor(start=None):
    connection = MagicMock()
    cursor = connection.cursor.return_value
    cursor.fetchall.side_effect = [[{'id': 307, 'plan_id': 570, 'licznik_start': start, 'stan_poczatkowy': 517}], [{'id': 306, 'licznik_start': 700, 'stan_poczatkowy': 450}]]
    return connection


def test_preview_excess_twenty_is_quantity_correction_and_read_only():
    connection = setup_cursor()
    with patch('app.services.scanner.film_swap.get_db_connection', return_value=connection), patch('app.services.scanner.film_swap._get_mqtt_counter', return_value=1170):
        result = preview_swap('ROL123456', 'LP01')
    assert result['used'] == 470
    assert result['difference'] == 20
    assert result['link_id'] == 307 and result['close_link_id'] == 306
    connection.commit.assert_not_called()


def test_already_used_roll_cannot_be_issued_again():
    with patch('app.services.scanner.film_swap.get_db_connection', return_value=setup_cursor(700)):
        with pytest.raises(ValueError, match='już używana'):
            preview_swap('ROL123456', 'LP01')


def test_other_machine_is_rejected_before_database_access():
    with patch('app.services.scanner.film_swap.get_db_connection') as connect:
        with pytest.raises(ValueError): preview_swap('ROL123456', 'MI01')
    connect.assert_not_called()


def test_changed_pair_is_rejected_without_activation():
    with patch('app.services.scanner.film_swap.preview_swap', return_value={'link_id':307,'close_link_id':306,'counter':1170,'declared':450,'difference':20}), patch('app.services.scanner.film_swap.FolioAssignmentService.activate') as activate:
        with pytest.raises(ValueError): confirm_swap(dict(confirmed_payload(),link_id=308), 'operator')
    activate.assert_not_called()


def test_confirmation_uses_shared_atomic_empty_roll_settlement():
    with patch('app.services.scanner.film_swap.preview_swap', return_value={'link_id':307,'close_link_id':306,'counter':1170,'declared':450,'difference':20}), patch('app.services.scanner.film_swap.FolioAssignmentService.activate', return_value=(True,'ok')) as activate:
        assert confirm_swap(confirmed_payload(), 'operator') == (True,'ok')
    activate.assert_called_once_with(307, 'operator', 306, 0, expected_counter=1170)


def confirmed_payload():
    return dict(link_id=307,close_link_id=306,counter=1170,declared=450,difference=20,
                confirm_declared=True,confirm_difference=True,confirm_empty=True,confirm_installed=True)


@pytest.mark.parametrize('missing', ['confirm_declared','confirm_difference','confirm_empty','confirm_installed'])
def test_every_acknowledgement_is_mandatory(missing):
    payload=confirmed_payload();payload[missing]=False
    with patch('app.services.scanner.film_swap.FolioAssignmentService.activate') as activate:
        with pytest.raises(ValueError,match='Potwierdź'):confirm_swap(payload,'operator')
    activate.assert_not_called()


def test_changed_counter_requires_new_review():
    with patch('app.services.scanner.film_swap.preview_swap',return_value=dict(link_id=307,close_link_id=306,counter=1171,declared=450,difference=21)),patch('app.services.scanner.film_swap.FolioAssignmentService.activate') as activate:
        with pytest.raises(ValueError,match='zmieniły'):confirm_swap(confirmed_payload(),'operator')
    activate.assert_not_called()
