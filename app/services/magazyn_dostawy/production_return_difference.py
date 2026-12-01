# cspell:words zrodlowy potwierdzil
"""Accounting helper for weight discrepancies on returns from production stations."""
from __future__ import annotations

from app.core.database import get_table_name
from app.utils.location_validator import is_production_tank_code


def is_production_station_return(item: dict, source_spot: str) -> bool:
    """Return True when item is a direct return from a production station or LP01."""
    if not isinstance(item, dict) or not bool(item.get('is_return')):
        return False
    if item.get('return_approval_login'):
        return False
    spot = str(source_spot or '').strip().upper()
    return bool(is_production_tank_code(spot) or spot in {'LP01', 'MASZYNA'})


def _fetch_prior_return_context(
    cursor, table_ruch: str, pallet_id: int
) -> tuple[int | None, int | None]:
    """Fetch source production movement and plan ID linked to a station return."""
    cursor.execute(
        f"""
        SELECT id, ruch_zrodlowy_id, plan_id
        FROM {table_ruch}
        WHERE surowiec_id = %s AND typ_ruchu = 'ZWROT'
        ORDER BY id DESC
        LIMIT 1
        """,
        (pallet_id,),
    )
    prior_return = cursor.fetchone()
    if isinstance(prior_return, dict):
        return prior_return.get('ruch_zrodlowy_id'), prior_return.get('plan_id')
    if prior_return:
        return (
            prior_return[1] if len(prior_return) > 1 else None,
            prior_return[2] if len(prior_return) > 2 else None,
        )
    return None, None


def _update_item_consumed_difference(item: dict, metrics: dict) -> None:
    """Update return document item metadata with production consumption difference."""
    item.update(
        original_quantity=metrics['declared'],
        accepted_quantity=metrics['accepted'],
        unaccepted_quantity=metrics['difference'],
        quantity_reason=metrics['reason'],
        return_document_id=None,
        production_consumed_difference=metrics['difference'],
        production_station=metrics['station'],
    )
    for key in ('quantity', 'netWeight', 'unitsPerPallet', 'ilosc', 'currentWeight', 'weight'):
        if key in item:
            item[key] = metrics['accepted']


def record_production_return_difference(  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    cursor,
    item: dict,
    document: dict,
    pallet_id: int,
    nr_palety: str,
    product_name: str,
    source_spot: str,
    destination: str,
    declared: float,
    accepted: float,
    difference: float,
    reason: str,
    login: str,
) -> None:
    """Record a station return weight shortfall directly as production consumption."""
    station = str(source_spot or '').strip().upper() or 'PRODUKCJA'
    _update_item_consumed_difference(
        item,
        {
            'station': station,
            'declared': declared,
            'accepted': accepted,
            'difference': difference,
            'reason': reason,
        },
    )

    table_ruch = get_table_name('magazyn_ruch', str(document.get('linia') or 'AGRO').upper())
    ruch_zrodlowy_id, plan_id = _fetch_prior_return_context(cursor, table_ruch, pallet_id)

    comment = (
        f"Korekta wagi zwrotu ze stacji {station} po ważeniu: "
        f"deklarowano {declared:g}, przyjęto {accepted:g}, "
        f"zużycie w produkcji {difference:g} ({reason})"
    )
    if nr_palety:
        comment = f"{comment} [SSCC {nr_palety}]"
    cursor.execute(
        f"""
        INSERT INTO {table_ruch}
        (surowiec_id, surowiec_nazwa, lokalizacja, typ_ruchu, ilosc, ilosc_po,
         status, autor_login, autor_data, potwierdzil_login, potwierdzil_data,
         plan_id, komentarz, ruch_zrodlowy_id, zbiornik)
        VALUES (%s, %s, %s, 'PRODUKCJA', %s, %s,
                'POTWIERDZONE', %s, NOW(), %s, NOW(),
                %s, %s, %s, %s)
        """,
        (
            pallet_id,
            product_name,
            destination,
            -float(difference),
            float(accepted),
            login,
            login,
            plan_id,
            comment,
            ruch_zrodlowy_id,
            station,
        ),
    )
