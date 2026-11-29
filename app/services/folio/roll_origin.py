"""Resolve a roll's recorded parent; matching material never establishes parentage."""
from app.services.folio.folio_ledger_writer import FolioLedgerWriter


def find_roll_origin(cursor, roll_id):
    cursor.execute(
        "SELECT DISTINCT r.parent_opakowanie_id AS source_id, p.nr_palety AS source_sscc "
        "FROM magazyn_opakowania_rolki r JOIN magazyn_opakowania p ON p.id=r.parent_opakowanie_id "
        "WHERE r.lp01_opakowanie_id=%s", (int(roll_id),),
    )
    parents = cursor.fetchall() or []
    if len(parents) > 1:
        return {}
    if parents:
        return dict(parents[0])
    metadata = FolioLedgerWriter.find_roll_source_metadata(cursor, int(roll_id))
    try:
        source_id = int(metadata.get('source_id') or 0)
    except (TypeError, ValueError):
        return {}
    if source_id <= 0 or source_id == int(roll_id):
        return {}
    return {'source_id': source_id, 'source_sscc': str(metadata.get('source_sscc') or '').strip()}
