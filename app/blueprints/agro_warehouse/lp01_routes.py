from flask import render_template, request, jsonify, session
from app.decorators import login_required
from .blueprint import agro_warehouse_bp
from app.services.lp01_service import Lp01Service
from app.services.warehouse_v2_service import WarehouseV2Service
from app.utils.location_validator import validate_warehouse_location

def _can_merge_lp01_to_mother() -> bool:
    from app.core.hall_roles import worker_role
    from app.decorators import _normalize_role
    raw = _normalize_role(session.get('rola') or session.get('role'))
    return (
        raw in {'masteradmin', 'admin', 'administrator', 'zarzad', 'zarząd', 'lider'}
        or raw.startswith('lider')
        or worker_role(raw) in {'masteradmin', 'admin', 'lider'}
    )


@agro_warehouse_bp.route('/agro/maszyna/lp01')
@login_required
def lp01_view():
    """Widok główny stanowiska maszyny LP01 (materiały eksploatacyjne i archiwum)."""
    linia = request.args.get('linia', 'AGRO')
    kpis = Lp01Service.get_lp01_kpis(linia=linia)
    active_items = Lp01Service.get_active_lp01_items(linia=linia)
    history = Lp01Service.get_lp01_history(linia=linia, limit=50)
    available_stock = Lp01Service.get_available_warehouse_consumables(linia=linia)
    return render_template(
        'agro_warehouse/lp01_materials.html',
        linia=linia,
        kpis=kpis,
        active_items=active_items,
        history=history,
        available_stock=available_stock,
        can_merge_to_mother=_can_merge_lp01_to_mother(),
        can_archive_lp01=_can_merge_lp01_to_mother(),
    )

@agro_warehouse_bp.route('/api/lp01/items', methods=['GET'])
@login_required
def api_lp01_items():
    linia = request.args.get('linia', 'AGRO')
    items = Lp01Service.get_active_lp01_items(linia=linia)
    kpis = Lp01Service.get_lp01_kpis(linia=linia)
    return jsonify({'success': True, 'items': items, 'kpis': kpis})

@agro_warehouse_bp.route('/api/lp01/history', methods=['GET'])
@login_required
def api_lp01_history():
    linia = request.args.get('linia', 'AGRO')
    limit = int(request.args.get('limit', 100))
    history = Lp01Service.get_lp01_history(linia=linia, limit=limit)
    return jsonify({'success': True, 'history': history})

@agro_warehouse_bp.route('/api/lp01/available-consumables', methods=['GET'])
@login_required
def api_lp01_available():
    linia = request.args.get('linia', 'AGRO')
    items = Lp01Service.get_available_warehouse_consumables(linia=linia)
    return jsonify({'success': True, 'items': items})

def _assigned_roll(item_id, item_type):
    if item_type != 'Opakowanie':
        return False
    from app.db import get_db_connection
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM agro_plan_opakowania WHERE opakowanie_id=%s AND is_active=TRUE LIMIT 1", (item_id,))
        return cursor.fetchone() is not None
    finally:
        conn.close()


@agro_warehouse_bp.route('/api/lp01/archive', methods=['POST'])
@login_required
def api_lp01_archive():
    data = request.get_json(silent=True) or {}
    item_id = data.get('id')
    item_type = data.get('type', 'Opakowanie')
    consumed_qty = data.get('consumed_qty')
    komentarz = data.get('komentarz')
    linia = data.get('linia', 'AGRO')
    user = session.get('login', 'nieznany')

    if not item_id:
        return jsonify({'success': False, 'error': 'Brak ID materiału'}), 400

    if _assigned_roll(item_id, item_type):
        return jsonify(success=False, message='Najpierw rozlicz lub zwolnij rolkę w sekcji Folia zlecenia.'), 400

    ok, msg = Lp01Service.archive_lp01_item(
        item_id=int(item_id),
        item_type=item_type,
        user_login=user,
        consumed_qty=float(consumed_qty) if consumed_qty is not None else None,
        linia=linia,
        komentarz=komentarz,
        allow_override=_can_merge_lp01_to_mother(),
    )
    return jsonify({'success': ok, 'message': msg})

