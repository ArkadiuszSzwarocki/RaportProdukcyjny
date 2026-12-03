"""
API endpoints for AGRO recipes (BOM ingredients).

Endpoints:
    GET    /api/receptury                          -> recipe list
    GET    /api/receptury/<nr_receptury>/skladniki -> active recipe ingredients
    POST   /api/receptury/<nr_receptury>/skladniki -> bulk overwrite recipe ingredients
    DELETE /api/receptury/skladniki/<int:id>       -> soft-delete single ingredient
"""
from flask import current_app, jsonify, request

from app.db import get_db_connection
from app.decorators import login_required, roles_required
from app.repositories.receptury_agro_repository import RecepturyAgroRepository


def register_api_receptury_agro_routes(api_bp):

    @api_bp.route('/receptury', methods=['GET'])
    @login_required
    def get_receptury():
        """Return list of products with assigned recipe numbers."""
        conn = None
        try:
            conn = get_db_connection()
            repo = RecepturyAgroRepository(conn)
            data = repo.get_receptury()
            return jsonify({'success': True, 'receptury': data}), 200
        except Exception as error:
            current_app.logger.exception('Error fetching receptury: %s', error)
            return jsonify({'success': False, 'message': 'Błąd pobierania listy receptur.'}), 500
        finally:
            if conn:
                conn.close()

    @api_bp.route('/receptury/<string:nr_receptury>/skladniki', methods=['GET'])
    @login_required
    def get_skladniki(nr_receptury):
        """Return active ingredients for a recipe."""
        conn = None
        try:
            conn = get_db_connection()
            repo = RecepturyAgroRepository(conn)
            data = repo.get_skladniki(nr_receptury)
            return jsonify({'success': True, 'skladniki': data, 'nr_receptury': nr_receptury}), 200
        except Exception as error:
            current_app.logger.exception('Error fetching skladniki for %s: %s', nr_receptury, error)
            return jsonify({'success': False, 'message': 'Błąd pobierania składników receptury.'}), 500
        finally:
            if conn:
                conn.close()

    @api_bp.route('/receptury/<string:nr_receptury>/skladniki', methods=['POST'])
    @login_required
    @roles_required('admin', 'masteradmin', 'planista', 'kierownik', 'lider', 'zarzad')
    def save_skladniki(nr_receptury):
        """Overwrite the ingredient list for a given recipe."""
        conn = None
        try:
            data = request.get_json(silent=True) or {}
            nazwa_produktu = str(data.get('nazwa_produktu') or '').strip()
            skladniki_raw = data.get('skladniki') or []

            if not isinstance(skladniki_raw, list):
                return jsonify({'success': False, 'message': 'Pole "skladniki" musi być listą'}), 400

            conn = get_db_connection()
            repo = RecepturyAgroRepository(conn)
            repo.save_skladniki(
                nr_receptury=nr_receptury,
                nazwa_produktu=nazwa_produktu,
                skladniki=skladniki_raw,
            )
            return jsonify({
                'success': True,
                'message': f'Receptura {nr_receptury} zapisana ({len(skladniki_raw)} składników)',
                'nr_receptury': nr_receptury,
            }), 200
        except Exception as error:
            current_app.logger.exception('Error saving skladniki for %s: %s', nr_receptury, error)
            return jsonify({'success': False, 'message': 'Błąd zapisu receptury.'}), 500
        finally:
            if conn:
                conn.close()

    @api_bp.route('/receptury/skladniki/<int:skladnik_id>', methods=['DELETE'])
    @login_required
    @roles_required('admin', 'masteradmin', 'planista', 'kierownik', 'lider', 'zarzad')
    def delete_skladnik(skladnik_id):
        """Soft-delete a single recipe ingredient."""
        conn = None
        try:
            conn = get_db_connection()
            repo = RecepturyAgroRepository(conn)
            found = repo.delete_skladnik(skladnik_id)
            if not found:
                return jsonify({'success': False, 'message': f'Składnik {skladnik_id} nie znaleziony'}), 404
            return jsonify({'success': True, 'message': f'Składnik {skladnik_id} usunięty'}), 200
        except Exception as error:
            current_app.logger.exception('Error deleting skladnik %s: %s', skladnik_id, error)
            return jsonify({'success': False, 'message': 'Błąd usuwania składnika receptury.'}), 500
        finally:
            if conn:
                conn.close()
