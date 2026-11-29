"""Resolve a scanned prepared roll without issuing warehouse stock again."""
from app.db import get_db_connection
from app.services.folio_service import _get_mqtt_counter
from app.services.folio_assignment_service import FolioAssignmentService


def preview_swap(roll_code, machine):
    if str(machine).upper() not in ('LP01', 'MASZYNA'):
        raise ValueError('Zeskanuj maszynę LP01.')
    code = str(roll_code or '').strip().upper()
    if not code.startswith('ROL'):
        raise ValueError('Zeskanuj etykietę konkretnej rolki ROL.')
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT a.id, a.plan_id, a.licznik_start, a.stan_poczatkowy
            FROM magazyn_opakowania_rolki r
            JOIN agro_plan_opakowania a ON a.opakowanie_id=r.lp01_opakowanie_id AND a.is_active=TRUE
            JOIN plan_produkcji_agro p ON p.id=a.plan_id
            WHERE r.kod_rolki=%s AND p.status='w toku' AND p.sekcja='Workowanie'""", (code,))
        targets = cursor.fetchall()
        if len(targets) != 1:
            raise ValueError('Nie znaleziono jednej przypisanej rolki w trwającym zleceniu.')
        target = targets[0]
        if target['licznik_start'] is not None:
            raise ValueError('Ta rolka jest już używana. Zeskanuj rolkę przygotowaną do wymiany.')
        cursor.execute("""SELECT id, licznik_start, stan_poczatkowy FROM agro_plan_opakowania
            WHERE plan_id=%s AND is_active=TRUE AND licznik_start IS NOT NULL""", (target['plan_id'],))
        previous = cursor.fetchall()
        if len(previous) != 1:
            raise ValueError('Wymiana wymaga jednej poprzedniej używanej rolki. Otwórz rozliczenie folii.')
        old = previous[0]
        counter = _get_mqtt_counter()
        actual = counter - int(old['licznik_start'])
        if actual <= 0:
            raise ValueError('Brak zużycia poprzedniej rolki. Sprawdź licznik i rozliczenie folii.')
        return dict(roll_code=code, machine='LP01', plan_id=target['plan_id'],
                    link_id=target['id'], close_link_id=old['id'], counter=counter,
                    declared=float(old['stan_poczatkowy']), used=actual,
                    difference=actual-float(old['stan_poczatkowy']), new_quantity=float(target['stan_poczatkowy']))
    finally:
        cursor.close()
        connection.close()


def confirm_swap(payload, user):
    if not all(payload.get(key) is True for key in ('confirm_declared', 'confirm_difference', 'confirm_empty', 'confirm_installed')):
        raise ValueError('Potwierdź ilość, różnicę, zakończenie poprzedniej rolki i założenie nowej.')
    preview = preview_swap(payload.get('roll_code'), payload.get('machine'))
    if (str(preview['link_id']) != str(payload.get('link_id')) or
            str(preview['close_link_id']) != str(payload.get('close_link_id'))):
        raise ValueError('Przypisanie rolek zmieniło się. Zeskanuj ponownie rolkę i maszynę.')
    for key in ('counter', 'declared', 'difference'):
        if payload.get(key) != preview[key]:
            raise ValueError('Licznik lub rozliczenie zmieniły się. Zeskanuj ponownie i potwierdź aktualne dane.')
    return FolioAssignmentService.activate(preview['link_id'], user, preview['close_link_id'], 0,
                                           expected_counter=preview['counter'])
