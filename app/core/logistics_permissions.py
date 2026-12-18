"""Shared hall and write checks for legacy delivery and AGRO entry points."""
from flask import current_app, has_request_context, jsonify, request
from app.core.production_permissions import _page_allowed
from app.db import get_db_connection


def logistics_stock_write_allowed(table, row):
    """Authorize resolved stock, including cross-hall legacy lookup fallbacks."""
    if not has_request_context():
        return True  # Trusted jobs and migrations do not run as browser requests.
    from app.core.shared_inventory_permissions import shared_material_access
    return table in {
        'magazyn_surowce', 'magazyn_agro_surowce', 'magazyn_opakowania',
        'magazyn_agro_opakowania', 'magazyn_dodatki', 'magazyn_palety', 'magazyn_palety_agro',
    } and shared_material_access()


def enforce_logistics_permissions(default_line='ALL'):
    if request.endpoint in {'magazyn_dostawy.record_document_print', 'magazyn_dostawy.movement_print_history'}:
        # These routes enforce per-document read ACL / MasterAdmin respectively.
        return None
    if request.is_json:
        raw_body = request.get_data(cache=True) or b''
        payload = {} if not raw_body.strip() else request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(success=False, error='invalid_payload'), 400
    else:
        payload = request.form
    if request.endpoint == 'magazyn_dostawy.api_draft_check':
        # This read-only endpoint authorizes each draft separately and filters denied halls.
        return None
    saving = request.endpoint == 'magazyn_dostawy.zapisz_dostawe'
    body_defaults = {
        'magazyn_dostawy.zapisz_dostawe': 'PSD',
        'magazyn_dostawy.przyjmij_wg': 'PSD',
        'magazyn_dostawy.api_draft_lock': 'AGRO',
        'magazyn_dostawy.api_draft_unlock': 'AGRO',
        'magazyn_dostawy.api_draft_sync': 'AGRO',
        'magazyn_dostawy.api_live_transfer_init': 'AGRO',
        'magazyn_dostawy.api_live_transfer_add_item': 'AGRO',
        'magazyn_dostawy.api_live_transfer_remove_item': 'AGRO',
    }
    body_default = body_defaults.get(request.endpoint)
    line = str((payload.get('linia') or body_default) if body_default else
               (payload.get('linia') or request.args.get('linia') or default_line)).upper()
    if line not in {'PSD', 'AGRO', 'OSIP', 'ALL'}:
        return jsonify(success=False, error='forbidden'), 403
    document_id = (request.view_args or {}).get('dostawa_id') or payload.get('dostawa_id')
    if saving:
        document_id = payload.get('id')
    elif request.endpoint == 'magazyn_dostawy.edycja_dostawy':
        document_id = document_id or request.args.get('id')
    if document_id and document_id != 'nowe':
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute('SELECT linia FROM magazyn_dostawy WHERE id=%s', (document_id,))
            row = cursor.fetchone()
            if not row and not saving:
                return jsonify(success=False, error='document_not_found'), 404
            if row:
                document_line = str(row.get('linia') or '').strip().upper()
                if document_line in {'', 'CENTRALA'}:
                    document_line = 'ALL'
                line = document_line
        except Exception:
            current_app.logger.exception('Delivery authorization failed closed')
            return jsonify(success=False, error='authorization_unavailable'), 503
        finally:
            if conn is not None:
                conn.close()
    from flask import session
    from app.decorators import _normalize_role
    from app.core.hall_roles import worker_role
    raw_role = _normalize_role(session.get('rola'))
    if raw_role == 'masteradmin':
        return None
    if request.endpoint == 'magazyn_dostawy.anuluj_dostawe' and (
        raw_role in {'admin', 'administrator', 'lider'} or raw_role.startswith('lider') or worker_role(raw_role) in {'admin', 'lider'}
    ):
        return None
    if request.endpoint == 'magazyn_dostawy.api_korekta_ilosci':
        if raw_role in {'admin', 'administrator', 'zarzad', 'zarząd'} or worker_role(raw_role) in {'admin', 'masteradmin'}:
            return None
        return jsonify(success=False, error='forbidden'), 403
    if line == 'CENTRALA':
        line = 'ALL'
    if line not in {'PSD', 'AGRO', 'OSIP', 'ALL'}:
        return jsonify(success=False, error='forbidden'), 403
    write = request.method not in {'GET', 'HEAD', 'OPTIONS'}
    if line == 'OSIP':
        from app.core.navigation_group_permissions import group_allowed
        if not group_allowed('osip'):
            return jsonify(success=False, error='forbidden'), 403
    if request.endpoint in {'magazyn_dostawy.api_draft_check', 'agro_warehouse.suggest_location'}:
        write = False
    from app.core.transfer_receipt_permissions import central_transfer_hall_allowed
    if line == 'ALL':
        allowed = any(
            central_transfer_hall_allowed(hall, write=write, page_checker=_page_allowed)
            for hall in ('PSD', 'AGRO')
        )
        if not allowed:
            return jsonify(success=False, error='forbidden'), 403
        return None
    if line in {'PSD', 'AGRO'}:
        if not central_transfer_hall_allowed(line, write=write, page_checker=_page_allowed):
            return jsonify(success=False, error='forbidden'), 403
        return None
    if not _page_allowed(line, 'magazyn', write=write):
        return jsonify(success=False, error='forbidden'), 403
    return None
