"""Old requests cannot deduct packaging outside the film-roll settlement flow."""
from unittest.mock import patch

from flask import Blueprint, Flask

from app.blueprints.production.mix import register_production_mix_routes
from app.blueprints.production.folio import register_production_folio_routes
from app.repositories.agro_opakowaniaplan_repository import AgroOpakowaniaPlanRepository
from app.services.agro.agro_opakowaniaplan_service import AgroOpakowaniaPlanService
from app.core.function_permissions import OPERATOR_ACTIONS
from app.core.production_permissions import FIXED_SECTIONS


def test_old_settlement_endpoints_are_absent_and_never_open_database():
    app = Flask(__name__)
    bp = Blueprint('production',__name__)
    register_production_mix_routes(bp,lambda: '/')
    register_production_folio_routes(bp,lambda: '/')
    app.register_blueprint(bp)
    client = app.test_client()
    with patch('app.blueprints.production.mix.get_db_connection') as connection:
        assert client.get('/agro/workowanie_rozliczenie').status_code == 404
        assert client.post('/agro/workowanie_rozliczenie/add',data={
            'plan_id':328,'opakowanie_id':65,'wyprodukowano_szt':250}).status_code == 404
    connection.assert_not_called()
    assert 'production.agro_workowanie_rozliczenie_add' not in app.view_functions
    assert 'production.agro_mix_rozliczenie_add' in app.view_functions
    assert 'production.agro_folio_close_roll' in app.view_functions
    assert 'production.agro_folio_add_roll' in app.view_functions


def test_removed_helpers_and_permissions_do_not_keep_a_second_writer():
    for target in (AgroOpakowaniaPlanRepository,AgroOpakowaniaPlanService):
        assert not hasattr(target,'finalize_packaging_usage')
        assert not hasattr(target,'_link_to_active_plan')
    assert 'production.agro_workowanie_rozliczenie_add' not in OPERATOR_ACTIONS
    assert 'agro_workowanie_rozliczenie_add' not in FIXED_SECTIONS
