"""Shared guards for warehouse operations that could bypass roll settlement."""
import math


def _has_reference(cursor,sql,params):
    cursor.execute(sql,params)
    row=cursor.fetchone()
    return bool(row.get('film_reference') if isinstance(row,dict) else row[0] if row else None)


def require_unassigned(cursor,packaging_id):
    if _has_reference(cursor,
            'SELECT id AS film_reference FROM agro_plan_opakowania WHERE opakowanie_id=%s AND is_active=TRUE LIMIT 1 FOR UPDATE',
            (packaging_id,)):
        raise ValueError('Rolka jest przypisana do zlecenia. Rozlicz lub zwolnij ją w sekcji Folia; nie można zmienić jej stanu boczną operacją.')


def require_no_history(cursor,packaging_id):
    for sql,params in (
        ('SELECT id AS film_reference FROM agro_plan_opakowania WHERE opakowanie_id=%s LIMIT 1 FOR UPDATE',(packaging_id,)),
        ('SELECT id AS film_reference FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s OR lp01_opakowanie_id=%s LIMIT 1 FOR UPDATE',(packaging_id,packaging_id)),
        ('SELECT id AS film_reference FROM magazyn_ruch WHERE surowiec_id=%s AND typ_ruchu IN (\'POBRANIE_DO_PRODUKCJI\',\'POBRANIE_NA_MASZYNE\') AND LOCATE(\'source_sscc\',komentarz)>0 LIMIT 1 FOR UPDATE',(packaging_id,)),
    ):
        if _has_reference(cursor,sql,params):
            raise ValueError('Pozycja ma historię folii lub powiązane rolki. Nie można usuwać jej tożsamości. Użyj rozliczenia lub przesunięcia magazynowego.')


def validate_packaging_quantity(quantity):
    try:
        value=float(quantity)
        if not math.isfinite(value) or not value.is_integer() or value<0:
            raise ValueError()
        return value
    except (ValueError,TypeError,OverflowError):
        raise ValueError('Ilość opakowania musi być nieujemną, całkowitą liczbą sztuk.')


def require_nested_balance(cursor,packaging_id,quantity):
    quantity=validate_packaging_quantity(quantity)
    cursor.execute("SELECT COALESCE(SUM(ilosc_szt),0) AS nested_qty FROM magazyn_opakowania_rolki WHERE parent_opakowanie_id=%s AND status='NA_PALECIE' FOR UPDATE",(packaging_id,))
    row=cursor.fetchone()
    nested=float((row.get('nested_qty') if isinstance(row,dict) else row[0] if row else 0) or 0)
    if quantity<nested:
        raise ValueError(f'Stan palety nie może być mniejszy od sumy zapisanych rolek ({nested:.0f} szt.). Najpierw uzgodnij rolki.')
