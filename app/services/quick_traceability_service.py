"""Quick Traceability Service: trace raw material SSCC, supplier, batch, and expiry for an order + tanks."""

from datetime import datetime, date, timedelta
import json
import re
from app.db import get_db_connection, get_table_name
from app.utils.location_validator import (
    normalize_production_tank_code,
    VALID_BB_TANK_CODES,
    VALID_MZ_TANK_CODES,
    VALID_KO_TANK_CODES,
    VALID_WZ_TANK_CODES,
)

INTERNAL_SUPPLIERS = {
    '', 'PRODUKCJA', 'PRZESUNIĘCIE', 'PRZESUNIECIE', 'SYSTEM', 'ZWROT', 'INWENTARYZACJA', 'MAGAZYN'
}


def _fmt_dt(val):
    if val is None:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d %H:%M')
    if isinstance(val, date):
        return val.strftime('%Y-%m-%d')
    return str(val)[:16]


def _fmt_date(val):
    if val is None:
        return ''
    if isinstance(val, (datetime, date)):
        return val.strftime('%Y-%m-%d')
    return str(val)[:10]


def _norm_sscc(val):
    if not val:
        return ''
    return str(val).replace('(00)', '').replace(']C1', '').strip().upper()


def _norm_text(val):
    return re.sub(r'\s+', ' ', str(val or '').strip().lower())


def _norm_batch(val):
    raw = str(val or '').strip().upper()
    if raw in ('', 'BRAK', 'NULL', 'NONE', '-', '—', 'NOWA'):
        return ''
    return raw


