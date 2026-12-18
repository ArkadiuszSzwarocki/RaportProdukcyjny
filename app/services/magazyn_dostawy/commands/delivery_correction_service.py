# cspell:words putaway sscc zarzad masteradmin korekta ilosci dostawy magazynowy lokalizacja przyjecia palety historia surowce opakowania dodatki wyrob gotowy zrodlowa docelowa akcja komentarz linia waga netto
"""Admin quantity correction for delivery items (syncs delivery JSON + warehouse pallet + history)."""
import json
import math
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from app.db import get_db_connection, get_table_name


ALLOWED_PALLET_TABLES = {
    'magazyn_opakowania': ('stan_magazynowy', 'opakowanie'),
    'magazyn_agro_opakowania': ('stan_magazynowy', 'opakowanie'),
    'magazyn_surowce': ('stan_magazynowy', 'surowiec'),
    'magazyn_agro_surowce': ('stan_magazynowy', 'surowiec'),
    'magazyn_dodatki': ('stan_magazynowy', 'dodatek'),
    'magazyn_palety': ('waga_netto', 'wyrob_gotowy'),
    'magazyn_palety_agro': ('waga_netto', 'wyrob_gotowy'),
}


def _safe_float(val: Any) -> float:
    try:
        if val is None or val == '':
            return 0.0
        return float(str(val).replace(',', '.').strip())
    except (ValueError, TypeError):
        return 0.0


def _is_packaging_item(item: Dict[str, Any]) -> bool:
    pkg_form = str(item.get('packageForm') or '').strip().lower()
    unit = str(item.get('unit') or '').strip().lower()
    scanned_type = str(item.get('scannedType') or item.get('type') or '').strip().lower()
    return pkg_form in ('packaging', 'tasma', 'taśma', 'karton') or unit == 'szt' or scanned_type == 'opakowanie'


def _format_qty_for_json(value: float, is_szt: bool) -> Any:
    rounded = round(float(value), 3)
    if is_szt and abs(rounded - round(rounded)) < 1e-6:
        return int(round(rounded))
    if abs(rounded - round(rounded)) < 1e-6:
        return int(round(rounded))
    return rounded


def _candidate_tables_for_item(item: Dict[str, Any], linia: str):
    tables = []
    src_table = str(item.get('sourceTable') or '').strip()
    if src_table in ALLOWED_PALLET_TABLES:
        tables.append(src_table)

    if _is_packaging_item(item):
        preferred = [get_table_name('magazyn_opakowania', linia), 'magazyn_opakowania', 'magazyn_agro_opakowania']
    else:
        scanned_t = str(item.get('scannedType') or item.get('type') or '').strip().lower()
        if scanned_t in ('wyrob_gotowy', 'magazyn', 'produkcja'):
            preferred = [get_table_name('magazyn_palety', linia), 'magazyn_palety', 'magazyn_palety_agro']
        elif scanned_t == 'dodatek':
            preferred = ['magazyn_dodatki']
        else:
            preferred = [get_table_name('magazyn_surowce', linia), 'magazyn_surowce', 'magazyn_agro_surowce', 'magazyn_dodatki']

    for tbl in preferred:
        if tbl in ALLOWED_PALLET_TABLES and tbl not in tables:
            tables.append(tbl)
    for tbl in ALLOWED_PALLET_TABLES:
        if tbl not in tables:
            tables.append(tbl)
    return tables


def _find_pallet_for_update(cursor, item: Dict[str, Any], linia: str):
    nr_palety = str(item.get('nr_palety') or item.get('sourcePalletNo') or '').strip()
    src_pid = item.get('sourcePalletId')
    src_table = str(item.get('sourceTable') or '').strip()

    if src_pid and src_table in ALLOWED_PALLET_TABLES:
        stock_col, pallet_type = ALLOWED_PALLET_TABLES[src_table]
        cursor.execute(
            f"SELECT id, nr_palety, {stock_col} AS current_qty, lokalizacja "
            f"FROM {src_table} WHERE id = %s FOR UPDATE",
            (src_pid,),
        )
        row = cursor.fetchone()
        if row:
            row_sscc = str(row.get('nr_palety') or '').strip().upper()
            if not nr_palety or not row_sscc or row_sscc == nr_palety.upper():
                return row, src_table, stock_col, pallet_type

    if nr_palety:
        for tbl in _candidate_tables_for_item(item, linia):
            stock_col, pallet_type = ALLOWED_PALLET_TABLES[tbl]
            cursor.execute(
                f"SELECT id, nr_palety, {stock_col} AS current_qty, lokalizacja "
                f"FROM {tbl} WHERE nr_palety = %s ORDER BY id DESC LIMIT 1 FOR UPDATE",
                (nr_palety,),
            )
            row = cursor.fetchone()
            if row:
                return row, tbl, stock_col, pallet_type

    return None, None, None, None


