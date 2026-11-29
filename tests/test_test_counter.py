"""Software impulses must drive film counts without touching hardware data."""
from unittest.mock import patch

import pytest
from flask import Blueprint, Flask

from app.services import mqtt_service
from app.core.instance_mode import counter_simulator_allowed
from app.blueprints.api.machine_telemetry import register_api_machine_telemetry_routes


@pytest.mark.parametrize('mode,database,allowed', [
    ('local', 'biblioteka_testowa', True), ('test', 'biblioteka_testowa', True),
    ('local', 'biblioteka', False), ('', 'biblioteka_testowa', False),
])
def test_simulator_is_limited_to_local_test_database(monkeypatch, mode, database, allowed):
    monkeypatch.setenv('APP_INSTANCE_MODE', mode)
    with patch('app.core.database.get_active_database_name', return_value=database):
        assert counter_simulator_allowed() is allowed


@pytest.fixture
def simulator(monkeypatch):
    monkeypatch.setattr(mqtt_service, '_test_counter_data', None)
    monkeypatch.setattr(mqtt_service, '_latest_machine_data', {
        'counter': 100, 'local_counter': 20, 'pallet_counter': 3, 'broker_connected': False,
    })
    with patch('app.core.instance_mode.counter_simulator_allowed', return_value=True):
        yield


def test_clicks_advance_film_counter_and_ignore_later_mqtt(simulator):
    first = mqtt_service.simulate_machine_data(add_counter=1)
    assert first['counter'] == 101
    assert first['local_counter'] == 21
    assert first['pallet_counter'] == 3
    assert first['simulated'] is True
    from app.services.folio_service import _get_mqtt_counter
    assert _get_mqtt_counter() == 101
    mqtt_service._latest_machine_data['counter'] = 900
    assert mqtt_service.simulate_machine_data(add_counter=10)['counter'] == 111
    assert mqtt_service._latest_machine_data['counter'] == 900
    with patch('app.core.instance_mode.counter_simulator_allowed', return_value=False):
        assert mqtt_service.get_latest_data()['counter'] == 900
        assert 'simulated' not in mqtt_service.get_latest_data()
        with pytest.raises(PermissionError):
            mqtt_service.simulate_machine_data(add_counter=1)


@pytest.mark.parametrize('amount', [-1, 101, 1.5, True, '10', None])
def test_invalid_impulses_do_not_change_counter(simulator, amount):
    with pytest.raises(ValueError):
        mqtt_service.simulate_machine_data(add_counter=amount)
    assert mqtt_service.get_latest_data()['counter'] == 100


def test_route_requires_session_and_rejects_production(simulator):
    app = Flask(__name__)
    app.secret_key = 'unit-test'
    bp = Blueprint('counter_test', __name__, url_prefix='/api')
    register_api_machine_telemetry_routes(bp)
    app.register_blueprint(bp)
    client = app.test_client()
    url = '/api/machines/telemetry/simulate'
    assert client.post(url, json={'add_counter': 1}).status_code == 401
    with client.session_transaction() as session:
        session['zalogowany'] = True
    result = client.post(url, json={'add_counter': 50})
    assert result.status_code == 200
    assert result.json['data']['counter'] == 150
    assert client.post(url, json={'add_counter': -1}).status_code == 400
    assert client.post(url, json={'add_pallets': 1}).status_code == 400
    with patch('app.core.instance_mode.counter_simulator_allowed', return_value=False):
        assert client.post(url, json={'add_counter': 1}).status_code == 403