@agro_warehouse_bp.route('/api/lp01/dispatch', methods=['POST'])
@login_required
def api_lp01_dispatch():
    """Wydanie materiału z magazynu na maszynę LP01."""
    data = request.get_json(silent=True) or {}
    item_id = data.get('id')
    item_type = data.get('type', 'Opakowanie')
    amount = data.get('amount')
    linia = data.get('linia', 'AGRO')
    user = session.get('login', 'nieznany')

    if not item_id:
        return jsonify({'success': False, 'error': 'Brak ID materiału do wydania'}), 400

    res = WarehouseV2Service.move_pallet(
        pallet_id=item_id,
        pallet_type=item_type,
        new_location='LP01',
        worker_login=user,
        linia=linia,
        amount_to_move=float(amount) if amount is not None else None
    )
    ok = res[0]
    msg = res[1]
    split_info = res[2] if len(res) > 2 else None
    return jsonify({'success': ok, 'message': msg, 'split_info': split_info})

@agro_warehouse_bp.route('/api/lp01/return', methods=['POST'])
@login_required
def api_lp01_return():
    """Zwrot materiału z maszyny LP01 z powrotem na regał w magazynie."""
    data = request.get_json(silent=True) or {}
    item_id = data.get('id')
    item_type = data.get('type', 'Opakowanie')
    target_loc = data.get('location')
    amount = data.get('amount')
    linia = data.get('linia', 'AGRO')
    user = session.get('login', 'nieznany')

    if not item_id or not target_loc:
        return jsonify({'success': False, 'error': 'Brak parametrów (id, location)'}), 400

    if _assigned_roll(item_id, item_type):
        return jsonify(success=False, message='Najpierw rozlicz lub zwolnij rolkę w sekcji Folia zlecenia.'), 400

    clean_target = str(target_loc).strip().upper()
    if item_type == 'Opakowanie' and clean_target.startswith('OPK'):
        from app.dto.packaging_subroll_dto import SubrollReturnCommand
        from app.services.scanner.packaging_subroll_commands import PackagingSubrollCommands
        ok_ret, msg_ret, extra_ret = PackagingSubrollCommands.return_lp01_roll_to_mother(
            SubrollReturnCommand(
                lp01_item_id=int(item_id),
                mother_identifier=clean_target,
                user_login=user,
                amount=float(amount) if amount not in (None, '') else None,
            )
        )
        return jsonify({'success': ok_ret, 'message': msg_ret, 'error': None if ok_ret else msg_ret, 'data': extra_ret}), (200 if ok_ret else 400)

    is_valid, err_msg = validate_warehouse_location(target_loc, allow_empty=False)
    if not is_valid:
        return jsonify({'success': False, 'error': err_msg}), 400

    res = WarehouseV2Service.move_pallet(
        pallet_id=item_id,
        pallet_type=item_type,
        new_location=target_loc.strip().upper(),
        worker_login=user,
        linia=linia,
        amount_to_move=float(amount) if amount is not None else None
    )
    ok = res[0]
    msg = res[1]
    split_info = res[2] if len(res) > 2 else None
    return jsonify({'success': ok, 'message': msg, 'split_info': split_info})



@agro_warehouse_bp.route('/api/lp01/film-plans', methods=['GET'])
@login_required
def api_lp01_film_plans():
    from app.services.folio_assignment_service import FolioAssignmentService
    source_id = request.args.get('source_id', type=int)
    if not source_id:
        return jsonify(success=False, message='Najpierw wybierz lub zeskanuj paletę folii.'), 400
    return jsonify(success=True, plans=FolioAssignmentService.plans(source_id))


@agro_warehouse_bp.route('/api/lp01/film-roll-context', methods=['GET'])
@login_required
def api_lp01_film_roll_context():
    from app.services.folio.folio_validation_service import FoilValidationService
    source_id = request.args.get('source_id', type=int)
    if not source_id:
        return jsonify(success=False, message='Brak source_id.'), 400
    ctx = FoilValidationService.get_roll_mount_context(source_id)
    return jsonify(success=True, data=ctx)


