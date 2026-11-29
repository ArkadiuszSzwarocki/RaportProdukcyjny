"""Immutable DTOs for AGRO 1:1 bag-to-label settlement."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LabelBatchRecord:
    """Active label batch located on LP01/MASZYNA."""

    batch_id: int
    name: str
    packaging_type: str
    stock_qty: float
    location: str
    pallet_sscc: str
    batch_number: str


@dataclass(frozen=True)
class LabelOrderRequirement:
    """Resolved label requirement for an AGRO production order."""

    plan_id: int
    requires_label: bool
    etykieta_id: int | None
    label_key: str
    label_name: str
    start_machine_counter: int
    stop_machine_counter: int


@dataclass(frozen=True)
class LabelDeductionEvent:  # pylint: disable=too-many-instance-attributes
    """Single FIFO batch deduction record persisted during order completion."""

    plan_id: int
    opakowanie_id: int
    nr_palety: str
    nr_partii: str
    nazwa_etykiety: str
    ilosc_zuzyta: int
    stan_przed: float
    stan_po: float
    licznik_workow: int
    user_login: str
