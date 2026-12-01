"""MasterAdmin API endpoint for editing foil loss in pallet production reports."""
from __future__ import annotations

from flask import jsonify, request, session

from app.decorators import masteradmin_required
from app.services.warehouse_reports.pallet_report_foil_loss_command import (
    PalletReportFoilLossCommand,
)


def register_api_pallet_report_foil_loss_routes(api_bp) -> None:
    """Register MasterAdmin-only foil loss override endpoint on the API blueprint."""

    @api_bp.route('/pallet-report/foil-loss', methods=['POST'])
    @masteradmin_required
    def update_pallet_report_foil_loss():
        """Save or reset a MasterAdmin foil loss override for an AGRO or PSD order."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({'success': False, 'message': 'Wymagane dane JSON.'}), 400

        ok, message, data, status = PalletReportFoilLossCommand.save_override(
            linia=payload.get('linia', ''),
            plan_id=payload.get('plan_id'),
            raw_value=payload.get('strata_szt'),
            user_login=str(session.get('login') or 'masteradmin'),
        )
        return jsonify({'success': ok, 'message': message, **data}), status
