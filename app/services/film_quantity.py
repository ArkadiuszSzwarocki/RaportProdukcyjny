"""Canonical packaging quantities are whole pieces; kg is only a measurement input."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def decimal_quantity(value):
    try:
        number = Decimal(str(value).strip().replace(',', '.'))
        if not number.is_finite() or number < 0:
            raise ValueError()
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Ilość musi być skończoną, nieujemną liczbą.')


def pieces_from_kg(weight, bag_weight):
    weight, bag_weight = decimal_quantity(weight), decimal_quantity(bag_weight)
    if bag_weight <= 0:
        raise ValueError('Waga jednej sztuki musi być większa od zera.')
    return int((weight / bag_weight).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def saved_bag_weight(cursor, name):
    cursor.execute('SELECT waga_worka_kg FROM magazyn_tasmy_przeliczniki WHERE LOWER(TRIM(nazwa))=LOWER(TRIM(%s))', (name,))
    row = cursor.fetchone()
    if not row:
        raise ValueError('Brak przelicznika tej folii. Uzupełnij wagę jednej sztuki w przelicznikach taśm.')
    value = row['waga_worka_kg'] if isinstance(row, dict) else row[0]
    if decimal_quantity(value) <= 0:
        raise ValueError('Nieprawidłowy przelicznik folii.')
    return value


def delivery_pieces(cursor, item, name):
    source_weight = item.get('filmWeightKg')
    if source_weight is None and str(item.get('unit') or '').lower() == 'kg':
        source_weight = item.get('quantity') or item.get('netWeight')
    if source_weight is not None:
        factor = saved_bag_weight(cursor, name)
        pieces = pieces_from_kg(source_weight, factor)
        if item.get('filmWeightKg') is not None and str(item.get('unit') or '') != 'kg':
            if decimal_quantity(item.get('quantity') or item.get('unitsPerPallet')) != pieces:
                raise ValueError('Ilość w sztukach nie zgadza się z wagą i przelicznikiem folii. Przelicz ponownie.')
        item['filmWeightKg'] = float(decimal_quantity(source_weight))
        item['filmBagWeightKg'] = float(factor)
        item['unit'] = 'szt'
        return pieces
    amount = decimal_quantity(item.get('quantity') or item.get('unitsPerPallet') or 0)
    if amount != amount.to_integral_value():
        raise ValueError('Ilość opakowań podaj w pełnych sztukach.')
    return int(amount)


def conversion_weights(cursor=None):
    """Read configured piece weights without schema changes or inferred values."""
    from app.db import get_db_connection
    conn = None
    if cursor is None:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute('SELECT nazwa,waga_worka_kg FROM magazyn_tasmy_przeliczniki')
        result = {}
        for row in cursor.fetchall():
            if isinstance(row, dict):
                if 'nazwa' not in row or 'waga_worka_kg' not in row:
                    continue
                name, value = row['nazwa'], row['waga_worka_kg']
            else:
                name, value = row[:2]
            try:
                number = decimal_quantity(value)
                if number > 0: result[str(name).strip().casefold()] = number
            except ValueError:
                continue
        return result
    except Exception as exc:
        if getattr(exc,'errno',None) == 1146: return {}
        raise
    finally:
        if conn is not None:
            cursor.close()
            conn.close()


def tape_weight_fields(name, pieces, weights):
    factor = weights.get(str(name or '').strip().casefold())
    if factor is None: return {}
    weight = (decimal_quantity(pieces) * decimal_quantity(factor)).quantize(Decimal('0.001'),rounding=ROUND_HALF_UP)
    return {'weight_kg':float(weight),'piece_weight_kg':float(factor)}
