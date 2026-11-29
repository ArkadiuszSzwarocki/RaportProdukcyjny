"""Authorization helper for internal warehouse transfer acceptance."""
from __future__ import annotations

from flask import current_app, session

from app.core.contexts import inject_role_permissions
from app.core.navigation_group_permissions import group_allowed
from app.core.production_permissions import _page_allowed
from app.decorators import _normalize_role
from app.repositories.user_permission_override_repository import (
    user_permission_override_repository,
)

_DIRECT_TRANSFER_ROLES = {
    'masteradmin',
    'admin',
    'administrator',
    'zarzad',
    'kierownik',
    'lider',
    'magazynier',
}


def _has_transfer_subpage_permission(*, write: bool = True) -> bool:
    """Return True when current user has access to magazyn.return or magazyn.pending."""
    helpers = inject_role_permissions()
    role_has_access = helpers['role_has_access']
    role_is_readonly = helpers['role_is_readonly']
    return any(
        role_has_access(key) and not (write and role_is_readonly(key))
        for key in ('magazyn.return', 'magazyn.pending')
    )


def central_transfer_hall_allowed(
    hall: str,
    *,
    write: bool = True,
    page_checker=None,
) -> bool:
    """Check hall access for Centrala transfers even when magazyn.view is denied."""
    checker = page_checker or _page_allowed
    if checker(hall, 'magazyn', write=write):
        return True
    if not session.get('zalogowany') or not session.get('user_id'):
        return False

    try:
        overrides = user_permission_override_repository.get_user_overrides(
            int(session['user_id']), strict=True
        )
    except Exception:  # pylint: disable=broad-exception-caught
        current_app.logger.exception('Cannot verify transfer hall overrides')
        return False

    hall_key = f'{hall.lower()}.magazyn'
    if hall_key in overrides:
        return bool(
            overrides[hall_key]['access']
            and not (write and overrides[hall_key]['readonly'])
        )

    view_denied = 'magazyn.view' in overrides and not overrides['magazyn.view']['access']
    return bool(view_denied and _has_transfer_subpage_permission(write=write))


def _line_scope_allowed(line_norm: str) -> bool:
    """Validate warehouse hall scope for transfer acceptance without leaking OSIP access."""
    if line_norm == 'OSIP':
        return bool(group_allowed('osip') and _page_allowed('OSIP', 'magazyn', write=True))
    if line_norm == 'ALL':
        return any(central_transfer_hall_allowed(h, write=True) for h in ('PSD', 'AGRO'))
    if line_norm in {'PSD', 'AGRO'}:
        return central_transfer_hall_allowed(line_norm, write=True)
    return False


def can_accept_internal_transfer(
    *,
    item: dict | None = None,
    linia: str = 'ALL',
) -> bool:
    """Return True if current user may accept an internal warehouse transfer item."""
    if not session.get('zalogowany'):
        return False

    role = _normalize_role(session.get('rola') or session.get('role'))
    if role == 'masteradmin':
        return True

    line_norm = str(linia or 'ALL').strip().upper()
    if line_norm in {'', 'CENTRALA'}:
        line_norm = 'ALL'
    if not _line_scope_allowed(line_norm):
        return False

    if isinstance(item, dict) and item.get('return_approval_login'):
        approver = str(item['return_approval_login']).casefold()
        current_login = str(session.get('login') or '').casefold()
        if approver and approver == current_login:
            return True

    if role in _DIRECT_TRANSFER_ROLES or role.startswith('lider'):
        return True

    return _has_transfer_subpage_permission(write=True)
