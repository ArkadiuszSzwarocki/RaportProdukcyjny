"""Domain service for automatic reclassification of 'Standaryzacja ...' production pallets."""

from datetime import datetime
import json
import re
import uuid

from app.db import get_table_name
from app.utils.pallet_id import generate_pallet_id
from app.utils.pallet_label import _format_date, calculate_expiry_date


_STANDARYZACJA_PREFIX_RE = re.compile(r"^\s*standaryzacja\b[\s:\-–—]*", re.IGNORECASE)


def _resolve_expiry_date(production_date_str: str, explicit_expiry: str, plan_shelf_life: str) -> str:
    """Compute ISO expiry date prioritizing the Workowanie plan's termin_przydatnosci."""
    formatted_prod = _format_date(production_date_str) if production_date_str else ""
    shelf_text = str(plan_shelf_life or "").strip()
    if shelf_text:
        computed = calculate_expiry_date(shelf_text, formatted_prod or None, fmt="%Y-%m-%d")
        if computed:
            return computed

    explicit_text = str(explicit_expiry or "").strip()
    if explicit_text:
        computed_explicit = calculate_expiry_date(explicit_text, formatted_prod or None, fmt="%Y-%m-%d")
        if computed_explicit:
            return computed_explicit

    return ""


def _resolve_package_form(typ_opakowania: str, typ_produkcji: str) -> str:
    raw = f"{typ_opakowania or ''} {typ_produkcji or ''}".strip().lower()
    if "bigbag" in raw or "big_bag" in raw or "big bag" in raw or "bb" in raw.split():
        return "big_bag"
    return "bags"


def _row_to_plan_dict(row) -> dict:
    if not row:
        return {}
    if isinstance(row, dict):
        return row
    return {
        "id": row[0],
        "sekcja": row[1],
        "nr_partii": row[2],
        "data_produkcji": row[3],
        "data_planu": row[4],
        "termin_przydatnosci": row[5],
        "typ_opakowania": row[6],
        "typ_produkcji": row[7],
    }