class QuickTraceabilityService:
    @staticmethod
    def get_available_tanks():
        return {
            'BB': list(VALID_BB_TANK_CODES),
            'MZ': list(VALID_MZ_TANK_CODES),
            'KO': list(VALID_KO_TANK_CODES),
            'WZ': list(VALID_WZ_TANK_CODES),
        }

    @staticmethod
    def parse_tanks_input(raw_tanks):
        """Parse comma/space/semicolon/newline-separated tank codes into normalized unique codes."""
        if not raw_tanks:
            return []
        if isinstance(raw_tanks, list):
            parts = raw_tanks
        else:
            parts = re.split(r'[,;\s\n\r]+', str(raw_tanks))

        result = []
        seen = set()
        for part in parts:
            cleaned = str(part or '').strip()
            if not cleaned:
                continue
            norm = normalize_production_tank_code(cleaned)
            if norm and norm not in seen:
                seen.add(norm)
                result.append(norm)
        return result

    @staticmethod
    def list_orders(linia='AGRO', query='', limit=120):
        """List recent production orders for quick selection."""
        line_up = str(linia or 'AGRO').strip().upper()
        table_plan = get_table_name('plan_produkcji', line_up)
        q_clean = str(query or '').strip()

        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            where = ["COALESCE(is_deleted, 0) = 0"]
            params = []

            if q_clean:
                digits = q_clean.lstrip('#').strip()
                if digits.isdigit():
                    where.append("(id = %s OR LOWER(COALESCE(produkt,'')) LIKE %s OR LOWER(COALESCE(nr_partii,'')) LIKE %s)")
                    params.extend([int(digits), f"%{q_clean.lower()}%", f"%{q_clean.lower()}%"])
                else:
                    where.append("(LOWER(COALESCE(produkt,'')) LIKE %s OR LOWER(COALESCE(nr_partii,'')) LIKE %s OR CAST(data_planu AS CHAR) LIKE %s)")
                    params.extend([f"%{q_clean.lower()}%", f"%{q_clean.lower()}%", f"%{q_clean}%"])

            sql = f"""
                SELECT id, data_planu, sekcja, produkt, status, tonaz, tonaz_rzeczywisty,
                       real_start, real_stop, nr_partii, termin_przydatnosci, zasyp_id
                FROM {table_plan}
                WHERE {' AND '.join(where)}
                ORDER BY data_planu DESC, id DESC
                LIMIT %s
            """
            params.append(max(1, min(int(limit or 120), 300)))
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
            out = []
            for r in rows:
                out.append({
                    'id': r['id'],
                    'linia': line_up,
                    'data_planu': _fmt_date(r.get('data_planu')),
                    'sekcja': r.get('sekcja') or '',
                    'produkt': r.get('produkt') or '',
                    'status': r.get('status') or '',
                    'tonaz': float(r.get('tonaz') or 0),
                    'tonaz_rzeczywisty': float(r.get('tonaz_rzeczywisty') or 0),
                    'real_start': _fmt_dt(r.get('real_start')),
                    'real_stop': _fmt_dt(r.get('real_stop')),
                    'nr_partii': r.get('nr_partii') or '',
                    'termin_przydatnosci': str(r.get('termin_przydatnosci') or ''),
                    'zasyp_id': r.get('zasyp_id'),
                })
            return out
        finally:
            conn.close()

    @staticmethod
    def _build_delivery_indexes(cursor):
        """Build fast lookup maps from magazyn_dostawy for SSCC -> supplier and (product, batch) -> supplier."""
        cursor.execute(
            """
            SELECT id, order_ref, supplier, delivery_date, awizacja_ref, items
            FROM magazyn_dostawy
            WHERE items IS NOT NULL AND items <> ''
            ORDER BY delivery_date DESC, id DESC
            LIMIT 2500
            """
        )
        rows = cursor.fetchall()

        by_sscc = {}
        parent_sscc = {}
        by_batch = {}

        for row in rows:
            raw_items = row.get('items')
            if not raw_items:
                continue
            try:
                parsed = json.loads(raw_items) if isinstance(raw_items, str) else raw_items
            except Exception:
                continue
            if not isinstance(parsed, list):
                continue

            supplier_raw = str(row.get('supplier') or '').strip()
            is_external = supplier_raw.upper() not in INTERNAL_SUPPLIERS

            delivery_meta = {
                'dostawca': supplier_raw,
                'nr_dostawy': str(row.get('order_ref') or ''),
                'data_dostawy': _fmt_date(row.get('delivery_date')),
                'awizacja_ref': str(row.get('awizacja_ref') or ''),
                'dostawa_id': row.get('id'),
            }

            for item in parsed:
                if not isinstance(item, dict):
                    continue
                sscc = _norm_sscc(item.get('nr_palety') or item.get('sscc') or item.get('return_pallet_sscc'))
                src_sscc = _norm_sscc(item.get('sourcePalletNo') or item.get('source_sscc'))
                if sscc and src_sscc and sscc != src_sscc and sscc not in parent_sscc:
                    parent_sscc[sscc] = src_sscc

                if is_external:
                    if sscc and sscc not in by_sscc:
                        by_sscc[sscc] = delivery_meta
                    prod_key = _norm_text(item.get('productName') or item.get('nazwa') or item.get('produkt'))
                    batch_key = _norm_batch(item.get('nr_partii') or item.get('batch') or item.get('partia'))
                    if batch_key:
                        if prod_key and (prod_key, batch_key) not in by_batch:
                            by_batch[(prod_key, batch_key)] = delivery_meta
                        if ('', batch_key) not in by_batch:
                            by_batch[('', batch_key)] = delivery_meta

        return by_sscc, parent_sscc, by_batch

    @staticmethod
    def _resolve_supplier(sscc, product_name, nr_partii, by_sscc, parent_sscc, by_batch):
        code = _norm_sscc(sscc)
        if code:
            if code in by_sscc:
                return {**by_sscc[code], 'dopasowanie': 'SSCC'}
            # Follow return/split parent chain up to 6 hops
            curr = code
            visited = {curr}
            for _ in range(6):
                nxt = parent_sscc.get(curr)
                if not nxt or nxt in visited:
                    break
                visited.add(nxt)
                if nxt in by_sscc:
                    return {**by_sscc[nxt], 'dopasowanie': f'SSCC źródłowe ({nxt})'}
                curr = nxt

        batch_key = _norm_batch(nr_partii)
        prod_key = _norm_text(product_name)
        if batch_key:
            if prod_key and (prod_key, batch_key) in by_batch:
                return {**by_batch[(prod_key, batch_key)], 'dopasowanie': 'Partia + surowiec'}
            if ('', batch_key) in by_batch:
                return {**by_batch[('', batch_key)], 'dopasowanie': 'Nr partii'}

        return {
            'dostawca': '',
            'nr_dostawy': '',
            'data_dostawy': '',
            'awizacja_ref': '',
            'dostawa_id': None,
            'dopasowanie': 'Brak w dostawach',
        }

    @staticmethod
    def _resolve_order_window(order_row, paired_row=None):
        """Determine [window_start, window_end] datetime for the production order."""
        starts = [r.get('real_start') for r in (order_row, paired_row) if r and isinstance(r.get('real_start'), datetime)]
        stops = [r.get('real_stop') for r in (order_row, paired_row) if r and isinstance(r.get('real_stop'), datetime)]

        plan_date = order_row.get('data_planu')
        if isinstance(plan_date, datetime):
            plan_day = plan_date.date()
        elif isinstance(plan_date, date):
            plan_day = plan_date
        else:
            plan_day = date.today()

        if starts:
            win_start = min(starts)
        else:
            win_start = datetime.combine(plan_day, datetime.min.time())

        if stops:
            win_end = max(stops)
        elif plan_day == date.today():
            win_end = datetime.now()
        else:
            win_end = datetime.combine(plan_day, datetime.max.time().replace(microsecond=0))

        if win_end < win_start:
            win_end = win_start + timedelta(hours=12)

        return win_start, win_end

    @staticmethod
    def trace_order_tanks(order_id, raw_tanks, linia='AGRO', lookback_days=60):
        """Trace raw material pallets (SSCC, supplier, batch, expiry) for the given order and list of tanks."""
        line_up = str(linia or 'AGRO').strip().upper()
        table_plan = get_table_name('plan_produkcji', line_up)
        table_pal = get_table_name('palety_workowanie', line_up)
        tanks = QuickTraceabilityService.parse_tanks_input(raw_tanks)

        if not order_id:
            return False, 'Wybierz zlecenie produkcyjne.', None
        if not tanks:
            return False, 'Wpisz lub wybierz co najmniej jeden zbiornik (np. BB01, MZ08, KO12).', None

        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                f"""
                SELECT id, data_planu, sekcja, produkt, status, tonaz, tonaz_rzeczywisty,
                       real_start, real_stop, nr_partii, termin_przydatnosci, zasyp_id, data_produkcji
                FROM {table_plan}
                WHERE id = %s AND COALESCE(is_deleted, 0) = 0
                LIMIT 1
                """,
                (int(order_id),),
            )
            order_row = cur.fetchone()
            if not order_row:
                return False, f'Nie znaleziono zlecenia #{order_id} ({line_up}).', None

            # Find paired Zasyp / Workowanie order if present
            paired_row = None
            if order_row.get('zasyp_id'):
                cur.execute(f"SELECT id, sekcja, real_start, real_stop, nr_partii, tonaz_rzeczywisty FROM {table_plan} WHERE id = %s LIMIT 1", (order_row['zasyp_id'],))
                paired_row = cur.fetchone()
            else:
                cur.execute(f"SELECT id, sekcja, real_start, real_stop, nr_partii, tonaz_rzeczywisty FROM {table_plan} WHERE zasyp_id = %s AND COALESCE(is_deleted, 0) = 0 LIMIT 1", (order_row['id'],))
                paired_row = cur.fetchone()

            win_start, win_end = QuickTraceabilityService._resolve_order_window(order_row, paired_row)
            lookback_start = win_start - timedelta(days=max(1, int(lookback_days or 60)))

            # Produced pallets summary for this order (or paired workowanie order)
            plan_ids = [order_row['id']] + ([paired_row['id']] if paired_row else [])
            placeholders = ','.join(['%s'] * len(plan_ids))
            produced_pallets = []
            try:
                cur.execute(
                    f"""
                    SELECT nr_palety, COALESCE(waga_potwierdzona, waga, 0) AS waga, status, data_dodania
                    FROM {table_pal}
                    WHERE plan_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    tuple(plan_ids),
                )
                for p in cur.fetchall():
                    produced_pallets.append({
                        'nr_palety': p.get('nr_palety') or '',
                        'waga': float(p.get('waga') or 0),
                        'status': p.get('status') or '',
                        'data_dodania': _fmt_dt(p.get('data_dodania')),
                    })
            except Exception:
                produced_pallets = []

            by_sscc, parent_sscc, by_batch = QuickTraceabilityService._build_delivery_indexes(cur)

            tank_results = []
            for tank_code in tanks:
                # Query both magazyn_agro_ruch and magazyn_ruch for PRODUKCJA movements on this tank
                cur.execute(
                    """
                    SELECT src, id, surowiec_id, nazwa, nr_palety, nr_partii, data_produkcji, data_przydatnosci,
                           typ_opakowania, ilosc, autor_login, autor_data, plan_id, komentarz
                    FROM (
                        SELECT 'AGRO' AS src, r.id, r.surowiec_id,
                               COALESCE(s.nazwa, r.surowiec_nazwa, '') AS nazwa,
                               COALESCE(s.nr_palety, '') AS nr_palety,
                               COALESCE(NULLIF(r.nr_partii, ''), s.nr_partii, '') AS nr_partii,
                               COALESCE(r.data_produkcji, s.data_produkcji) AS data_produkcji,
                               COALESCE(r.data_przydatnosci, s.data_przydatnosci) AS data_przydatnosci,
                               COALESCE(NULLIF(r.typ_opakowania, ''), s.typ_opakowania, '') AS typ_opakowania,
                               ABS(COALESCE(r.ilosc, 0)) AS ilosc,
                               COALESCE(r.autor_login, '') AS autor_login,
                               r.autor_data,
                               r.plan_id,
                               COALESCE(r.komentarz, '') AS komentarz
                        FROM magazyn_agro_ruch r
                        LEFT JOIN magazyn_surowce s ON s.id = r.surowiec_id
                        WHERE UPPER(REPLACE(REPLACE(COALESCE(r.zbiornik, ''), ' ', ''), '-', '')) = %s
                          AND r.typ_ruchu = 'PRODUKCJA'
                          AND COALESCE(r.status, 'POTWIERDZONE') <> 'ANULOWANE'
                          AND r.autor_data >= %s AND r.autor_data <= %s
                        UNION ALL
                        SELECT 'PSD' AS src, r.id, r.surowiec_id,
                               COALESCE(s.nazwa, r.surowiec_nazwa, '') AS nazwa,
                               COALESCE(s.nr_palety, '') AS nr_palety,
                               COALESCE(NULLIF(r.nr_partii, ''), s.nr_partii, '') AS nr_partii,
                               COALESCE(r.data_produkcji, s.data_produkcji) AS data_produkcji,
                               COALESCE(r.data_przydatnosci, s.data_przydatnosci) AS data_przydatnosci,
                               COALESCE(NULLIF(r.typ_opakowania, ''), s.typ_opakowania, '') AS typ_opakowania,
                               ABS(COALESCE(r.ilosc, 0)) AS ilosc,
                               COALESCE(r.autor_login, '') AS autor_login,
                               r.autor_data,
                               r.plan_id,
                               COALESCE(r.komentarz, '') AS komentarz
                        FROM magazyn_ruch r
                        LEFT JOIN magazyn_surowce s ON s.id = r.surowiec_id
                        WHERE UPPER(REPLACE(REPLACE(COALESCE(r.zbiornik, ''), ' ', ''), '-', '')) = %s
                          AND r.typ_ruchu = 'PRODUKCJA'
                          AND COALESCE(r.status, 'POTWIERDZONE') <> 'ANULOWANE'
                          AND r.autor_data >= %s AND r.autor_data <= %s
                    ) combined
                    ORDER BY autor_data DESC, id DESC
                    """,
                    (tank_code, lookback_start, win_end, tank_code, lookback_start, win_end),
                )
                all_moves = cur.fetchall()

                # Separate movements during the order window vs most recent carry-over before window_start
                during_moves = []
                before_moves = []
                for m in all_moves:
                    dt = m.get('autor_data')
                    if m.get('plan_id') in plan_ids or (isinstance(dt, datetime) and win_start <= dt <= win_end):
                        during_moves.append(m)
                    elif isinstance(dt, datetime) and dt < win_start:
                        before_moves.append(m)

                selected_moves = []
                # Include the last pallet loaded onto the tank BEFORE the order started (carry-over)
                if before_moves:
                    selected_moves.append((before_moves[0], 'Zasypany przed zleceniem (na zbiorniku)'))
                # Include all pallets loaded DURING the order (chronological)
                for m in reversed(during_moves):
                    selected_moves.append((m, 'Wydano w trakcie zlecenia'))

                pallets_out = []
                seen_keys = set()
                for m, phase_label in selected_moves:
                    sscc = _norm_sscc(m.get('nr_palety'))
                    dedup_key = (sscc or f"ID:{m.get('surowiec_id')}:{m.get('id')}", m.get('autor_data'))
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    sup = QuickTraceabilityService._resolve_supplier(
                        sscc, m.get('nazwa'), m.get('nr_partii'), by_sscc, parent_sscc, by_batch
                    )
                    pallets_out.append({
                        'zbiornik': tank_code,
                        'surowiec': m.get('nazwa') or '—',
                        'nr_palety': sscc or 'Brak SSCC',
                        'nr_partii': m.get('nr_partii') or '—',
                        'data_produkcji': _fmt_date(m.get('data_produkcji')) or '—',
                        'data_przydatnosci': _fmt_date(m.get('data_przydatnosci')) or '—',
                        'ilosc_kg': round(float(m.get('ilosc') or 0), 2),
                        'data_wydania': _fmt_dt(m.get('autor_data')) or '—',
                        'operator': m.get('autor_login') or '—',
                        'etap': phase_label,
                        'dostawca': sup['dostawca'] or '—',
                        'nr_dostawy': sup['nr_dostawy'] or '—',
                        'data_dostawy': sup['data_dostawy'] or '—',
                        'dopasowanie_dostawcy': sup['dopasowanie'],
                    })

                tank_results.append({
                    'zbiornik': tank_code,
                    'count': len(pallets_out),
                    'pallets': pallets_out,
                })

            order_summary = {
                'id': order_row['id'],
                'linia': line_up,
                'data_planu': _fmt_date(order_row.get('data_planu')),
                'sekcja': order_row.get('sekcja') or '',
                'produkt': order_row.get('produkt') or '',
                'status': order_row.get('status') or '',
                'tonaz': float(order_row.get('tonaz') or 0),
                'tonaz_rzeczywisty': float(order_row.get('tonaz_rzeczywisty') or 0),
                'nr_partii': order_row.get('nr_partii') or (paired_row.get('nr_partii') if paired_row else '') or '—',
                'termin_przydatnosci': str(order_row.get('termin_przydatnosci') or '—'),
                'data_produkcji': _fmt_date(order_row.get('data_produkcji') or order_row.get('data_planu')),
                'window_start': _fmt_dt(win_start),
                'window_end': _fmt_dt(win_end),
                'produced_pallets_count': len(produced_pallets),
                'produced_pallets_kg': round(sum(p['waga'] for p in produced_pallets), 2),
                'produced_pallets': produced_pallets,
            }

            return True, 'OK', {
                'order': order_summary,
                'tanks': tank_results,
                'generated_at': datetime.now().strftime('%d.%m.%Y %H:%M'),
            }
        finally:
            conn.close()
