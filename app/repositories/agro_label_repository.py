"""Data access repository for AGRO label catalog resolution and LP01 FIFO settlement."""
from __future__ import annotations

from datetime import datetime

from app.core.database import get_table_name
from app.dto.label_settlement_dto import LabelBatchRecord, LabelDeductionEvent


def _col(row, key: str, idx: int, default=None):
    """Extract column value safely from either a dict row or a positional tuple."""
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    return row[idx] if len(row) > idx else default


def _safe_int(val, default: int = 0) -> int:
    """Convert database value to int without failing on mock or malformed values."""
    try:
        return int(val) if val is not None else default
    except (ValueError, TypeError):
        return default


def _safe_float(val, default: float = 0.0) -> float:
    """Convert database value to float without failing on mock or malformed values."""
    try:
        return float(val) if val is not None else default
    except (ValueError, TypeError):
        return default


class AgroLabelRepository:
    """Pure SQL operations for warehouse label options and 1:1 order settlement."""

    @staticmethod
    def fetch_all_label_packaging_rows(cursor) -> list[dict]:
        """Fetch all label rows from magazyn_opakowania ordered by active stock priority."""
        cursor.execute(
            """
            SELECT id, nazwa, COALESCE(typ_opakowania, '') AS typ_opakowania,
                   COALESCE(stan_magazynowy, 0) AS stan_magazynowy,
                   COALESCE(lokalizacja, '') AS lokalizacja,
                   COALESCE(is_blocked, 0) AS is_blocked
            FROM magazyn_opakowania
            WHERE LOWER(COALESCE(nazwa, '')) LIKE '%%etykiet%%'
               OR LOWER(COALESCE(typ_opakowania, '')) LIKE '%%etykiet%%'
            ORDER BY
              (UPPER(COALESCE(lokalizacja, '')) NOT IN (
                  'LP01', 'MASZYNA', 'ZUŻYTE', 'ZUZYTE', 'ARCHIWUM', 'BRAK'
              ) AND COALESCE(stan_magazynowy, 0) > 0) DESC,
              (UPPER(COALESCE(lokalizacja, '')) IN ('LP01', 'MASZYNA')
               AND COALESCE(stan_magazynowy, 0) > 0) DESC,
              id ASC
            """
        )
        rows = cursor.fetchall() or []
        return [
            {
                'id': _safe_int(_col(r, 'id', 0, 0)),
                'nazwa': str(_col(r, 'nazwa', 1, '') or ''),
                'typ_opakowania': str(_col(r, 'typ_opakowania', 2, '') or ''),
                'stan_magazynowy': _safe_float(_col(r, 'stan_magazynowy', 3, 0.0)),
                'lokalizacja': str(_col(r, 'lokalizacja', 4, '') or ''),
                'is_blocked': bool(_col(r, 'is_blocked', 5, 0)),
            }
            for r in rows
        ]

    @staticmethod
    def fetch_legacy_dictionary_labels(cursor) -> list[dict]:
        """Fetch rows from legacy slownik_etykiety_agro table."""
        cursor.execute("SELECT id, nazwa FROM slownik_etykiety_agro ORDER BY id ASC")
        rows = cursor.fetchall() or []
        return [
            {
                'id': _safe_int(_col(r, 'id', 0, 0)),
                'nazwa': str(_col(r, 'nazwa', 1, '') or ''),
            }
            for r in rows
        ]

    @staticmethod
    def fetch_packaging_by_id(cursor, packaging_id: int) -> dict | None:
        """Fetch a single magazyn_opakowania row by primary key."""
        cursor.execute(
            """
            SELECT id, nazwa, COALESCE(typ_opakowania, '') AS typ_opakowania,
                   COALESCE(lokalizacja, '') AS lokalizacja,
                   COALESCE(stan_magazynowy, 0) AS stan_magazynowy
            FROM magazyn_opakowania
            WHERE id = %s
            LIMIT 1
            """,
            (packaging_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            'id': _safe_int(_col(row, 'id', 0, 0)),
            'nazwa': str(_col(row, 'nazwa', 1, '') or ''),
            'typ_opakowania': str(_col(row, 'typ_opakowania', 2, '') or ''),
            'lokalizacja': str(_col(row, 'lokalizacja', 3, '') or ''),
            'stan_magazynowy': _safe_float(_col(row, 'stan_magazynowy', 4, 0.0)),
        }

    @staticmethod
    def fetch_legacy_label_by_id(cursor, label_id: int) -> dict | None:
        """Fetch a single slownik_etykiety_agro row by primary key."""
        cursor.execute(
            "SELECT id, nazwa FROM slownik_etykiety_agro WHERE id = %s LIMIT 1",
            (label_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return {
            'id': _safe_int(_col(row, 'id', 0, 0)),
            'nazwa': str(_col(row, 'nazwa', 1, '') or ''),
        }

    @staticmethod
    def fetch_plan_label_context(cursor, plan_id: int) -> dict | None:
        """Fetch AGRO plan fields required to determine 1:1 label settlement."""
        table_plan = get_table_name('plan_produkcji', 'AGRO')
        cursor.execute(
            f"""
            SELECT id, produkt, sekcja, COALESCE(typ_produkcji, '') AS typ_produkcji,
                   COALESCE(typ_opakowania, '') AS typ_opakowania,
                   etykieta_id,
                   COALESCE(start_machine_counter, 0) AS start_machine_counter,
                   COALESCE(stop_machine_counter, 0) AS stop_machine_counter
            FROM {table_plan}
            WHERE id = %s
            LIMIT 1
            """,
            (plan_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        raw_etykieta = _col(row, 'etykieta_id', 5, None)
        return {
            'id': int(_col(row, 'id', 0, 0)),
            'produkt': str(_col(row, 'produkt', 1, '') or ''),
            'sekcja': str(_col(row, 'sekcja', 2, '') or ''),
            'typ_produkcji': str(_col(row, 'typ_produkcji', 3, '') or ''),
            'typ_opakowania': str(_col(row, 'typ_opakowania', 4, '') or ''),
            'etykieta_id': int(raw_etykieta) if raw_etykieta is not None else None,
            'start_machine_counter': int(_col(row, 'start_machine_counter', 6, 0) or 0),
            'stop_machine_counter': int(_col(row, 'stop_machine_counter', 7, 0) or 0),
        }

    @staticmethod
    def fetch_closed_rolls_counter_bags(cursor, plan_id: int) -> int:
        """Sum positive machine counter deltas across all closed film rolls of an order."""
        cursor.execute(
            """
            SELECT COALESCE(
                SUM(GREATEST(COALESCE(licznik_stop, 0) - COALESCE(licznik_start, 0), 0)),
                0
            ) AS counter_bags
            FROM agro_workowanie_rozliczenie
            WHERE plan_id = %s
              AND typ_zdarzenia = 'ZAMKNIECIE'
            """,
            (plan_id,),
        )
        row = cursor.fetchone()
        return int(round(float(_col(row, 'counter_bags', 0, 0) or 0)))

    @staticmethod
    def has_settled_labels_for_plan(cursor, plan_id: int) -> bool:
        """Return True if label consumption has already been settled for plan_id."""
        cursor.execute(
            "SELECT 1 FROM agro_plan_etykiety_rozliczenie WHERE plan_id = %s LIMIT 1",
            (plan_id,),
        )
        return cursor.fetchone() is not None

    @staticmethod
    def fetch_settled_labels_sum(cursor, plan_id: int) -> int:
        """Return total already-settled label count for plan_id."""
        cursor.execute(
            """
            SELECT COALESCE(SUM(ilosc_zuzyta), 0) AS settled_total
            FROM agro_plan_etykiety_rozliczenie
            WHERE plan_id = %s
            """,
            (plan_id,),
        )
        row = cursor.fetchone()
        return int(_col(row, 'settled_total', 0, 0) or 0)

    @staticmethod
    def fetch_lp01_label_batches(cursor, *, for_update: bool = False) -> list[LabelBatchRecord]:
        """Fetch active unblocked label batches on LP01/MASZYNA in FIFO order."""
        lock_clause = 'FOR UPDATE' if for_update else ''
        cursor.execute(
            f"""
            SELECT id, nazwa, COALESCE(typ_opakowania, '') AS typ_opakowania,
                   COALESCE(stan_magazynowy, 0) AS stan_magazynowy,
                   COALESCE(lokalizacja, '') AS lokalizacja,
                   COALESCE(nr_palety, '') AS nr_palety,
                   COALESCE(nr_partii, '') AS nr_partii
            FROM magazyn_opakowania
            WHERE COALESCE(stan_magazynowy, 0) > 0
              AND COALESCE(is_blocked, 0) = 0
              AND UPPER(COALESCE(lokalizacja, '')) IN ('LP01', 'MASZYNA')
              AND (
                  LOWER(COALESCE(nazwa, '')) LIKE '%%etykiet%%'
                  OR LOWER(COALESCE(typ_opakowania, '')) LIKE '%%etykiet%%'
              )
            ORDER BY created_at ASC, id ASC
            {lock_clause}
            """
        )
        rows = cursor.fetchall() or []
        return [
            LabelBatchRecord(
                batch_id=int(_col(r, 'id', 0, 0)),
                name=str(_col(r, 'nazwa', 1, '') or ''),
                packaging_type=str(_col(r, 'typ_opakowania', 2, '') or ''),
                stock_qty=float(_col(r, 'stan_magazynowy', 3, 0.0) or 0.0),
                location=str(_col(r, 'lokalizacja', 4, '') or ''),
                pallet_sscc=str(_col(r, 'nr_palety', 5, '') or ''),
                batch_number=str(_col(r, 'nr_partii', 6, '') or ''),
            )
            for r in rows
        ]

    @staticmethod
    def update_label_batch_stock(
        cursor,
        batch_id: int,
        remaining_qty: float,
        now_dt: datetime,
    ) -> None:
        """Update remaining LP01 label stock or mark the batch ZUŻYTE when depleted."""
        if remaining_qty > 0:
            cursor.execute(
                """
                UPDATE magazyn_opakowania
                SET stan_magazynowy = %s, updated_at = %s
                WHERE id = %s
                """,
                (float(remaining_qty), now_dt, batch_id),
            )
        else:
            cursor.execute(
                """
                UPDATE magazyn_opakowania
                SET stan_magazynowy = 0, lokalizacja = 'ZUŻYTE', updated_at = %s
                WHERE id = %s
                """,
                (now_dt, batch_id),
            )

    @staticmethod
    def insert_label_settlement_ledger(
        cursor,
        event: LabelDeductionEvent,
        now_dt: datetime,
    ) -> None:
        """Write atomic audit trail across agro_plan_etykiety_rozliczenie and warehouse ledgers."""
        cursor.execute(
            """
            INSERT INTO agro_plan_etykiety_rozliczenie
            (plan_id, opakowanie_id, nr_palety, nr_partii, nazwa_etykiety,
             ilosc_zuzyta, stan_przed, stan_po, licznik_workow, autor_login, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                event.plan_id,
                event.opakowanie_id,
                event.nr_palety or None,
                event.nr_partii or None,
                event.nazwa_etykiety,
                int(event.ilosc_zuzyta),
                float(event.stan_przed),
                float(event.stan_po),
                int(event.licznik_workow),
                event.user_login,
                now_dt,
            ),
        )

        has_remainder = event.stan_po > 0
        target_loc = 'LP01' if has_remainder else 'ZUŻYTE'
        comment = (
            f"Automatyczne rozliczenie etykiet 1:1 (plan #{event.plan_id}): "
            f"-{event.ilosc_zuzyta} szt., pozostało na LP01: {int(round(event.stan_po))} szt."
        )

        table_agro_ruch = get_table_name('magazyn_ruch', 'AGRO')
        cursor.execute(
            f"""
            INSERT INTO {table_agro_ruch}
            (surowiec_id, surowiec_nazwa, lokalizacja, typ_ruchu, ilosc, ilosc_po,
             status, autor_login, autor_data, plan_id, komentarz)
            VALUES (%s, %s, %s, 'ZUZYCIE_ETYKIET_ZLECENIE', %s, %s,
                    'POTWIERDZONE', %s, %s, %s, %s)
            """,
            (
                event.opakowanie_id,
                event.nazwa_etykiety,
                target_loc,
                -float(event.ilosc_zuzyta),
                float(event.stan_po),
                event.user_login,
                now_dt,
                event.plan_id,
                comment,
            ),
        )

        cursor.execute(
            """
            INSERT INTO palety_historia
            (paleta_id, nr_palety, linia, typ_palety, entity_type, akcja,
             lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login, data_ruchu,
             quantity_before, quantity_after)
            VALUES (%s, %s, 'AGRO', 'opakowanie', 'opakowanie', %s,
                    'LP01', %s, %s, %s, %s, %s, %s)
            """,
            (
                event.opakowanie_id,
                event.nr_palety or None,
                'ZUZYCIE_ETYKIET' if has_remainder else 'ARCHIWIZACJA_LP01',
                target_loc,
                comment,
                event.user_login,
                now_dt,
                float(event.stan_przed),
                float(event.stan_po),
            ),
        )

        if not has_remainder and event.ilosc_zuzyta > 0:
            cursor.execute(
                """
                INSERT INTO magazyn_archiwum
                (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii,
                 waga_ostatnia, lokalizacja_ostatnia, data_archiwizacji, user_login, komentarz)
                VALUES (%s, %s, %s, 'Opakowanie', 'AGRO', %s,
                        %s, 'LP01', %s, %s, %s)
                """,
                (
                    event.opakowanie_id,
                    event.nr_palety or None,
                    event.nazwa_etykiety,
                    event.nr_partii or None,
                    float(event.ilosc_zuzyta),
                    now_dt,
                    event.user_login,
                    comment,
                ),
            )
