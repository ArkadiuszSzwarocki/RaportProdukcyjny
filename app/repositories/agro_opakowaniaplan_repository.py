import logging
from app.db import get_db_connection, get_table_name
import datetime
import os
import re

logger = logging.getLogger(__name__)
_DODATEK_NAME_REGEX = re.compile(r'DODATEK')

def _normalize_tank_code(value):
    normalized = str(value or '').strip().upper()
    return normalized or None

def _classify_tank_zone(tank_code):
    normalized = _normalize_tank_code(tank_code)
    if not normalized:
        return 'BRAK'
    if normalized.startswith('BB'):
        return 'BB'
    if normalized.startswith('MZ'):
        return 'MZ'
    if normalized.startswith('KO'):
        return 'KO'
    return 'INNE'

def _is_additive_material(material_name, material_location=None):
    name = str(material_name or '').upper()
    location = str(material_location or '').upper()
    if location.startswith('DOD'):
        return True
    return bool(_DODATEK_NAME_REGEX.search(name))

def _get_auto_pallet_cooldown_seconds():
    """Return cooldown for auto pallet registration (seconds)."""
    raw_value = os.getenv('AGRO_AUTO_PALLET_COOLDOWN_SECONDS', '0')
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid AGRO_AUTO_PALLET_COOLDOWN_SECONDS=%r. Falling back to 0s.",
            raw_value,
        )
        return 0.0
    return max(0.0, parsed)

def _select_preferred_printer(cursor):
    """Pick production printer first, then fallback to any active printer."""
    cursor.execute(
        """
        SELECT id, nazwa, ip, lokalizacja
        FROM drukarki
        WHERE aktywna = 1
        ORDER BY
            CASE
                WHEN LOWER(COALESCE(nazwa, '')) LIKE '%zebra produkcja%' THEN 0
                WHEN LOWER(COALESCE(lokalizacja, '')) LIKE '%produk%' THEN 1
                ELSE 2
            END,
            id ASC
        LIMIT 1
        """
    )
    return cursor.fetchone()

