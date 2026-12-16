"""Routes for managing label files on the TSC MH341 printer (Planista, Lider, Admin, MasterAdmin)."""

from __future__ import annotations

from functools import wraps

from flask import jsonify, render_template, request, session

from app.core.audit import audit_log
from app.core.hall_roles import worker_role
from app.decorators import _normalize_role, login_required
from app.services.tsc_label_manager_service import TscLabelManagerService

ALLOWED_TSC_ROLES = {'planista', 'lider', 'admin', 'administrator', 'masteradmin'}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _can_manage_tsc_labels() -> bool:
    raw = _normalize_role(session.get('rola') or session.get('role'))
    if raw in ALLOWED_TSC_ROLES or raw.startswith('lider'):
        return True
    return worker_role(raw) in ALLOWED_TSC_ROLES


def _tsc_access_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if not _can_manage_tsc_labels():
            if request.path.startswith('/api/'):
                return jsonify({'success': False, 'message': 'Brak uprawnień (wymagana rola: Planista, Lider, Admin lub MasterAdmin).'}), 403
            return render_template('403.html'), 403
        return fn(*args, **kwargs)
    return wrapper


def register_tsc_label_routes(admin_bp):
    @admin_bp.route('/tsc-etykiety', methods=['GET'])
    @_tsc_access_required
    def tsc_labels_page():
        return render_template(
            'admin/tsc_labels.html',
            tsc_ip=TscLabelManagerService.configured_ip(),
        )

    @admin_bp.route('/api/tsc-etykiety/files', methods=['GET'])
    @_tsc_access_required
    def api_tsc_list_files():
        ok, data, status = TscLabelManagerService.list_files()
        return jsonify(data), (200 if ok else status)

    @admin_bp.route('/api/tsc-etykiety/upload', methods=['POST'])
    @_tsc_access_required
    def api_tsc_upload_file():
        uploaded = request.files.get('file')
        if uploaded is None or not str(uploaded.filename or '').strip():
            return jsonify({'success': False, 'message': 'Wybierz plik etykiety do wysłania.'}), 400
        storage = str(request.form.get('storage') or 'CARD').strip().upper()
        filename = str(request.form.get('filename') or uploaded.filename or '').strip()
        content = uploaded.read(MAX_UPLOAD_BYTES + 1)
        if not content:
            return jsonify({'success': False, 'message': 'Wybrany plik jest pusty.'}), 400
        if len(content) > MAX_UPLOAD_BYTES:
            return jsonify({'success': False, 'message': 'Plik przekracza limit 5 MB.'}), 400

        ok, data, status = TscLabelManagerService.upload_file(storage, filename, content)
        if ok:
            audit_log(
                'TSC MH341: dodano etykietę',
                f"plik={data.get('filename') or filename}, pamięć={data.get('storage') or storage}, rozmiar={len(content)} B, ip={data.get('ip') or TscLabelManagerService.configured_ip()}",
            )
        return jsonify(data), (200 if ok else status)

    @admin_bp.route('/api/tsc-etykiety/delete', methods=['POST'])
    @_tsc_access_required
    def api_tsc_delete_file():
        payload = request.get_json(silent=True) or {}
        storage = str(payload.get('storage') or 'CARD').strip().upper()
        filename = str(payload.get('filename') or '').strip()
        if not filename:
            return jsonify({'success': False, 'message': 'Brak nazwy pliku do usunięcia.'}), 400

        ok, data, status = TscLabelManagerService.delete_file(storage, filename)
        if ok:
            audit_log(
                'TSC MH341: usunięto etykietę',
                f"plik={filename}, pamięć={storage}, ip={data.get('ip') or TscLabelManagerService.configured_ip()}",
            )
        return jsonify(data), (200 if ok else status)
