"""
API Routes for 3D Warehouse Visualization.
Provides endpoints for retrieving rack structures, slot states, and 3D pallet payloads.
"""
from flask import Blueprint, current_app, jsonify, request
from app.decorators import login_required
from app.services.warehouse_3d_service import Warehouse3dService


def register_api_warehouse_3d_routes(bp: Blueprint):
    """Register 3D warehouse API endpoints."""

    @bp.route('/warehouse/3d/state', methods=['GET'])
    @login_required
    def get_warehouse_3d_state():
        """Returns the full 3D layout, rack configurations, slots, and stored pallets."""
        linia = str(request.args.get('linia', 'ALL') or 'ALL').upper()
        rack_id = request.args.get('rack_id')
        order_ref = request.args.get('order_ref')
        try:
            data = Warehouse3dService.get_warehouse_3d_state(linia=linia, rack_filter=rack_id, order_ref=order_ref)
            return jsonify(data)
        except Exception as exc:
            current_app.logger.exception('Error loading 3D warehouse state: %s', exc)
            return jsonify({'success': False, 'error': 'Błąd pobierania stanu magazynu 3D.'}), 500

    @bp.route('/warehouse/3d/racks-config', methods=['GET'])
    @login_required
    def get_warehouse_racks_config():
        """Returns rack dimensions and structural configurations."""
        try:
            configs = Warehouse3dService.get_rack_configurations()
            return jsonify({'success': True, 'racks': configs})
        except Exception as exc:
            current_app.logger.exception('Error loading 3D warehouse rack config: %s', exc)
            return jsonify({'success': False, 'error': 'Błąd pobierania konfiguracji regałów.'}), 500
