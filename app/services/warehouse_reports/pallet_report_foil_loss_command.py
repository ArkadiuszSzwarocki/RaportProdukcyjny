"""CQRS command service for MasterAdmin foil loss editing in pallet reports."""
from __future__ import annotations

from app.core.audit import audit_log
from app.core.database import get_db_connection
from app.repositories.pallet_report_foil_loss_repository import (
    PalletReportFoilLossRepository,
)

_ALLOWED_LINES = {'AGRO', 'PSD'}
_MIN_LOSS = -1_000_000
_MAX_LOSS = 1_000_000


class PalletReportFoilLossCommand:  # pylint: disable=too-few-public-methods
    """Persist or reset MasterAdmin foil loss overrides on production pallet reports."""

    @staticmethod
    def _validate_inputs(
        linia: str,
        plan_id: int,
        raw_value,
    ) -> tuple[str | None, int | None, int | None, bool, str | None]:
        """Validate line, plan_id, and optional integer foil loss override."""
        line_norm = str(linia or '').strip().upper()
        if line_norm not in _ALLOWED_LINES:
            return None, None, None, False, (
                'Nieprawidłowa linia produkcyjna (dozwolone: AGRO, PSD).'
            )

        try:
            plan_id_int = int(plan_id)
        except (TypeError, ValueError):
            plan_id_int = 0
        if plan_id_int <= 0:
            return None, None, None, False, 'Nieprawidłowy identyfikator zlecenia.'

        if raw_value is None or str(raw_value).strip() == '':
            return line_norm, plan_id_int, None, True, None

        try:
            parsed_val = int(str(raw_value).strip())
        except (TypeError, ValueError):
            return None, None, None, False, 'Strata folii musi być liczbą całkowitą (szt.).'
        if parsed_val < _MIN_LOSS or parsed_val > _MAX_LOSS:
            return None, None, None, False, (
                'Wartość straty folii jest poza dopuszczalnym zakresem.'
            )
        return line_norm, plan_id_int, parsed_val, False, None

    @staticmethod
    def save_override(
        *,
        linia: str,
        plan_id: int,
        raw_value,
        user_login: str,
    ) -> tuple[bool, str, dict, int]:
        """Validate and persist a manual foil loss override or reset to auto."""
        line_norm, plan_id_int, parsed_val, reset_to_auto, err = (
            PalletReportFoilLossCommand._validate_inputs(linia, plan_id, raw_value)
        )
        if err or line_norm is None or plan_id_int is None:
            return False, err or 'Nieprawidłowe dane wejściowe.', {}, 400

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            PalletReportFoilLossRepository.ensure_table(cursor)
            if not PalletReportFoilLossRepository.plan_exists(cursor, line_norm, plan_id_int):
                return (
                    False,
                    f'Nie znaleziono zlecenia #{plan_id_int} w linii {line_norm}.',
                    {},
                    404,
                )

            if reset_to_auto:
                PalletReportFoilLossRepository.delete_override(
                    cursor, linia=line_norm, plan_id=plan_id_int
                )
                conn.commit()
                audit_log(
                    'Reset straty folii w raporcie palet',
                    f'linia={line_norm}, plan_id={plan_id_int}, user={user_login}',
                )
                return (
                    True,
                    'Przywrócono automatyczne wyliczenie straty folii.',
                    {'strata_szt': None, 'is_override': False},
                    200,
                )

            PalletReportFoilLossRepository.upsert_override(
                cursor,
                linia=line_norm,
                plan_id=plan_id_int,
                strata_szt=int(parsed_val),
                user_login=user_login,
            )
            conn.commit()
            audit_log(
                'Korekta straty folii w raporcie palet',
                (
                    f'linia={line_norm}, plan_id={plan_id_int}, '
                    f'strata_szt={parsed_val}, user={user_login}'
                ),
            )
            return (
                True,
                'Zapisano korektę straty folii w raporcie.',
                {'strata_szt': int(parsed_val), 'is_override': True, 'updated_by': user_login},
                200,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, 'Błąd zapisu korekty straty folii.', {}, 500
        finally:
            conn.close()
