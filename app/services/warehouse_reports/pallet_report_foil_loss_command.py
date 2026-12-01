"""CQRS command service for MasterAdmin foil loss editing & notes in pallet reports."""
from __future__ import annotations

from app.core.audit import audit_log
from app.core.database import get_db_connection
from app.repositories.pallet_report_foil_loss_repository import (
    PalletReportFoilLossRepository,
)

_ALLOWED_LINES = {'AGRO', 'PSD'}
_MIN_LOSS = -1_000_000
_MAX_LOSS = 1_000_000
_MAX_NOTE_LEN = 500


class PalletReportFoilLossCommand:
    """Persist/reset MasterAdmin foil loss overrides and description notes."""

    @staticmethod
    def _validate_target(linia: str, plan_id) -> tuple[str | None, int | None, str | None]:
        line_norm = str(linia or '').strip().upper()
        if line_norm not in _ALLOWED_LINES:
            return None, None, 'Nieprawidłowa linia produkcyjna (dozwolone: AGRO, PSD).'

        try:
            plan_id_int = int(plan_id)
        except (TypeError, ValueError):
            plan_id_int = 0
        if plan_id_int <= 0:
            return None, None, 'Nieprawidłowy identyfikator zlecenia.'
        return line_norm, plan_id_int, None

    @staticmethod
    def _validate_inputs(
        linia: str,
        plan_id: int,
        raw_value,
    ) -> tuple[str | None, int | None, int | None, bool, str | None]:
        """Validate line, plan_id, and optional integer foil loss override."""
        line_norm, plan_id_int, err = PalletReportFoilLossCommand._validate_target(linia, plan_id)
        if err or line_norm is None or plan_id_int is None:
            return None, None, None, False, err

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
        user_id=None,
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
                    {
                        'strata_szt': None,
                        'is_override': False,
                        'updated_by': '',
                        'updated_by_name': '',
                        'updated_at': '',
                    },
                    200,
                )

            full_name = PalletReportFoilLossRepository.resolve_user_full_name(
                cursor, user_login, user_id=user_id
            )
            updated_at_str = PalletReportFoilLossRepository.upsert_override(
                cursor,
                linia=line_norm,
                plan_id=plan_id_int,
                strata_szt=int(parsed_val),
                user_login=user_login,
                user_full_name=full_name,
            )
            conn.commit()
            audit_log(
                'Korekta straty folii w raporcie palet',
                (
                    f'linia={line_norm}, plan_id={plan_id_int}, '
                    f'strata_szt={parsed_val}, user={user_login}, name={full_name}'
                ),
            )
            return (
                True,
                'Zapisano korektę straty folii w raporcie.',
                {
                    'strata_szt': int(parsed_val),
                    'is_override': True,
                    'updated_by': user_login,
                    'updated_by_name': full_name,
                    'updated_at': updated_at_str,
                },
                200,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, 'Błąd zapisu korekty straty folii.', {}, 500
        finally:
            conn.close()

    @staticmethod
    def add_note(
        *,
        linia: str,
        plan_id: int,
        opis: str,
        user_login: str,
        user_id=None,
    ) -> tuple[bool, str, dict, int]:
        """Validate and insert a new description note under foil loss."""
        line_norm, plan_id_int, err = PalletReportFoilLossCommand._validate_target(linia, plan_id)
        if err or line_norm is None or plan_id_int is None:
            return False, err or 'Nieprawidłowe dane wejściowe.', {}, 400

        text = str(opis or '').strip()
        if not text:
            return False, 'Wpisz treść opisu.', {}, 400
        if len(text) > _MAX_NOTE_LEN:
            text = text[:_MAX_NOTE_LEN]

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
            full_name = PalletReportFoilLossRepository.resolve_user_full_name(
                cursor, user_login, user_id=user_id
            )
            note = PalletReportFoilLossRepository.add_note(
                cursor,
                linia=line_norm,
                plan_id=plan_id_int,
                opis=text,
                user_login=user_login,
                user_full_name=full_name,
            )
            conn.commit()
            audit_log(
                'Dodano opis korekty straty folii',
                f'linia={line_norm}, plan_id={plan_id_int}, note_id={note["id"]}, name={full_name}',
            )
            return True, 'Dodano opis.', {'note': note}, 200
        except Exception:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, 'Błąd dodawania opisu.', {}, 500
        finally:
            conn.close()

    @staticmethod
    def delete_note(*, note_id: int, user_login: str) -> tuple[bool, str, dict, int]:
        """Delete a single description note by ID."""
        try:
            nid = int(note_id)
        except (TypeError, ValueError):
            nid = 0
        if nid <= 0:
            return False, 'Nieprawidłowy identyfikator opisu.', {}, 400

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            PalletReportFoilLossRepository.ensure_table(cursor)
            deleted = PalletReportFoilLossRepository.delete_note(cursor, nid)
            if not deleted:
                conn.rollback()
                return False, 'Nie znaleziono wskazanego opisu.', {}, 404
            conn.commit()
            audit_log(
                'Usunięto opis korekty straty folii',
                f'note_id={nid}, user={user_login}',
            )
            return True, 'Usunięto opis.', {'deleted_id': nid}, 200
        except Exception:  # pylint: disable=broad-exception-caught
            conn.rollback()
            return False, 'Błąd usuwania opisu.', {}, 500
        finally:
            conn.close()