@agro_warehouse_bp.route('/api/lp01/film-roll', methods=['POST'])
@login_required
def api_lp01_film_roll():
    from app.services.folio_assignment_service import FolioAssignmentService
    data = request.get_json(silent=True) or {}
    if str(data.get('linia', 'AGRO')).upper() != 'AGRO' or data.get('type', 'Opakowanie') != 'Opakowanie':
        return jsonify(success=False, message='Do zlecenia można przypisać folię z magazynu opakowań AGRO.'), 400
    confirmed_szt = data.get('confirmed_szt')
    confirmed_kg = data.get('confirmed_kg')
    confirm_note = data.get('confirm_note') or ''
    if confirmed_szt == '':
        confirmed_szt = None
    if confirmed_kg == '':
        confirmed_kg = None
    subroll_id = data.get('subroll_id')
    if subroll_id and str(subroll_id).isdigit():
        from app.dto.packaging_subroll_dto import SubrollDispatchCommand
        from app.services.scanner.packaging_subroll_commands import PackagingSubrollCommands
        ok, message, _ = PackagingSubrollCommands.dispatch_subroll_to_lp01(
            SubrollDispatchCommand(
                subroll_id=int(subroll_id),
                user_login=session.get('login', 'System'),
                plan_id=int(data['plan_id']) if data.get('plan_id') else None,
                roll_role=data.get('roll_role', 'prepared'),
                request_key=data.get('request_key'),
                previous_remaining=data.get('previous_remaining'),
                replacement_at=data.get('replacement_at'),
                replacement_reason=data.get('replacement_reason'),
                recovery_reason=data.get('recovery_reason'),
            )
        )
        return jsonify(success=ok, message=message), 200 if ok else 400
    ok, message = FolioAssignmentService.assign(data.get('id'), data.get('plan_id'), data.get('amount'),
        session.get('login', 'System'), role=data.get('roll_role','prepared'), request_key=data.get('request_key'), previous_remaining=data.get('previous_remaining'),
        replacement_at=data.get('replacement_at'), replacement_reason=data.get('replacement_reason'), recovery_reason=data.get('recovery_reason'),
        confirmed_szt=confirmed_szt, confirmed_kg=confirmed_kg, confirm_note=confirm_note)
    return jsonify(success=ok, message=message), 200 if ok else 400


@agro_warehouse_bp.route('/api/lp01/film-swap', methods=['GET', 'POST'])
@login_required
def api_lp01_film_swap():
    from app.services.scanner.film_swap import preview_swap, confirm_swap
    try:
        if request.method == 'GET':
            return jsonify(success=True, data=preview_swap(request.args.get('roll_code'), request.args.get('machine')))
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError('Nieprawidłowe dane wymiany.')
        ok, message = confirm_swap(payload, session.get('login', 'System'))
        return jsonify(success=ok, message=message), 200 if ok else 400
    except (ValueError, TypeError) as error:
        return jsonify(success=False, message=str(error)), 400


@agro_warehouse_bp.route('/api/lp01/merge-to-mother', methods=['POST'])
@login_required
def api_lp01_merge_to_mother():
    """Anuluje błędnie utworzoną/nieużytą rolkę z LP01 i scala ją z powrotem z paletą matką."""
    if not _can_merge_lp01_to_mother():
        return jsonify(success=False, error='Brak uprawnień (wymagany Lider / Admin / MasterAdmin).'), 403
    data = request.get_json(silent=True) or {}
    item_id = data.get('id')
    if not item_id:
        return jsonify(success=False, error='Brak ID rolki.'), 400
    ok, msg = Lp01Service.cancel_split_and_merge_to_mother(
        item_id=int(item_id),
        mother_sscc=data.get('mother_sscc'),
        user_login=session.get('login', 'nieznany'),
        linia=data.get('linia', 'AGRO'),
        reason=data.get('reason') or '',
    )
    return jsonify(success=ok, message=msg, error=None if ok else msg), (200 if ok else 400)