def _sanitize_zpl_text(value, max_length=64):
    text = str(value or '')
    text = text.replace('^', ' ').replace('~', ' ')
    text = text.replace('\r', ' ').replace('\n', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    if max_length and len(text) > max_length:
        return text[:max_length]
    return text

def _format_quantity_label(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return '0'

    if abs(numeric - round(numeric)) < 1e-6:
        return str(int(round(numeric)))
    return f"{numeric:.2f}".rstrip('0').rstrip('.')

class AgroOpakowaniaPlanRepository:
    @staticmethod
    def get_linked_packaging(plan_id):
            """Get all packaging items linked to a production plan."""
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("""
                    SELECT ap.id as link_id, ap.opakowanie_id, ap.stan_poczatkowy, ap.stan_koncowy, ap.is_active,
                           o.nazwa, o.stan_magazynowy as current_stan
                    FROM agro_plan_opakowania ap
                    JOIN magazyn_opakowania o ON ap.opakowanie_id = o.id
                    WHERE ap.plan_id = %s AND ap.is_active = TRUE
                    ORDER BY ap.created_at ASC
                """, (plan_id,))
                return cursor.fetchall()
            finally:
                conn.close()

    @staticmethod
    def get_all_linked_packaging(plan_id, conn=None):
            """Get ALL packaging items linked to a production plan, active and inactive."""
            own_conn = conn is None
            if own_conn:
                conn = get_db_connection()
            cursor = None
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("""
                    SELECT ap.id as link_id, ap.opakowanie_id, ap.stan_poczatkowy, ap.stan_koncowy, ap.is_active,
                           o.nazwa, o.stan_magazynowy as current_stan
                    FROM agro_plan_opakowania ap
                    JOIN magazyn_opakowania o ON ap.opakowanie_id = o.id
                    WHERE ap.plan_id = %s
                    ORDER BY ap.created_at ASC
                """, (plan_id,))
                return cursor.fetchall()
            finally:
                if cursor is not None:
                    cursor.close()
                if own_conn:
                    conn.close()


    @staticmethod
    def link_packaging_to_plan(opakowanie_id, plan_id, ilosc_pobrana=None, user_login=None):
        from app.services.folio_assignment_service import FolioAssignmentService
        return FolioAssignmentService.assign(opakowanie_id, plan_id, ilosc_pobrana, user_login or 'System', role='auto')

    @staticmethod
    def undo_packaging_link(link_id):
        return False, 'Nie można usuwać historii pobrania. Przygotowaną rolkę zwolnij w sekcji Folia; do błędnego wpisu dodaj wyjaśnienie.'


    @staticmethod
    def return_packaging_from_machine(opakowanie_id, stan_po, lokalizacja, user_login, is_partial=False, print_label=False):
        """Compatibility endpoint: move settled stock without recreating or merging it."""
        import math
        from app.services.warehouse_v2_service import WarehouseV2Service
        extra = {'print_result': {'requested': bool(print_label), 'success': False,
                                  'message': 'Etykietę zwracanej pozycji można wydrukować ze skanera.'}}
        try:
            quantity = float(stan_po)
            if not math.isfinite(quantity) or quantity <= 0 or not quantity.is_integer():
                return False, 'Podaj dodatnią, całkowitą ilość do zwrotu.', extra
            if not str(lokalizacja or '').strip():
                return False, 'Podaj lokalizację zwrotu.', extra
            conn = get_db_connection()
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute('SELECT stan_magazynowy FROM magazyn_opakowania WHERE id=%s', (opakowanie_id,))
                row = cursor.fetchone()
            finally:
                conn.close()
            if not row:
                return False, 'Opakowanie nie istnieje.', extra
            current = float(row['stan_magazynowy'] or 0)
            if quantity > current or (not is_partial and quantity != current):
                return False, 'Najpierw rozlicz zużycie w sekcji Folia. Zwrot nie zmienia ilości na rolce.', extra
            result = WarehouseV2Service.move_pallet(
                opakowanie_id, 'Opakowanie', str(lokalizacja).strip().upper(), user_login,
                linia='AGRO', amount_to_move=quantity,
                required_source_locations={'LP01', 'MASZYNA'}, expected_quantity=current,
            )
            if len(result) > 2 and isinstance(result[2], dict):
                extra['split_info'] = result[2]
            return result[0], None if result[0] else result[1], extra
        except (TypeError, ValueError, OverflowError):
            return False, 'Nieprawidłowa ilość do zwrotu.', extra

    @staticmethod
    def undo_packaging_return(link_id, user_login):
        """Never restore consumed film by resetting a historical initial quantity."""
        return False, ('Zwrot jest zaksięgowany. Aby ponownie użyć pozostałości, '
                       'zeskanuj ją i pobierz na LP01; cofnięcie nie może odtworzyć zużytej folii.')

    @staticmethod
    def build_packaging_return_label_zpl(label_data):
            """Build informational ZPL label for packaging returns."""
            opakowanie_nazwa = _sanitize_zpl_text(label_data.get('opakowanie_nazwa'), 58) or 'BRAK NAZWY'
            ilosc_przy_zwrocie = _format_quantity_label(label_data.get('ilosc_przy_zwrocie'))
            pozostalo_na_rolce = _format_quantity_label(label_data.get('pozostalo_na_rolce'))
            lokalizacja = _sanitize_zpl_text(label_data.get('lokalizacja'), 48) or 'BRAK'
            data_odlozenia = _sanitize_zpl_text(label_data.get('data_odlozenia'), 32) or datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
            operator = _sanitize_zpl_text(label_data.get('odlozyl'), 36) or 'SYSTEM'
            tryb_zwrotu = _sanitize_zpl_text(label_data.get('tryb_zwrotu'), 16) or 'ZWROT'
            nr_partii = _sanitize_zpl_text(label_data.get('nr_partii'), 32) or ''

            qr_payload = _sanitize_zpl_text(
                f"{opakowanie_nazwa}|{ilosc_przy_zwrocie}|{pozostalo_na_rolce}|{lokalizacja}|{data_odlozenia}|{operator}",
                160,
            )

            nr_partii_line = f"^FO650,1120^A0N,28,28^FR^FDRR: {nr_partii}^FS" if nr_partii else ""

            return f"""^XA
    ^CI28
    ^PW812^LL1214
    ^FO20,20^GB772,1174,4^FS
    ^FO40,55^A0N,52,52^FDZWROT OPAKOWANIA^FS
    ^FO40,130^A0N,32,32^FDTRYB: {tryb_zwrotu}^FS
    ^FO40,185^A0N,44,44^FB720,2,0,L^FD{opakowanie_nazwa}^FS
    ^FO40,330^A0N,34,34^FDILOSC PRZY ZWROCIE: {ilosc_przy_zwrocie} szt^FS
    ^FO40,390^A0N,34,34^FDPOZOSTALO NA ROLCE: {pozostalo_na_rolce} szt^FS
    ^FO40,450^A0N,34,34^FDLOKALIZACJA: {lokalizacja}^FS
    ^FO40,510^A0N,34,34^FDDATA ODLOZENIA: {data_odlozenia}^FS
    ^FO40,570^A0N,34,34^FDODLOZYL: {operator}^FS
    ^FO470,690^BY3^BQN,2,7^FDLA,{qr_payload}^FS
    {nr_partii_line}
    ^XZ"""

    @staticmethod
    def print_packaging_return_label(label_data):
            """Print informational packaging-return label via print bridge."""
            from app.services.print_server import get_printer

            candidate_printers = []
            seen_targets = set()

            def _append_candidate(name, ip):
                key = ((name or '').strip().lower(), (ip or '').strip().lower())
                if key in seen_targets:
                    return
                seen_targets.add(key)
                candidate_printers.append((name, ip))

            try:
                conn = get_db_connection()
                try:
                    cursor = conn.cursor(dictionary=True)
                    cursor.execute(
                        """
                        SELECT id, nazwa, ip
                        FROM drukarki
                        WHERE aktywna = 1
                        ORDER BY
                            CASE
                                WHEN LOWER(COALESCE(nazwa, '')) LIKE '%zebra produkcja%' THEN 0
                                WHEN LOWER(COALESCE(lokalizacja, '')) LIKE '%produk%' THEN 1
                                ELSE 2
                            END,
                            id ASC
                        """
                    )
                    for row in cursor.fetchall() or []:
                        _append_candidate(row.get('nazwa'), row.get('ip'))
                finally:
                    conn.close()
            except Exception as printer_cfg_err:
                logger.warning('Could not resolve preferred printer for packaging return label: %s', printer_cfg_err)

            printer = get_printer()
            zpl = AgroOpakowaniaPlanRepository.build_packaging_return_label_zpl(label_data)

            # Last resort: use configured default printer from PrintServer.
            _append_candidate(None, None)

            last_message = 'Brak dostępnej drukarki'
            for idx, (override_name, override_ip) in enumerate(candidate_printers, start=1):
                ok, msg = printer.print_zpl_label(zpl, override_ip=override_ip, override_name=override_name)
                if ok:
                    if idx > 1:
                        logger.info(
                            'Packaging return label printed via fallback printer (attempt=%s, printer=%s, ip=%s)',
                            idx,
                            override_name or printer.printer_name,
                            override_ip or printer.printer_ip,
                        )
                    return True, msg

                last_message = msg
                logger.warning(
                    'Packaging return label print attempt %s failed (printer=%s, ip=%s): %s',
                    idx,
                    override_name or printer.printer_name,
                    override_ip or printer.printer_ip,
                    msg,
                )

            return False, last_message

