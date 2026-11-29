"""Use recorded pallets as the palletizer in the isolated test database."""
from app.core.instance_mode import counter_simulator_allowed
from app.db import get_db_connection
from app.services.folio.folio_queries import FolioQueries


def attach_test_pallet_counts(data):
    if not counter_simulator_allowed():
        return
    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id FROM plan_produkcji_agro WHERE sekcja='Workowanie' AND status='w toku'")
        plans = cursor.fetchall()
        counts = {}
        for plan in plans:
            result = FolioQueries.get_plan_produced_bags(cursor, plan['id'])
            if result['requires_foil']:
                counts[str(plan['id'])] = {'bags': result['expected_bags'], 'pallets': result['palety_count']}
        data['test_palletizer_by_plan'] = counts
    finally:
        cursor.close()
        connection.close()
