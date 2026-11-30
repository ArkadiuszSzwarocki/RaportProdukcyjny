"""CQRS read-side queries for MasterAdmin foil loss overrides on pallet reports."""
from __future__ import annotations

from app.repositories.pallet_report_foil_loss_repository import (
    PalletReportFoilLossRepository,
)


class PalletReportFoilLossQueries:  # pylint: disable=too-few-public-methods
    """Read-only lookup of manual foil loss overrides for AGRO/PSD pallet reports."""

    @staticmethod
    def get_overrides_map(cursor, linia: str, plan_ids: list[int]) -> dict[int, dict]:
        """Fetch overrides map safely without failing if table does not exist yet."""
        clean_ids = [int(pid) for pid in plan_ids if pid is not None]
        if not clean_ids:
            return {}
        try:
            return PalletReportFoilLossRepository.fetch_overrides_for_plans(
                cursor, linia.upper(), clean_ids
            )
        except Exception:  # pylint: disable=broad-exception-caught
            return {}
