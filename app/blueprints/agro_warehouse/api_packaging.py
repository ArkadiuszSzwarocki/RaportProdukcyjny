from flask import request, jsonify, session, current_app
from app.services.agro.agro_opakowania_service import AgroOpakowaniaService
from app.decorators import login_required, roles_required
from .blueprint import agro_warehouse_bp

@agro_warehouse_bp.route('/agro/api/opakowania', methods=['POST'])
@roles_required('magazynier', 'admin')
def create_opakowanie():
    try:
        data = request.get_json()
        nazwa = data.get('nazwa')
        ilosc = data.get('ilosc')
        lokalizacja = data.get('lokalizacja')
        linia = data.get('linia', 'Agro')
        if not nazwa:
            return (jsonify({'success': False, 'error': 'Brak nazwy'}), 400)
        try:
            il = float(ilosc or 0)
        except Exception:
            return (jsonify({'success': False, 'error': 'Nieprawidłowa ilość'}), 400)
        new_id = AgroOpakowaniaService.create_packaging(nazwa, il, lokalizacja, linia=linia)
        return jsonify({'success': True, 'id': new_id})
    except Exception as e:
        current_app.logger.error(f'Error in create_opakowanie: {e}')
        return (jsonify({'success': False, 'error': str(e)}), 500)

@agro_warehouse_bp.route('/agro/api/opakowania', methods=['PUT'])
@roles_required('lider', 'admin')
def edit_opakowanie():
    try:
        data = request.get_json()
        record_id = data.get('id')
        if not record_id:
            return (jsonify({'success': False, 'error': 'Brak id'}), 400)
        nazwa = data.get('nazwa')
        ilosc = data.get('ilosc')
        lokalizacja = data.get('lokalizacja')
        il_val = None
        if ilosc is not None and ilosc != '':
            try:
                il_val = float(ilosc)
            except Exception:
                return (jsonify({'success': False, 'error': 'Nieprawidłowa ilość'}), 400)
        success=AgroOpakowaniaService.edit_packaging(record_id, nazwa=nazwa, ilosc=il_val, lokalizacja=lokalizacja)
        return jsonify({'success':bool(success)}), 200 if success else 404
    except ValueError as e:
        return jsonify(success=False,error=str(e)),400
    except Exception as e:
        current_app.logger.error(f'Error in edit_opakowanie: {e}')
        return (jsonify({'success': False, 'error': str(e)}), 500)

@agro_warehouse_bp.route('/agro/api/opakowania', methods=['DELETE'])
@roles_required('admin')
def delete_opakowanie():
    try:
        data = request.get_json()
        record_id = data.get('id')
        if not record_id:
            return (jsonify({'success': False, 'error': 'Brak id'}), 400)
        success = AgroOpakowaniaService.delete_packaging(record_id)
        if success:
            return jsonify({'success': True})
        return (jsonify({'success': False, 'error': 'Nie udało się usunąć rekordu'}), 400)
    except Exception as e:
        current_app.logger.error(f'Error in delete_opakowanie: {e}')
        return (jsonify({'success': False, 'error': str(e)}), 500)

@agro_warehouse_bp.route('/agro/api/opakowania/inventory', methods=['POST'])
@login_required
@roles_required('lider', 'admin')
def inventory_opakowanie():
    try:
        data = request.get_json()
        record_id = data.get('id')
        actual_qty = data.get('actual_qty')
        linia = data.get('linia', 'Agro')
        if not record_id:
            return (jsonify({'success': False, 'error': 'Brak id'}), 400)
        try:
            qty = float(actual_qty)
        except Exception:
            return (jsonify({'success': False, 'error': 'Nieprawidłowa ilość'}), 400)
        worker = session.get('login')
        success=AgroOpakowaniaService.adjust_packaging_inventory(record_id, qty, worker_login=worker, linia=linia)
        return jsonify({'success':bool(success)}), 200 if success else 404
    except ValueError as e:
        return jsonify(success=False,error=str(e)),400
    except Exception as e:
        current_app.logger.error(f'Error in inventory_opakowanie: {e}')
        return (jsonify({'success': False, 'error': str(e)}), 500)
