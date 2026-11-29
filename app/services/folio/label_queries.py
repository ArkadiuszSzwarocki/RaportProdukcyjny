"""CQRS read-side queries for AGRO label catalog unification and 1:1 coverage preview."""
from __future__ import annotations

from app.core.database import get_db_connection
from app.dto.label_settlement_dto import LabelOrderRequirement
from app.repositories.agro_label_repository import AgroLabelRepository
from app.services.folio.folio_queries import FolioQueries, NON_WAREHOUSE_LOCATIONS
from app.utils.label_naming import (
    format_label_display_name,
    is_label_packaging,
    normalize_label_key,
)


class AgroLabelQueries:
    """Read-only queries resolving warehouse labels and order completion previews."""

    @staticmethod
    def get_planning_label_options(cursor) -> list[dict]:
        """Return deduplicated warehouse label options with legacy dictionary fallback."""
        wh_rows = AgroLabelRepository.fetch_all_label_packaging_rows(cursor)
        grouped: dict[str, dict] = {}
        used_ids: set[int] = set()

        for row in wh_rows:
            raw_name = row['nazwa'].strip()
            key = normalize_label_key(raw_name)
            if not key:
                continue
            used_ids.add(int(row['id']))
            loc_upper = row['lokalizacja'].strip().upper()
            qty = float(row['stan_magazynowy'] or 0.0) if not row['is_blocked'] else 0.0
            in_wh = loc_upper not in NON_WAREHOUSE_LOCATIONS and qty > 0
            on_lp01 = loc_upper in ('LP01', 'MASZYNA') and qty > 0

            if key not in grouped:
                grouped[key] = {
                    'id': int(row['id']),
                    'nazwa': format_label_display_name(raw_name),
                    'stan_magazynowy': int(round(qty)) if in_wh else 0,
                    'stan_lp01': int(round(qty)) if on_lp01 else 0,
                }
            else:
                if in_wh:
                    grouped[key]['stan_magazynowy'] += int(round(qty))
                elif on_lp01:
                    grouped[key]['stan_lp01'] += int(round(qty))

        # Preserve legacy dictionary entries not yet received into magazyn_opakowania
        legacy_rows = AgroLabelRepository.fetch_legacy_dictionary_labels(cursor)
        for leg in legacy_rows:
            key = normalize_label_key(leg['nazwa'])
            leg_id = int(leg['id'])
            if key and key not in grouped and leg_id not in used_ids:
                grouped[key] = {
                    'id': leg_id,
                    'nazwa': format_label_display_name(leg['nazwa']),
                    'stan_magazynowy': 0,
                    'stan_lp01': 0,
                }

        options = list(grouped.values())
        options.sort(key=lambda item: item['nazwa'].lower())
        return options

    @staticmethod
    def build_canonical_label_id_map(cursor) -> dict[int, int]:
        """Build an O(1) lookup mapping warehouse or legacy label IDs to canonical option IDs."""
        wh_rows = AgroLabelRepository.fetch_all_label_packaging_rows(cursor)
        canonical_by_key: dict[str, int] = {}
        id_map: dict[int, int] = {}

        for row in wh_rows:
            key = normalize_label_key(row['nazwa'])
            row_id = int(row['id'])
            if not key:
                continue
            if key not in canonical_by_key:
                canonical_by_key[key] = row_id
            id_map[row_id] = canonical_by_key[key]

        for leg in AgroLabelRepository.fetch_legacy_dictionary_labels(cursor):
            key = normalize_label_key(leg['nazwa'])
            leg_id = int(leg['id'])
            if not key:
                continue
            if key in canonical_by_key and leg_id not in id_map:
                id_map[leg_id] = canonical_by_key[key]
            elif leg_id not in id_map:
                id_map[leg_id] = leg_id

        return id_map

    @staticmethod
    def _extract_target_label_key(cursor, candidate_id: int) -> tuple[int | None, str]:
        """Return (immediate_warehouse_id, normalized_key) for a candidate integer ID."""
        pkg_row = AgroLabelRepository.fetch_packaging_by_id(cursor, candidate_id)
        if pkg_row and is_label_packaging(pkg_row['nazwa'], pkg_row['typ_opakowania']):
            loc_upper = pkg_row['lokalizacja'].strip().upper()
            if loc_upper not in NON_WAREHOUSE_LOCATIONS:
                return int(pkg_row['id']), ''
            return None, normalize_label_key(pkg_row['nazwa'])

        legacy_row = AgroLabelRepository.fetch_legacy_label_by_id(cursor, candidate_id)
        if legacy_row:
            return None, normalize_label_key(legacy_row['nazwa'])
        return None, ''

    @staticmethod
    def resolve_warehouse_label_id(cursor, label_ref) -> int | None:
        """Resolve a submitted label ID or name to a canonical warehouse label ID."""
        if label_ref in (None, '', 'None'):
            return None

        target_key = ''
        candidate_id: int | None = None

        try:
            candidate_id = int(label_ref)
        except (ValueError, TypeError):
            target_key = normalize_label_key(str(label_ref))

        if candidate_id is not None:
            direct_id, target_key = AgroLabelQueries._extract_target_label_key(cursor, candidate_id)
            if direct_id is not None:
                return direct_id
            if not target_key:
                return None

        for row in AgroLabelRepository.fetch_all_label_packaging_rows(cursor):
            if normalize_label_key(row['nazwa']) == target_key:
                return int(row['id'])

        for leg in AgroLabelRepository.fetch_legacy_dictionary_labels(cursor):
            if normalize_label_key(leg['nazwa']) == target_key:
                return int(leg['id'])

        return candidate_id

    @staticmethod
    def resolve_label_details_by_id(cursor, etykieta_id: int | None) -> tuple[str, str]:
        """Resolve (normalized_key, display_name) for a plan or recipe etykieta_id."""
        if not etykieta_id:
            return '', ''

        pkg_row = AgroLabelRepository.fetch_packaging_by_id(cursor, int(etykieta_id))
        if pkg_row and is_label_packaging(pkg_row['nazwa'], pkg_row['typ_opakowania']):
            return (
                normalize_label_key(pkg_row['nazwa']),
                format_label_display_name(pkg_row['nazwa']),
            )

        legacy_row = AgroLabelRepository.fetch_legacy_label_by_id(cursor, int(etykieta_id))
        if legacy_row:
            return (
                normalize_label_key(legacy_row['nazwa']),
                format_label_display_name(legacy_row['nazwa']),
            )

        return '', ''

    @staticmethod
    def resolve_label_requirement(cursor, plan_id: int) -> LabelOrderRequirement:
        """Resolve whether an AGRO order requires 1:1 label deduction and which label."""
        plan_ctx = AgroLabelRepository.fetch_plan_label_context(cursor, plan_id)
        if not plan_ctx:
            return LabelOrderRequirement(
                plan_id=plan_id,
                requires_label=False,
                etykieta_id=None,
                label_key='',
                label_name='',
                start_machine_counter=0,
                stop_machine_counter=0,
            )

        is_bagged = FolioQueries.is_bagged_workowanie_plan(
            plan_ctx['sekcja'],
            plan_ctx['produkt'],
            plan_ctx['typ_produkcji'],
            plan_ctx['typ_opakowania'],
        )
        etykieta_id = plan_ctx['etykieta_id']
        if not is_bagged or not etykieta_id:
            return LabelOrderRequirement(
                plan_id=plan_id,
                requires_label=False,
                etykieta_id=etykieta_id,
                label_key='',
                label_name='',
                start_machine_counter=plan_ctx['start_machine_counter'],
                stop_machine_counter=plan_ctx['stop_machine_counter'],
            )

        label_key, label_name = AgroLabelQueries.resolve_label_details_by_id(cursor, etykieta_id)
        return LabelOrderRequirement(
            plan_id=plan_id,
            requires_label=bool(label_key),
            etykieta_id=etykieta_id,
            label_key=label_key,
            label_name=label_name,
            start_machine_counter=plan_ctx['start_machine_counter'],
            stop_machine_counter=plan_ctx['stop_machine_counter'],
        )

    @staticmethod
    def get_order_close_label_preview(
        plan_id: int,
        active_rolls: list[dict] | None = None,
    ) -> dict:
        """Build 1:1 label availability and deficit preview for LP01 and order close modal."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            req = AgroLabelQueries.resolve_label_requirement(cursor, plan_id)
            closed_counter_bags = AgroLabelRepository.fetch_closed_rolls_counter_bags(
                cursor, plan_id
            )
            already_settled = AgroLabelRepository.fetch_settled_labels_sum(cursor, plan_id)
            lp01_batches = (
                [
                    b
                    for b in AgroLabelRepository.fetch_lp01_label_batches(cursor, for_update=False)
                    if normalize_label_key(b.name) == req.label_key
                ]
                if req.requires_label
                else []
            )
        finally:
            conn.close()

        rolls = active_rolls or []
        live_active_bags = sum(
            max(int(r.get('live_zuzyte') or 0), 0)
            for r in rolls
            if not r.get('is_prepared') and r.get('telemetry_available')
        )
        expected_counter_bags = closed_counter_bags + live_active_bags
        lp01_available_szt = int(round(sum(b.stock_qty for b in lp01_batches)))
        remaining_to_settle = max(expected_counter_bags - already_settled, 0)
        deficit_szt = (
            max(remaining_to_settle - lp01_available_szt, 0)
            if req.requires_label and remaining_to_settle > 0
            else 0
        )

        return {
            'requires_label': req.requires_label,
            'etykieta_id': req.etykieta_id,
            'label_name': req.label_name,
            'closed_counter_bags': closed_counter_bags,
            'live_active_bags': live_active_bags,
            'expected_counter_bags': expected_counter_bags,
            'already_settled_szt': already_settled,
            'lp01_available_szt': lp01_available_szt,
            'deficit_szt': deficit_szt,
            'is_blocked': bool(req.requires_label and deficit_szt > 0),
        }