class StandaryzacjaReclassificationService:
    """Reclassifies 'Standaryzacja <raw_material>' production pallets into pending raw-material deliveries."""

    @staticmethod
    def is_standaryzacja_product(product_name) -> bool:
        """Return True when the planned product name triggers Standaryzacja reclassification."""
        text = str(product_name or "").strip()
        if not text:
            return False
        return bool(_STANDARYZACJA_PREFIX_RE.match(text))

    @staticmethod
    def extract_raw_material_name(product_name) -> str:
        """Strip leading 'Standaryzacja' keyword and return the clean target raw material name."""
        text = str(product_name or "").strip()
        cleaned = _STANDARYZACJA_PREFIX_RE.sub("", text).strip()
        return cleaned or text

    @staticmethod
    def _fetch_workowanie_plan_metadata(cursor, table_plan: str, plan_id: int) -> dict:
        """Fetch metadata from the Workowanie plan (resolving child Workowanie plan if plan_id is Zasyp)."""
        if not plan_id:
            return {}
        select_cols = (
            "id, sekcja, nr_partii, data_produkcji, data_planu, "
            "termin_przydatnosci, typ_opakowania, typ_produkcji"
        )
        try:
            cursor.execute(f"SELECT {select_cols} FROM {table_plan} WHERE id = %s", (plan_id,))
            base = _row_to_plan_dict(cursor.fetchone())
            if not base:
                return {}

            if str(base.get("sekcja") or "").strip().lower() != "workowanie":
                cursor.execute(
                    f"SELECT {select_cols} FROM {table_plan} "
                    f"WHERE zasyp_id = %s AND sekcja = 'Workowanie' ORDER BY id DESC LIMIT 1",
                    (plan_id,),
                )
                work_plan = _row_to_plan_dict(cursor.fetchone())
                if work_plan:
                    merged = dict(base)
                    for key, val in work_plan.items():
                        if val is not None and str(val).strip() != "":
                            merged[key] = val
                    return merged
            return base
        except Exception:
            return {}

    @staticmethod
    def reclassify_to_pending_delivery(
        cursor,
        paleta_id: int,
        plan_id: int,
        linia: str,
        nr_palety: str,
        table_pal: str,
        product_name: str,
        netto_val,
        stored_netto,
        data_produkcji: str,
        user_login: str,
        nr_partii: str = "",
        data_przydatnosci: str = "",
    ) -> dict:
        """Create an OCZEKUJE delivery in magazyn_dostawy and mark the production pallet as reclassified."""
        table_plan = get_table_name("plan_produkcji", linia)
        plan_meta = StandaryzacjaReclassificationService._fetch_workowanie_plan_metadata(
            cursor, table_plan, plan_id
        )

        raw_material_name = StandaryzacjaReclassificationService.extract_raw_material_name(product_name)
        resolved_sscc = str(nr_palety or "").strip()
        if not resolved_sscc:
            resolved_sscc = generate_pallet_id(linia, "wyrób gotowy")
            cursor.execute(f"UPDATE {table_pal} SET nr_palety = %s WHERE id = %s", (resolved_sscc, paleta_id))

        resolved_batch = str(nr_partii or plan_meta.get("nr_partii") or "").strip()
        resolved_prod_date = (
            _format_date(plan_meta.get("data_produkcji"))
            or _format_date(data_produkcji)
            or _format_date(plan_meta.get("data_planu"))
            or datetime.now().strftime("%Y-%m-%d")
        )
        resolved_expiry = _resolve_expiry_date(
            resolved_prod_date,
            data_przydatnosci,
            plan_meta.get("termin_przydatnosci"),
        )
        package_form = _resolve_package_form(
            plan_meta.get("typ_opakowania"),
            plan_meta.get("typ_produkcji"),
        )
        final_amount = float(netto_val if netto_val and float(netto_val) > 0 else stored_netto or 0)

        order_ref = f"Standaryzacja Zlecenie #{plan_id}"

        # Idempotency guard: avoid creating duplicate pending delivery for the same SSCC.
        cursor.execute(
            "SELECT id FROM magazyn_dostawy WHERE order_ref = %s AND status IN ('OCZEKUJE', 'IN_PROGRESS') AND items LIKE %s LIMIT 1",
            (order_ref, f"%{resolved_sscc}%"),
        )
        existing = cursor.fetchone()
        if existing:
            cursor.execute(f"UPDATE {table_pal} SET status = 'przeklasyfikowana' WHERE id = %s", (paleta_id,))
            existing_id = existing["id"] if isinstance(existing, dict) else existing[0]
            return {
                "dostawa_id": existing_id,
                "nr_palety": resolved_sscc,
                "raw_material_name": raw_material_name,
                "amount": final_amount,
                "data_przydatnosci": resolved_expiry,
                "duplicate": True,
            }

        dostawa_id = str(uuid.uuid4())
        items = [
            {
                "id": str(uuid.uuid4()),
                "type": "surowiec",
                "scannedType": "surowiec",
                "name": raw_material_name,
                "productName": raw_material_name,
                "amount": final_amount,
                "netWeight": final_amount,
                "quantity": final_amount,
                "unit": "kg",
                "packageForm": package_form,
                "confirmed": False,
                "nr_palety": resolved_sscc,
                "sourcePalletNo": resolved_sscc,
                "nr_partii": resolved_batch,
                "data_produkcji": resolved_prod_date,
                "data_przydatnosci": resolved_expiry,
            }
        ]

        cursor.execute(
            """
            INSERT INTO magazyn_dostawy
                (id, order_ref, supplier, delivery_date, status, items,
                 created_by, created_at, requires_lab, linia)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                dostawa_id,
                order_ref,
                "PRODUKCJA",
                resolved_prod_date,
                "OCZEKUJE",
                json.dumps(items, ensure_ascii=False),
                user_login,
                datetime.now(),
                0,
                linia,
            ),
        )

        cursor.execute(f"UPDATE {table_pal} SET status = 'przeklasyfikowana' WHERE id = %s", (paleta_id,))

        comment = (
            f"Przeklasyfikowano na półprodukt/surowiec (Standaryzacja): {raw_material_name} "
            f"(ważność: {resolved_expiry or 'brak'}). Oczekuje w dostawach ({order_ref})"
        )
        cursor.execute(
            """
            INSERT INTO palety_historia
                (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_docelowa, komentarz, user_login)
            VALUES (%s, %s, %s, 'półprodukt', 'PRZEKLASYFIKOWANIE', 'OCZEKUJE', %s, %s)
            """,
            (paleta_id, resolved_sscc, linia, comment, user_login),
        )

        return {
            "dostawa_id": dostawa_id,
            "nr_palety": resolved_sscc,
            "raw_material_name": raw_material_name,
            "amount": final_amount,
            "data_przydatnosci": resolved_expiry,
            "duplicate": False,
        }
