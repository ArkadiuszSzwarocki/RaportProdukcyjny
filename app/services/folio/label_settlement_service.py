"""CQRS command service executing atomic 1:1 bag-to-label FIFO deduction on LP01."""
from __future__ import annotations

from datetime import datetime

from app.dto.label_settlement_dto import LabelBatchRecord, LabelDeductionEvent
from app.repositories.agro_label_repository import AgroLabelRepository
from app.services.folio.folio_queries import FolioQueries
from app.services.folio.label_queries import AgroLabelQueries
from app.utils.label_naming import normalize_label_key


class AgroLabelSettlementService:
    """Deduct 1 label per machine-counter bag from LP01 in FIFO order upon order closure."""

    @staticmethod
    def apply_fifo_deductions(
        cursor,
        *,
        plan_id: int,
        counter_bags: int,
        user_login: str,
        locked_batches: list[LabelBatchRecord],
    ) -> int:
        """Persist FIFO stock deductions across locked LP01 label batches."""
        remaining_needed = int(counter_bags)
        now_dt = datetime.now()
        deductions_count = 0

        for batch in locked_batches:
            if remaining_needed <= 0:
                break
            batch_available = int(round(batch.stock_qty))
            if batch_available <= 0:
                continue

            take_szt = min(batch_available, remaining_needed)
            after_qty = float(max(batch_available - take_szt, 0))

            AgroLabelRepository.update_label_batch_stock(
                cursor,
                batch_id=batch.batch_id,
                remaining_qty=after_qty,
                now_dt=now_dt,
            )
            AgroLabelRepository.insert_label_settlement_ledger(
                cursor,
                LabelDeductionEvent(
                    plan_id=plan_id,
                    opakowanie_id=batch.batch_id,
                    nr_palety=batch.pallet_sscc,
                    nr_partii=batch.batch_number,
                    nazwa_etykiety=batch.name,
                    ilosc_zuzyta=take_szt,
                    stan_przed=float(batch_available),
                    stan_po=after_qty,
                    licznik_workow=counter_bags,
                    user_login=user_login,
                ),
                now_dt=now_dt,
            )
            remaining_needed -= take_szt
            deductions_count += 1

        return deductions_count

    @staticmethod
    def settle_order_labels(
        cursor,
        plan_id: int,
        user_login: str,
        *,
        plan_context: dict | None = None,
        closing_counter: int | None = None,
        allow_shortfall: bool = False,
    ) -> tuple[bool, str | None, dict]:
        """Settle required labels inside the active order-closure DB transaction."""
        if plan_context is not None:
            is_bagged = FolioQueries.is_bagged_workowanie_plan(
                plan_context.get('sekcja'),
                plan_context.get('produkt'),
                plan_context.get('typ_produkcji'),
                plan_context.get('typ_opakowania'),
            )
            if not is_bagged or not plan_context.get('etykieta_id'):
                return True, None, {'required_szt': 0, 'settled_szt': 0}

        if AgroLabelRepository.has_settled_labels_for_plan(cursor, plan_id):
            settled = AgroLabelRepository.fetch_settled_labels_sum(cursor, plan_id)
            return True, None, {
                'required_szt': settled,
                'settled_szt': settled,
                'idempotent': True,
            }

        req = AgroLabelQueries.resolve_label_requirement(cursor, plan_id)
        if not req.requires_label:
            return True, None, {'required_szt': 0, 'settled_szt': 0}

        counter_bags = AgroLabelRepository.fetch_closed_rolls_counter_bags(cursor, plan_id)
        if counter_bags <= 0 and closing_counter is not None:
            start_cnt = int(req.start_machine_counter)
            if 0 < start_cnt < closing_counter:
                counter_bags = int(closing_counter - start_cnt)

        if counter_bags <= 0:
            return True, None, {
                'required_szt': 0,
                'settled_szt': 0,
                'label_name': req.label_name,
            }

        locked_batches = [
            batch
            for batch in AgroLabelRepository.fetch_lp01_label_batches(cursor, for_update=True)
            if normalize_label_key(batch.name) == req.label_key
        ]
        available_szt = int(round(sum(batch.stock_qty for batch in locked_batches)))

        if available_szt < counter_bags:
            deficit = counter_bags - available_szt
            if not allow_shortfall:
                error_msg = (
                    f"Nie można zakończyć zlecenia #{plan_id}: licznik maszyny pakującej "
                    f"wykazał {counter_bags} zużytych worków (= {counter_bags} szt. etykiet "
                    f"„{req.label_name}”), a na stanowisku LP01 dostępnych jest tylko "
                    f"{available_szt} szt. (brakuje {deficit} szt.). "
                    "Wydaj brakujące etykiety skanerem na LP01."
                )
                return False, error_msg, {
                    'required_szt': counter_bags,
                    'available_szt': available_szt,
                    'deficit_szt': deficit,
                    'label_name': req.label_name,
                }
            deduct_qty = min(available_szt, counter_bags)
            batches_used = (
                AgroLabelSettlementService.apply_fifo_deductions(
                    cursor,
                    plan_id=plan_id,
                    counter_bags=deduct_qty,
                    user_login=user_login,
                    locked_batches=locked_batches,
                )
                if deduct_qty > 0
                else 0
            )
            return True, None, {
                'required_szt': counter_bags,
                'settled_szt': deduct_qty,
                'deficit_szt': deficit,
                'batches_used': batches_used,
                'label_name': req.label_name,
                'override_shortfall': True,
            }

        batches_used = AgroLabelSettlementService.apply_fifo_deductions(
            cursor,
            plan_id=plan_id,
            counter_bags=counter_bags,
            user_login=user_login,
            locked_batches=locked_batches,
        )
        return True, None, {
            'required_szt': counter_bags,
            'settled_szt': counter_bags,
            'batches_used': batches_used,
            'label_name': req.label_name,
        }
