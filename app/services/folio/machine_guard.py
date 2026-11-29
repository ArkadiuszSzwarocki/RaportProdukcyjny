"""Serialize assignments sharing the single AGRO global bag counter."""


def acquire_machine(conn):
    cur=conn.cursor()
    try:
        cur.execute("SELECT GET_LOCK(CONCAT(DATABASE(),':agro-film-counter'),5)")
        row=cur.fetchone()
        if not row or int(row[0] or 0)!=1:
            raise ValueError('Trwa inna operacja na rolkach AGRO. Spróbuj ponownie po jej zakończeniu.')
    finally:
        cur.close()


def release_machine(conn):
    cur=conn.cursor()
    try:
        cur.execute("SELECT RELEASE_LOCK(CONCAT(DATABASE(),':agro-film-counter'))")
        cur.fetchone()
    finally:
        cur.close()


def require_single_consuming_order(cur,plan_id):
    cur.execute(
        "SELECT ap.plan_id FROM agro_plan_opakowania ap "
        "JOIN plan_produkcji_agro p ON p.id=ap.plan_id "
        "JOIN magazyn_opakowania o ON o.id=ap.opakowanie_id "
        "WHERE ap.is_active=TRUE AND ap.licznik_start IS NOT NULL AND ap.plan_id<>%s "
        "AND p.sekcja='Workowanie' AND COALESCE(p.is_deleted,0)=0 LIMIT 1",(plan_id,))
    row=cur.fetchone()
    if row:
        other=row.get('plan_id') if isinstance(row,dict) else row[0]
        raise ValueError(f'Najpierw rozlicz używaną rolkę zlecenia #{other}. Jeden licznik globalny nie może jednocześnie rozliczać dwóch zleceń.')
