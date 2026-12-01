"""MasterAdmin API endpoints for editing foil loss and notes in pallet production reports."""
from __future__ import annotations

from flask import jsonify, request, session

from app.decorators import masteradmin_required
from app.services.warehouse_reports.pallet_report_foil_loss_command import (
    PalletReportFoilLossCommand,
)


def _actor_identity() -> tuple[str, int | None]:
    """Return (login, user_id) of the actual logged-in user (including 10-min masteradmin)."""
    grant = session.get('_temporary_masteradmin')
    if isinstance(grant, dict) and grant.get('user_id'):
        return str(session.get('login') or grant.get('login') or 'masteradmin'), grant.get('user_id')
    return str(session.get('login') or 'masteradmin'), session.get('user_id')


def register_api_pallet_report_foil_loss_routes(api_bp) -> None:
    """Register MasterAdmin-only foil loss override & notes endpoints on the API blueprint."""

    @api_bp.route('/pallet-report/foil-loss', methods=['POST'])
    @masteradmin_required
    def update_pallet_report_foil_loss():
        """Save or reset a MasterAdmin foil loss override for an AGRO or PSD order."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({'success': False, 'message': 'Wymagane dane JSON.'}), 400

        login_val, user_id_val = _actor_identity()
        ok, message, data, status = PalletReportFoilLossCommand.save_override(
            linia=payload.get('linia', ''),
            plan_id=payload.get('plan_id'),
            raw_value=payload.get('strata_szt'),
            user_login=login_val,
            user_id=user_id_val,
        )
        return jsonify({'success': ok, 'message': message, **data}), status

    @api_bp.route('/pallet-report/foil-loss/notes', methods=['POST'])
    @masteradmin_required
    def add_pallet_report_foil_loss_note():
        """Add a MasterAdmin description note under foil loss."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({'success': False, 'message': 'Wymagane dane JSON.'}), 400

        login_val, user_id_val = _actor_identity()
        ok, message, data, status = PalletReportFoilLossCommand.add_note(
            linia=payload.get('linia', ''),
            plan_id=payload.get('plan_id'),
            opis=payload.get('opis', ''),
            user_login=login_val,
            user_id=user_id_val,
        )
        return jsonify({'success': ok, 'message': message, **data}), status

    @api_bp.route('/pallet-report/foil-loss/notes/<int:note_id>', methods=['DELETE'])
    @masteradmin_required
    def delete_pallet_report_foil_loss_note(note_id: int):
        """Delete a MasterAdmin description note under foil loss."""
        login_val, _ = _actor_identity()
        ok, message, data, status = PalletReportFoilLossCommand.delete_note(
            note_id=note_id,
            user_login=login_val,
        )
        return jsonify({'success': ok, 'message': message, **data}), status