class DeliveryCorrectionService:
    """Allows Admin / MasterAdmin / Zarzad to correct item quantities on deliveries (including COMPLETED)."""

    @classmethod
    def can_correct_delivery(cls, raw_role: str) -> bool:
        from app.core.hall_roles import worker_role
        from app.decorators import _normalize_role

        norm = _normalize_role(raw_role)
        return norm in {'masteradmin', 'admin', 'administrator', 'zarzad', 'zarząd'} or worker_role(norm) in {
            'masteradmin',
            'admin',
        }

    @classmethod
    def correct_item_quantity(
        cls,
        dostawa_id: str,
        new_quantity: Any,
        *,
        item_index: Optional[int] = None,
        item_id: Optional[str] = None,
        nr_palety: Optional[str] = None,
        reason: str = '',
        login: str = 'system',
    ) -> Tuple[bool, Dict[str, Any]]:
        """Corrects quantity in delivery document and applies matching delta to the warehouse pallet."""
        try:
            parsed_qty = float(str(new_quantity).replace(',', '.').strip())
        except (ValueError, TypeError):
            return False, {'error': 'Nieprawidłowa wartość nowej ilości.'}

        if not math.isfinite(parsed_qty) or parsed_qty <= 0:
            return False, {'error': 'Nowa ilość musi być liczbą większą od zera.'}

        parsed_qty = round(parsed_qty, 3)
        clean_reason = (str(reason or '').strip()) or 'Korekta ilości dostawy (Admin)'

        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT id, linia, status, items, order_ref, supplier FROM magazyn_dostawy WHERE id = %s FOR UPDATE",
                (dostawa_id,),
            )
            dostawa = cursor.fetchone()
            if not dostawa:
                return False, {'error': 'Nie znaleziono dostawy.'}

            if str(dostawa.get('status') or '').upper() == 'CANCELLED':
                return False, {'error': 'Nie można korygować anulowanej dostawy.'}

            items = json.loads(dostawa['items'] or '[]') if isinstance(dostawa['items'], str) else (dostawa['items'] or [])
            if not isinstance(items, list) or not items:
                return False, {'error': 'Dostawa nie zawiera żadnych pozycji.'}

            target_idx = cls._resolve_item_index(items, item_index=item_index, item_id=item_id, nr_palety=nr_palety)
            if target_idx is None:
                return False, {'error': 'Nie znaleziono wskazanej pozycji w dostawie.'}

            item = items[target_idx]
            if item.get('rejected'):
                return False, {'error': 'Nie można korygować odrzuconej pozycji.'}

            is_szt = _is_packaging_item(item)
            unit = 'szt' if is_szt else 'kg'
            old_qty = _safe_float(item.get('quantity') or item.get('netWeight') or item.get('unitsPerPallet') or 0)
            delta = round(parsed_qty - old_qty, 3)
            if abs(delta) < 1e-6:
                return False, {'error': 'Nowa ilość jest taka sama jak obecna.'}

            linia = str(dostawa.get('linia') or 'PSD').upper()
            order_ref = str(dostawa.get('order_ref') or dostawa_id)

            pallet_updated = False
            pallet_old_stock = None
            pallet_new_stock = None
            pallet_table = None
            pallet_sscc = str(item.get('nr_palety') or item.get('sourcePalletNo') or '').strip()

            row, tbl, stock_col, pallet_type = _find_pallet_for_update(cursor, item, linia)
            if row and tbl and stock_col:
                pallet_table = tbl
                pallet_sscc = str(row.get('nr_palety') or pallet_sscc).strip()
                pallet_old_stock = round(_safe_float(row.get('current_qty')), 3)
                pallet_new_stock = round(pallet_old_stock + delta, 3)
                if pallet_new_stock < 0:
                    conn.rollback()
                    return False, {
                        'error': (
                            f"Nie można zmniejszyć ilości o {abs(delta):g} {unit}, ponieważ aktualny stan palety "
                            f"{pallet_sscc} w magazynie wynosi tylko {pallet_old_stock:g} {unit}."
                        )
                    }

                cursor.execute(
                    f"UPDATE {tbl} SET {stock_col} = %s WHERE id = %s",
                    (pallet_new_stock, row['id']),
                )
                pallet_updated = cursor.rowcount == 1

                loc = row.get('lokalizacja') or item.get('lokalizacja_przyjecia') or ''
                comment = (
                    f"Korekta ilości dostawy {order_ref}: {old_qty:g} -> {parsed_qty:g} {unit} "
                    f"(stan: {pallet_old_stock:g} -> {pallet_new_stock:g} {unit}). Powód: {clean_reason}"
                )
                try:
                    cursor.execute(
                        "INSERT INTO palety_historia "
                        "(paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, "
                        "komentarz, user_login, quantity_before, quantity_after) "
                        "VALUES (%s, %s, %s, %s, 'KOREKTA_DOSTAWY', %s, %s, %s, %s, %s, %s)",
                        (
                            row['id'],
                            pallet_sscc,
                            linia,
                            pallet_type,
                            loc,
                            loc,
                            comment,
                            login,
                            pallet_old_stock,
                            pallet_new_stock,
                        ),
                    )
                except Exception:
                    cursor.execute(
                        "INSERT INTO palety_historia "
                        "(paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, "
                        "komentarz, user_login) "
                        "VALUES (%s, %s, %s, %s, 'KOREKTA_DOSTAWY', %s, %s, %s, %s)",
                        (row['id'], pallet_sscc, linia, pallet_type, loc, loc, comment, login),
                    )

            formatted_new_qty = _format_qty_for_json(parsed_qty, is_szt)
            item['quantity'] = formatted_new_qty
            if is_szt:
                if 'unitsPerPallet' in item:
                    item['unitsPerPallet'] = formatted_new_qty
            else:
                if 'netWeight' in item:
                    item['netWeight'] = formatted_new_qty

            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            corrections = item.get('quantity_corrections')
            if not isinstance(corrections, list):
                corrections = []
            corrections.append({
                'old_qty': old_qty,
                'new_qty': parsed_qty,
                'delta': delta,
                'unit': unit,
                'reason': clean_reason,
                'corrected_by': login,
                'corrected_at': now_str,
                'pallet_updated': pallet_updated,
                'pallet_old_stock': pallet_old_stock,
                'pallet_new_stock': pallet_new_stock,
            })
            item['quantity_corrections'] = corrections
            items[target_idx] = item

            cursor.execute(
                "UPDATE magazyn_dostawy SET items = %s WHERE id = %s",
                (json.dumps(items, ensure_ascii=False), dostawa_id),
            )
            conn.commit()

            try:
                from app.utils.audit import audit_log

                audit_log(
                    'Korekta ilości dostawy',
                    f"Dostawa={dostawa_id} ({order_ref}), SSCC={pallet_sscc or '-'}, "
                    f"{old_qty:g} -> {parsed_qty:g} {unit}, magazyn={pallet_old_stock}->{pallet_new_stock}, powód={clean_reason}",
                )
            except Exception:
                pass

            msg = f"Skorygowano ilość w dostawie: {old_qty:g} → {parsed_qty:g} {unit}"
            if pallet_updated:
                msg += f" oraz stan palety {pallet_sscc} w magazynie ({pallet_old_stock:g} → {pallet_new_stock:g} {unit})."
            else:
                msg += "."

            return True, {
                'message': msg,
                'old_qty': old_qty,
                'new_qty': parsed_qty,
                'delta': delta,
                'unit': unit,
                'pallet_updated': pallet_updated,
                'pallet_table': pallet_table,
                'pallet_sscc': pallet_sscc,
                'pallet_old_stock': pallet_old_stock,
                'pallet_new_stock': pallet_new_stock,
            }
        except Exception as exc:
            conn.rollback()
            return False, {'error': f"Błąd korekty dostawy: {exc}"}
        finally:
            conn.close()

    @staticmethod
    def _resolve_item_index(
        items: list,
        *,
        item_index: Optional[int] = None,
        item_id: Optional[str] = None,
        nr_palety: Optional[str] = None,
    ) -> Optional[int]:
        if item_id:
            target_id = str(item_id).strip()
            for idx, it in enumerate(items):
                if str(it.get('id') or '').strip() == target_id:
                    return idx
        if item_index is not None:
            try:
                idx_int = int(item_index)
                if 0 <= idx_int < len(items):
                    return idx_int
            except (ValueError, TypeError):
                pass
        if nr_palety:
            target_sscc = str(nr_palety).strip().upper()
            for idx, it in enumerate(items):
                candidate = str(it.get('nr_palety') or it.get('sourcePalletNo') or '').strip().upper()
                if candidate and candidate == target_sscc:
                    return idx
        return None
