"""Validate and audit the real counter boundary between two film rolls."""
import math


def replacement_counter(current, entered=None, reason=None, *, amount=None):
    if entered is None or str(entered).strip() == '':
        return int(current)
    try:
        number = float(entered)
        if not math.isfinite(number) or not number.is_integer() or not 0 <= number <= current:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise ValueError('Licznik wymiany musi być całkowity, nieujemny i nie większy od bieżącego licznika.')
    boundary = int(number)
    if boundary < current:
        if len(str(reason or '').strip()) < 5:
            raise ValueError('Podaj powód spóźnionej rejestracji wymiany (minimum 5 znaków).')
        if amount is None or current - boundary > float(amount):
            raise ValueError('Po wskazanej wymianie zużyto więcej niż zawiera następna rolka. Wyjaśnij kolejne wymiany.')
    return boundary


def record_replacement(cursor, *, plan_id, old_link, new_link, current, boundary, user, reason):
    cursor.execute(
        "INSERT INTO magazyn_agro_ruch "
        "(surowiec_id,lokalizacja,typ_ruchu,ilosc,status,autor_login,autor_data,plan_id,komentarz) "
        "SELECT opakowanie_id,'LP01','ZALOZENIE_ROLKI',0,'POTWIERDZONE',%s,NOW(),%s,%s "
        "FROM agro_plan_opakowania WHERE id=%s",
        (user, plan_id,
         f'Wymiana rolki: link {old_link} -> {new_link}; licznik wymiany={boundary}; '
         f'licznik rejestracji={current}; powód: {str(reason or "wymiana bieżąca").strip()[:500]}', new_link),
    )
