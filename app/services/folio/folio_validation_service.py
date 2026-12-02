"""Read-only validation service for AGRO foil settlement (orders, multi-week rolls, inventory, comments)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import logging

from app.core.database import get_db_connection
from app.services.film_quantity import conversion_weights, decimal_quantity, pieces_from_kg
from app.services.folio.folio_queries import FolioQueries

logger = logging.getLogger(__name__)

TOLERANCE_SZT = 3
TOLERANCE_PCT = 1.0
ERROR_SZT = 10
ERROR_PCT = 3.0

COMMENT_CATEGORIES = (
    ('ZERWANIE', 'Zerwanie folii'),
    ('BLAD_WAGI', 'Błąd wagi / przelicznika'),
    ('RESET_LICZNIKA', 'Reset / błąd licznika MQTT'),
    ('BLAD_SKANU', 'Błąd lub opóźnienie skanu'),
    ('INWENTARYZACJA', 'Korekta inwentaryzacyjna'),
    ('OK', 'Wyjaśnione — OK'),
    ('INNE', 'Inne'),
)


def _to_float(val, default=0.0) -> float:
    try:
        if val is None or val == '':
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val, default=0) -> int:
    try:
        if val is None or val == '':
            return default
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _to_kg(szt: float | int | None, piece_weight_kg: Decimal | float | None) -> float | None:
    if szt is None or piece_weight_kg is None:
        return None
    try:
        weight = decimal_quantity(abs(szt)) * decimal_quantity(piece_weight_kg)
        signed = -weight if float(szt) < 0 else weight
        return round(float(signed), 3)
    except Exception:
        return None


def _fmt_dt(val) -> str:
    if not val:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d %H:%M')
    if isinstance(val, date):
        return val.strftime('%Y-%m-%d')
    return str(val)[:16]


def _get_live_mqtt_counter() -> int | None:
    try:
        from app.services.folio_service import _get_mqtt_counter
        val = _get_mqtt_counter()
        return int(val) if val is not None else None
    except Exception:
        return None


def _lookup_piece_weight(weights: dict, name: str | None) -> Decimal | None:
    if not name:
        return None
    return weights.get(str(name).strip().casefold())


def _safe_table_query(cursor, sql: str, params=()):
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    except Exception as exc:
        if getattr(exc, 'errno', None) in (1146, 1054):
            return []
        logger.warning('FoilValidationService query skipped (%s): %s', sql[:60], exc)
        return []


class FoilValidationService:
    """Computes read-only foil settlement validation per order and across multi-week roll lifecycles."""

    @staticmethod
    def ensure_tables(cursor) -> None:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS folio_walidacja_komentarze (
                id INT AUTO_INCREMENT PRIMARY KEY,
                plan_id INT NULL,
                link_id INT NULL,
                opakowanie_id INT NULL,
                sscc VARCHAR(64) NULL,
                kategoria VARCHAR(40) NOT NULL DEFAULT 'INNE',
                tresc TEXT NOT NULL,
                autor_login VARCHAR(100) NOT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_folio_wal_kom_plan (plan_id),
                INDEX idx_folio_wal_kom_link (link_id),
                INDEX idx_folio_wal_kom_opak (opakowanie_id),
                INDEX idx_folio_wal_kom_sscc (sscc)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS folio_walidacja_status (
                id INT AUTO_INCREMENT PRIMARY KEY,
                scope_type VARCHAR(16) NOT NULL,
                scope_id INT NOT NULL,
                status VARCHAR(24) NOT NULL DEFAULT 'ZWERYFIKOWANE',
                notatka VARCHAR(255) NULL,
                autor_login VARCHAR(100) NOT NULL,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uq_folio_walidacja_scope (scope_type, scope_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS folio_walidacja_potwierdzenia (
                id INT AUTO_INCREMENT PRIMARY KEY,
                link_id INT NULL,
                plan_id INT NULL,
                opakowanie_id INT NOT NULL,
                sscc VARCHAR(64) NULL,
                system_szt INT NOT NULL,
                system_kg DECIMAL(10,3) NULL,
                potwierdzone_szt INT NOT NULL,
                potwierdzone_kg DECIMAL(10,3) NULL,
                roznica_szt INT NOT NULL DEFAULT 0,
                roznica_kg DECIMAL(10,3) NULL,
                waga_worka_kg DECIMAL(10,5) NULL,
                uwagi VARCHAR(255) NULL,
                autor_login VARCHAR(100) NOT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_folio_wal_potw_link (link_id),
                INDEX idx_folio_wal_potw_opak (opakowanie_id),
                INDEX idx_folio_wal_potw_plan (plan_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)

    @staticmethod
    def get_roll_mount_context(source_id: int) -> dict:
        """Return Variant B mount-confirmation context for a packaging roll on the scanner."""
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, nazwa, nr_palety, stan_magazynowy, lokalizacja "
                "FROM magazyn_opakowania WHERE id = %s LIMIT 1",
                (int(source_id),),
            )
            row = cur.fetchone()
            if not row:
                return {'found': False}

            weights = conversion_weights(cur)
            piece_weight = _lookup_piece_weight(weights, row.get('nazwa'))
            system_szt = _to_int(row.get('stan_magazynowy'), 0)
            system_kg = _to_kg(system_szt, piece_weight)
            loc = str(row.get('lokalizacja') or '').strip().upper()

            cur.execute(
                "SELECT COUNT(*) AS cnt FROM agro_plan_opakowania WHERE opakowanie_id = %s",
                (int(source_id),),
            )
            prev_row = cur.fetchone() or {}
            prev_uses = int(prev_row.get('cnt') or 0)

            is_reused = prev_uses > 0 or loc in ('LP01', 'MASZYNA', 'DO_ZWROTU')
            return {
                'found': True,
                'source_id': int(row['id']),
                'nazwa': row.get('nazwa') or '',
                'sscc': row.get('nr_palety') or '',
                'lokalizacja': loc,
                'system_szt': system_szt,
                'system_kg': system_kg,
                'waga_worka_kg': float(piece_weight) if piece_weight is not None else None,
                'previous_uses': prev_uses,
                'is_reused_partial': is_reused,
            }
        finally:
            conn.close()

    @staticmethod
    def record_mount_confirmation(
        cursor,
        *,
        link_id: int | None,
        plan_id: int | None,
        opakowanie_id: int,
        sscc: str | None,
        roll_name: str | None,
        system_szt: int,
        confirmed_szt: int | None = None,
        confirmed_kg: float | None = None,
        user_login: str = 'System',
        uwagi: str = '',
    ) -> dict | None:
        """Persist Variant B operator mount confirmation without mutating warehouse stock."""
        if confirmed_szt is None and confirmed_kg is None:
            return None

        FoilValidationService.ensure_tables(cursor)
        weights = conversion_weights(cursor)
        piece_weight = _lookup_piece_weight(weights, roll_name)

        sys_szt = _to_int(system_szt, 0)
        sys_kg = _to_kg(sys_szt, piece_weight)

        if confirmed_szt is not None:
            conf_szt = _to_int(confirmed_szt, sys_szt)
            conf_kg = round(float(confirmed_kg), 3) if confirmed_kg is not None else _to_kg(conf_szt, piece_weight)
        else:
            if piece_weight is None:
                raise ValueError('Brak przelicznika folii (waga_worka_kg) do przeliczenia wagi na sztuki.')
            conf_kg = round(float(confirmed_kg), 3)
            conf_szt = pieces_from_kg(conf_kg, piece_weight)

        if conf_szt < 0:
            raise ValueError('Potwierdzona ilość nie może być ujemna.')

        diff_szt = conf_szt - sys_szt
        diff_kg = round(conf_kg - sys_kg, 3) if (conf_kg is not None and sys_kg is not None) else _to_kg(diff_szt, piece_weight)

        cursor.execute(
            """
            INSERT INTO folio_walidacja_potwierdzenia
                (link_id, plan_id, opakowanie_id, sscc, system_szt, system_kg,
                 potwierdzone_szt, potwierdzone_kg, roznica_szt, roznica_kg,
                 waga_worka_kg, uwagi, autor_login)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                link_id,
                plan_id,
                int(opakowanie_id),
                (sscc or '')[:64] or None,
                sys_szt,
                sys_kg,
                conf_szt,
                conf_kg,
                diff_szt,
                diff_kg,
                float(piece_weight) if piece_weight is not None else None,
                str(uwagi or '').strip()[:255] or None,
                str(user_login or 'System')[:100],
            ),
        )
        return {
            'system_szt': sys_szt,
            'system_kg': sys_kg,
            'potwierdzone_szt': conf_szt,
            'potwierdzone_kg': conf_kg,
            'roznica_szt': diff_szt,
            'roznica_kg': diff_kg,
        }

    @staticmethod
    def add_comment(
        *,
        user_login: str,
        tresc: str,
        kategoria: str = 'INNE',
        plan_id: int | None = None,
        link_id: int | None = None,
        opakowanie_id: int | None = None,
        sscc: str | None = None,
    ) -> tuple[bool, str]:
        text = str(tresc or '').strip()
        if len(text) < 2:
            return False, 'Wpisz treść komentarza (minimum 2 znaki).'
        valid_cats = {c[0] for c in COMMENT_CATEGORIES}
        cat = str(kategoria or 'INNE').strip().upper()
        if cat not in valid_cats:
            cat = 'INNE'
        if not any([plan_id, link_id, opakowanie_id, sscc]):
            return False, 'Wskaż zlecenie, cykl rolki lub SSCC do skomentowania.'

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            FoilValidationService.ensure_tables(cur)
            cur.execute(
                """
                INSERT INTO folio_walidacja_komentarze
                    (plan_id, link_id, opakowanie_id, sscc, kategoria, tresc, autor_login)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    int(plan_id) if plan_id else None,
                    int(link_id) if link_id else None,
                    int(opakowanie_id) if opakowanie_id else None,
                    str(sscc).strip()[:64] if sscc else None,
                    cat,
                    text[:2000],
                    str(user_login or 'System')[:100],
                ),
            )
            conn.commit()
            return True, 'Dodano komentarz walidacyjny.'
        finally:
            conn.close()

    @staticmethod
    def set_verification_status(
        *,
        scope_type: str,
        scope_id: int,
        status: str,
        user_login: str,
        notatka: str = '',
    ) -> tuple[bool, str]:
        stype = str(scope_type or '').strip().lower()
        if stype not in ('plan', 'link', 'roll'):
            return False, 'Nieprawidłowy zakres weryfikacji.'
        st = str(status or '').strip().upper()
        if st not in ('ZWERYFIKOWANE', 'DO_WYJASNIENIA', 'COFNIJ'):
            return False, 'Nieprawidłowy status weryfikacji.'

        conn = get_db_connection()
        try:
            cur = conn.cursor()
            FoilValidationService.ensure_tables(cur)
            if st == 'COFNIJ':
                cur.execute(
                    "DELETE FROM folio_walidacja_status WHERE scope_type = %s AND scope_id = %s",
                    (stype, int(scope_id)),
                )
                conn.commit()
                return True, 'Cofnięto status weryfikacji.'

            cur.execute(
                """
                INSERT INTO folio_walidacja_status (scope_type, scope_id, status, notatka, autor_login)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    status = VALUES(status),
                    notatka = VALUES(notatka),
                    autor_login = VALUES(autor_login),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    stype,
                    int(scope_id),
                    st,
                    str(notatka or '').strip()[:255] or None,
                    str(user_login or 'System')[:100],
                ),
            )
            conn.commit()
            label = 'Oznaczono jako zweryfikowane.' if st == 'ZWERYFIKOWANE' else 'Oznaczono do wyjaśnienia.'
            return True, label
        finally:
            conn.close()

    @staticmethod
    def _evaluate_discrepancy(diff_szt: int, ref_szt: int, has_critical: bool, has_warn: bool) -> tuple[str, float]:
        pct = round((abs(diff_szt) / max(ref_szt, 1)) * 100.0, 2) if ref_szt > 0 else (100.0 if diff_szt != 0 else 0.0)
        if has_critical or abs(diff_szt) > ERROR_SZT or pct > ERROR_PCT:
            return 'error', pct
        if has_warn or abs(diff_szt) > TOLERANCE_SZT or pct > TOLERANCE_PCT:
            return 'warn', pct
        return 'ok', pct

    @staticmethod
    def get_validation_overview(
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        status_filter: str = 'all',
        query: str = '',
    ) -> dict:
        """Build per-order validation summary + expanded roll cycles for AGRO Workowanie."""
        today = date.today()
        d_to = date_to or today.isoformat()
        d_from = date_from or (today - timedelta(days=14)).isoformat()
        q_norm = str(query or '').strip().lower()

        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            FoilValidationService.ensure_tables(cur)
            weights = conversion_weights(cur)
            live_counter = _get_live_mqtt_counter()

            cur.execute(
                """
                SELECT p.id, p.data_planu, p.produkt, p.sekcja, p.typ_produkcji, p.status,
                       p.tonaz, p.tonaz_rzeczywisty, p.opakowanie_id,
                       p.start_machine_counter, p.stop_machine_counter,
                       p.real_start, p.real_stop,
                       o.nazwa AS wymagana_folia
                FROM plan_produkcji_agro p
                LEFT JOIN magazyn_opakowania o ON o.id = p.opakowanie_id
                WHERE p.sekcja = 'Workowanie'
                  AND COALESCE(p.is_deleted, 0) = 0
                  AND p.data_planu BETWEEN %s AND %s
                  AND p.status IN ('w toku', 'zawieszone', 'wstrzymane', 'zakonczone')
                ORDER BY p.data_planu DESC, p.id DESC
                """,
                (d_from, d_to),
            )
            raw_plans = [
                p for p in cur.fetchall()
                if FolioQueries.is_bagged_workowanie_plan(
                    p.get('sekcja'), p.get('typ_produkcji'), p.get('produkt')
                )
            ]

            plan_ids = [int(p['id']) for p in raw_plans]
            if not plan_ids:
                return {
                    'date_from': d_from,
                    'date_to': d_to,
                    'orders': [],
                    'kpi': {
                        'total_orders': 0, 'ok_count': 0, 'warn_count': 0,
                        'error_count': 0, 'verified_count': 0,
                        'total_mqtt_szt': 0, 'total_mqtt_kg': 0.0,
                        'total_strata_szt': 0, 'total_strata_kg': 0.0,
                    },
                    'tolerance_szt': TOLERANCE_SZT,
                    'tolerance_pct': TOLERANCE_PCT,
                }

            ph = ','.join(['%s'] * len(plan_ids))

            # 1. Roll mounts (agro_plan_opakowania)
            links_rows = _safe_table_query(
                cur,
                f"""
                SELECT ap.id AS link_id, ap.plan_id, ap.opakowanie_id, ap.stan_poczatkowy,
                       ap.is_active, ap.licznik_start, ap.created_at AS mount_at,
                       o.nazwa AS opak_nazwa, o.nr_palety AS sscc, o.lokalizacja AS current_loc,
                       o.stan_magazynowy AS current_stock
                FROM agro_plan_opakowania ap
                LEFT JOIN magazyn_opakowania o ON o.id = ap.opakowanie_id
                WHERE ap.plan_id IN ({ph})
                ORDER BY ap.plan_id, ap.id ASC
                """,
                plan_ids,
            )

            opak_ids = sorted({int(r['opakowanie_id']) for r in links_rows if r.get('opakowanie_id')})
            link_ids = [int(r['link_id']) for r in links_rows]

            # 2. Global usage ordinal per roll (across all weeks!)
            roll_use_ordinals = {}
            if opak_ids:
                oph = ','.join(['%s'] * len(opak_ids))
                all_uses = _safe_table_query(
                    cur,
                    f"SELECT id, opakowanie_id FROM agro_plan_opakowania WHERE opakowanie_id IN ({oph}) ORDER BY id ASC",
                    opak_ids,
                )
                by_opak = {}
                for u in all_uses:
                    by_opak.setdefault(int(u['opakowanie_id']), []).append(int(u['id']))
                for oid, lids in by_opak.items():
                    total = len(lids)
                    for idx, lid in enumerate(lids, 1):
                        roll_use_ordinals[lid] = (idx, total)

            # 3. Settlement events (WSADZENIE / ZAMKNIECIE)
            events_by_link = {}
            if link_ids:
                lph = ','.join(['%s'] * len(link_ids))
                ev_rows = _safe_table_query(
                    cur,
                    f"""
                    SELECT id, plan_id, link_id, opakowanie_id, typ_zdarzenia,
                           stan_przed, zuzyte_worki, straty_worki, pozostalo_na_rolce,
                           licznik_start, licznik_stop, lokalizacja_zwrotu,
                           autor_login, created_at
                    FROM agro_workowanie_rozliczenie
                    WHERE link_id IN ({lph})
                    ORDER BY id ASC
                    """,
                    link_ids,
                )
                for ev in ev_rows:
                    lid = int(ev['link_id'])
                    events_by_link.setdefault(lid, {})[str(ev.get('typ_zdarzenia') or '').upper()] = ev

            # 4. Variant B mount confirmations
            conf_by_link = {}
            if link_ids:
                lph = ','.join(['%s'] * len(link_ids))
                for c in _safe_table_query(
                    cur,
                    f"SELECT * FROM folio_walidacja_potwierdzenia WHERE link_id IN ({lph}) ORDER BY id DESC",
                    link_ids,
                ):
                    lid = int(c['link_id'])
                    conf_by_link.setdefault(lid, c)

            # 5. Inventory adjustments for any roll touched in these orders
            inw_by_opak = {}
            if opak_ids:
                oph = ','.join(['%s'] * len(opak_ids))
                for h in _safe_table_query(
                    cur,
                    f"""
                    SELECT paleta_id, typ_ruchu, waga_przed, waga_po, data_ruchu, uwagi
                    FROM palety_historia
                    WHERE paleta_id IN ({oph})
                      AND typ_ruchu IN ('INWENTARYZACJA_KOREKTA', 'INWENTARYZACJA_BRAK')
                    ORDER BY data_ruchu DESC
                    """,
                    opak_ids,
                ):
                    inw_by_opak.setdefault(int(h['paleta_id']), []).append(h)

            # 6. Verification statuses & comments
            status_map = {}
            for s in _safe_table_query(
                cur,
                f"SELECT * FROM folio_walidacja_status WHERE scope_type = 'plan' AND scope_id IN ({ph})",
                plan_ids,
            ):
                status_map[('plan', int(s['scope_id']))] = s
            if link_ids:
                lph = ','.join(['%s'] * len(link_ids))
                for s in _safe_table_query(
                    cur,
                    f"SELECT * FROM folio_walidacja_status WHERE scope_type = 'link' AND scope_id IN ({lph})",
                    link_ids,
                ):
                    status_map[('link', int(s['scope_id']))] = s

            comments_by_plan = {}
            comments_by_link = {}
            for c in _safe_table_query(
                cur,
                f"""
                SELECT * FROM folio_walidacja_komentarze
                WHERE plan_id IN ({ph})
                ORDER BY created_at DESC, id DESC
                """,
                plan_ids,
            ):
                c_item = {
                    'id': c['id'],
                    'plan_id': c.get('plan_id'),
                    'link_id': c.get('link_id'),
                    'opakowanie_id': c.get('opakowanie_id'),
                    'sscc': c.get('sscc'),
                    'kategoria': c.get('kategoria') or 'INNE',
                    'tresc': c.get('tresc') or '',
                    'autor_login': c.get('autor_login') or '',
                    'created_at': _fmt_dt(c.get('created_at')),
                }
                if c.get('link_id'):
                    comments_by_link.setdefault(int(c['link_id']), []).append(c_item)
                if c.get('plan_id'):
                    comments_by_plan.setdefault(int(c['plan_id']), []).append(c_item)

            links_by_plan = {}
            for r in links_rows:
                links_by_plan.setdefault(int(r['plan_id']), []).append(r)

            orders = []
            kpi = {
                'total_orders': 0, 'ok_count': 0, 'warn_count': 0,
                'error_count': 0, 'verified_count': 0,
                'total_mqtt_szt': 0, 'total_mqtt_kg': 0.0,
                'total_strata_szt': 0, 'total_strata_kg': 0.0,
            }

            for plan in raw_plans:
                pid = int(plan['id'])
                p_links = links_by_plan.get(pid, [])
                req_film = plan.get('wymagana_folia') or (p_links[0].get('opak_nazwa') if p_links else '')
                plan_pw = _lookup_piece_weight(weights, req_film)
                prod_bags = FolioQueries.get_plan_produced_bags(cur, pid)
                palety_worki_szt = _to_int(prod_bags.get('expected_bags'), 0)

                plan_start_cnt = plan.get('start_machine_counter')
                plan_stop_cnt = plan.get('stop_machine_counter')
                if plan_stop_cnt is None and plan.get('status') == 'w toku':
                    plan_stop_cnt = live_counter
                order_mqtt_szt = (
                    max(0, int(plan_stop_cnt) - int(plan_start_cnt))
                    if (plan_start_cnt is not None and plan_stop_cnt is not None and int(plan_stop_cnt) >= int(plan_start_cnt))
                    else 0
                )

                cycles = []
                order_flags = []
                has_critical = False
                has_warn = False

                sum_mqtt_szt = 0
                sum_fiz_szt = 0
                sum_strata_szt = 0
                sum_mount_diff_szt = 0
                sum_mqtt_kg = 0.0
                sum_fiz_kg = 0.0
                sum_strata_kg = 0.0
                has_any_kg = plan_pw is not None

                prev_stop = None
                first_mounted_start = None

                for r in p_links:
                    lid = int(r['link_id'])
                    oid = int(r['opakowanie_id']) if r.get('opakowanie_id') else None
                    roll_name = r.get('opak_nazwa') or req_film or ''
                    pw = _lookup_piece_weight(weights, roll_name) or plan_pw
                    if pw is not None:
                        has_any_kg = True

                    ev_map = events_by_link.get(lid, {})
                    ev_in = ev_map.get('WSADZENIE') or {}
                    ev_out = ev_map.get('ZAMKNIECIE') or {}
                    conf = conf_by_link.get(lid)

                    is_prepared = r.get('licznik_start') is None and not ev_out
                    is_active = bool(r.get('is_active'))
                    stan_start_szt = _to_int(r.get('stan_poczatkowy'), 0)
                    eff_start_szt = _to_int(conf['potwierdzone_szt'], stan_start_szt) if conf else stan_start_szt
                    mount_diff_szt = _to_int(conf['roznica_szt'], 0) if conf else 0
                    sum_mount_diff_szt += mount_diff_szt

                    c_start = r.get('licznik_start')
                    if c_start is None and ev_out.get('licznik_start') is not None:
                        c_start = ev_out.get('licznik_start')
                    c_stop = ev_out.get('licznik_stop') if ev_out else (live_counter if (is_active and not is_prepared) else None)

                    c_flags = []
                    c_crit = False
                    c_warn = False

                    if pw is None:
                        c_flags.append(('warn', 'Brak przelicznika kg'))
                        c_warn = True

                    if conf and mount_diff_szt != 0:
                        c_flags.append(('warn', f'Korekta przy założeniu: {mount_diff_szt:+d} szt'))
                        c_warn = True

                    if oid and inw_by_opak.get(oid):
                        c_flags.append(('info', f'INW ({len(inw_by_opak[oid])})'))

                    if is_active and plan.get('status') == 'zakonczone':
                        c_flags.append(('error', 'Niezdjęta po zamknięciu zlecenia'))
                        c_crit = True

                    mqtt_used = 0
                    if not is_prepared and c_start is not None and c_stop is not None:
                        if int(c_stop) < int(c_start):
                            c_flags.append(('error', f'Cofnięcie licznika ({c_start}→{c_stop})'))
                            c_crit = True
                        else:
                            mqtt_used = int(c_stop) - int(c_start)
                            if first_mounted_start is None:
                                first_mounted_start = int(c_start)
                            if prev_stop is not None and (int(c_start) - prev_stop) > TOLERANCE_SZT:
                                gap = int(c_start) - prev_stop
                                c_flags.append(('error', f'Dziura MQTT przed rolką: +{gap} szt'))
                                c_crit = True
                            prev_stop = int(c_stop)

                    if ev_out:
                        pozostalo_szt = _to_int(ev_out.get('pozostalo_na_rolce'), 0)
                        fiz_used = max(0, eff_start_szt - pozostalo_szt)
                        strata_szt = fiz_used - mqtt_used
                    elif is_active and not is_prepared:
                        pozostalo_szt = max(0, eff_start_szt - mqtt_used)
                        fiz_used = mqtt_used
                        strata_szt = 0
                    else:
                        pozostalo_szt = eff_start_szt
                        fiz_used = 0
                        strata_szt = 0

                    c_status, c_pct = FoilValidationService._evaluate_discrepancy(
                        strata_szt, max(mqtt_used, fiz_used), c_crit, c_warn
                    )
                    if abs(strata_szt) > TOLERANCE_SZT or c_pct > TOLERANCE_PCT:
                        c_flags.append((
                            'error' if (abs(strata_szt) > ERROR_SZT or c_pct > ERROR_PCT) else 'warn',
                            f'Rozbieżność {strata_szt:+d} szt ({c_pct:.1f}%)',
                        ))

                    if c_status == 'error':
                        has_critical = True
                    elif c_status == 'warn':
                        has_warn = True

                    if not is_prepared:
                        sum_mqtt_szt += mqtt_used
                        sum_fiz_szt += fiz_used
                        sum_strata_szt += strata_szt
                        if pw is not None:
                            sum_mqtt_kg += _to_kg(mqtt_used, pw) or 0.0
                            sum_fiz_kg += _to_kg(fiz_used, pw) or 0.0
                            sum_strata_kg += _to_kg(strata_szt, pw) or 0.0

                    use_idx, use_total = roll_use_ordinals.get(lid, (1, 1))
                    cycles.append({
                        'link_id': lid,
                        'opakowanie_id': oid,
                        'sscc': r.get('sscc') or '',
                        'nazwa': roll_name,
                        'use_idx': use_idx,
                        'use_total': use_total,
                        'is_active': is_active,
                        'is_prepared': is_prepared,
                        'mount_at': _fmt_dt(ev_in.get('created_at') or r.get('mount_at')),
                        'close_at': _fmt_dt(ev_out.get('created_at')) if ev_out else '',
                        'mount_by': ev_in.get('autor_login') or '',
                        'close_by': ev_out.get('autor_login') or '',
                        'stan_start_szt': stan_start_szt,
                        'stan_start_kg': _to_kg(stan_start_szt, pw),
                        'eff_start_szt': eff_start_szt,
                        'eff_start_kg': _to_kg(eff_start_szt, pw),
                        'confirmation': conf,
                        'licznik_start': c_start,
                        'licznik_stop': c_stop,
                        'mqtt_szt': mqtt_used,
                        'mqtt_kg': _to_kg(mqtt_used, pw),
                        'pozostalo_szt': pozostalo_szt,
                        'pozostalo_kg': _to_kg(pozostalo_szt, pw),
                        'fiz_szt': fiz_used,
                        'fiz_kg': _to_kg(fiz_used, pw),
                        'strata_szt': strata_szt,
                        'strata_kg': _to_kg(strata_szt, pw),
                        'strata_pct': c_pct,
                        'lokalizacja_zwrotu': ev_out.get('lokalizacja_zwrotu') or (r.get('current_loc') or ''),
                        'status': c_status,
                        'flags': c_flags,
                        'verification': status_map.get(('link', lid)),
                        'comments': comments_by_link.get(lid, []),
                        'has_inventory': bool(oid and inw_by_opak.get(oid)),
                    })

                mounted_cycles = [c for c in cycles if not c['is_prepared']]
                if not mounted_cycles and (order_mqtt_szt > TOLERANCE_SZT or palety_worki_szt > TOLERANCE_SZT):
                    order_flags.append(('error', 'Brak założonej rolki mimo produkcji'))
                    has_critical = True
                if (
                    plan_start_cnt is not None
                    and first_mounted_start is not None
                    and (first_mounted_start - int(plan_start_cnt)) > TOLERANCE_SZT
                ):
                    gap0 = first_mounted_start - int(plan_start_cnt)
                    order_flags.append(('error', f'Dziura MQTT na starcie zlecenia: +{gap0} szt'))
                    has_critical = True

                ref_mqtt_szt = sum_mqtt_szt if sum_mqtt_szt > 0 else order_mqtt_szt
                order_status, order_pct = FoilValidationService._evaluate_discrepancy(
                    sum_strata_szt, max(ref_mqtt_szt, sum_fiz_szt), has_critical, has_warn
                )
                if sum_mount_diff_szt != 0:
                    order_flags.append(('warn', f'Różnica przy założeniu: {sum_mount_diff_szt:+d} szt'))
                if any(c['has_inventory'] for c in cycles):
                    order_flags.append(('info', 'INW'))

                plan_verif = status_map.get(('plan', pid))
                is_verified = bool(plan_verif and plan_verif.get('status') == 'ZWERYFIKOWANE')

                # Search filter
                if q_norm:
                    haystack = ' '.join([
                        str(pid),
                        str(plan.get('produkt') or ''),
                        str(req_film or ''),
                        ' '.join(c['sscc'] for c in cycles),
                    ]).lower()
                    if q_norm not in haystack:
                        continue

                # Status filter
                if status_filter == 'issues' and order_status == 'ok':
                    continue
                if status_filter == 'error' and order_status != 'error':
                    continue
                if status_filter == 'warn' and order_status != 'warn':
                    continue
                if status_filter == 'ok' and order_status != 'ok':
                    continue
                if status_filter == 'unverified' and is_verified:
                    continue
                if status_filter == 'verified' and not is_verified:
                    continue

                order_item = {
                    'plan_id': pid,
                    'data_planu': str(plan.get('data_planu') or ''),
                    'produkt': plan.get('produkt') or '',
                    'status_planu': plan.get('status') or '',
                    'wymagana_folia': req_film or '',
                    'waga_worka_kg': float(plan_pw) if plan_pw is not None else None,
                    'plan_start_counter': plan_start_cnt,
                    'plan_stop_counter': plan_stop_cnt,
                    'order_mqtt_szt': order_mqtt_szt,
                    'order_mqtt_kg': _to_kg(order_mqtt_szt, plan_pw),
                    'palety_count': prod_bags.get('palety_count', 0),
                    'palety_worki_szt': palety_worki_szt,
                    'palety_worki_kg': _to_kg(palety_worki_szt, plan_pw),
                    'mqtt_szt': sum_mqtt_szt,
                    'mqtt_kg': round(sum_mqtt_kg, 3) if has_any_kg else None,
                    'fiz_szt': sum_fiz_szt,
                    'fiz_kg': round(sum_fiz_kg, 3) if has_any_kg else None,
                    'strata_szt': sum_strata_szt,
                    'strata_kg': round(sum_strata_kg, 3) if has_any_kg else None,
                    'strata_pct': order_pct,
                    'mount_diff_szt': sum_mount_diff_szt,
                    'validation_status': order_status,
                    'flags': order_flags,
                    'cycles': cycles,
                    'verification': plan_verif,
                    'is_verified': is_verified,
                    'comments': comments_by_plan.get(pid, []),
                }
                orders.append(order_item)

                kpi['total_orders'] += 1
                kpi[f'{order_status}_count'] += 1
                if is_verified:
                    kpi['verified_count'] += 1
                kpi['total_mqtt_szt'] += ref_mqtt_szt
                kpi['total_mqtt_kg'] = round(kpi['total_mqtt_kg'] + (order_item['mqtt_kg'] or 0.0), 3)
                kpi['total_strata_szt'] += sum_strata_szt
                kpi['total_strata_kg'] = round(kpi['total_strata_kg'] + (order_item['strata_kg'] or 0.0), 3)

            return {
                'date_from': d_from,
                'date_to': d_to,
                'orders': orders,
                'kpi': kpi,
                'tolerance_szt': TOLERANCE_SZT,
                'tolerance_pct': TOLERANCE_PCT,
            }
        finally:
            conn.close()

    @staticmethod
    def list_rolls_summary(query: str = '', only_reused: bool = False, limit: int = 80) -> list[dict]:
        """List film rolls with multi-week usage counts, inventory flags, and lifetime balances."""
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            FoilValidationService.ensure_tables(cur)
            weights = conversion_weights(cur)
            q = str(query or '').strip()

            params = []
            where_q = ''
            if q:
                where_q = "AND (o.nr_palety LIKE %s OR o.nazwa LIKE %s OR CAST(o.id AS CHAR) = %s)"
                params.extend([f'%{q}%', f'%{q}%', q])
            having = "HAVING COUNT(ap.id) >= 2" if only_reused else ""

            rows = _safe_table_query(
                cur,
                f"""
                SELECT o.id AS opakowanie_id, o.nr_palety AS sscc, o.nazwa, o.lokalizacja,
                       o.stan_magazynowy AS current_stock,
                       COUNT(ap.id) AS uses_count,
                       MIN(ap.created_at) AS first_use,
                       MAX(ap.created_at) AS last_use
                FROM agro_plan_opakowania ap
                JOIN magazyn_opakowania o ON o.id = ap.opakowanie_id
                WHERE 1=1 {where_q}
                GROUP BY o.id, o.nr_palety, o.nazwa, o.lokalizacja, o.stan_magazynowy
                {having}
                ORDER BY last_use DESC
                LIMIT %s
                """,
                (*params, int(limit)),
            )

            opak_ids = [int(r['opakowanie_id']) for r in rows]
            inw_counts = {}
            if opak_ids:
                oph = ','.join(['%s'] * len(opak_ids))
                for h in _safe_table_query(
                    cur,
                    f"""
                    SELECT paleta_id, COUNT(*) AS cnt
                    FROM palety_historia
                    WHERE paleta_id IN ({oph})
                      AND typ_ruchu IN ('INWENTARYZACJA_KOREKTA', 'INWENTARYZACJA_BRAK')
                    GROUP BY paleta_id
                    """,
                    opak_ids,
                ):
                    inw_counts[int(h['paleta_id'])] = int(h['cnt'] or 0)

            out = []
            for r in rows:
                oid = int(r['opakowanie_id'])
                pw = _lookup_piece_weight(weights, r.get('nazwa'))
                stock = _to_int(r.get('current_stock'), 0)
                out.append({
                    'opakowanie_id': oid,
                    'sscc': r.get('sscc') or f'ID-{oid}',
                    'nazwa': r.get('nazwa') or '',
                    'lokalizacja': r.get('lokalizacja') or '',
                    'current_stock_szt': stock,
                    'current_stock_kg': _to_kg(stock, pw),
                    'uses_count': int(r.get('uses_count') or 0),
                    'first_use': _fmt_dt(r.get('first_use')),
                    'last_use': _fmt_dt(r.get('last_use')),
                    'inw_count': inw_counts.get(oid, 0),
                })
            return out
        finally:
            conn.close()

    @staticmethod
    def get_roll_lifecycle(roll_ref: str | int) -> dict | None:
        """Build complete multi-week timeline for a roll (cycles + mount confirmations + inventory)."""
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            FoilValidationService.ensure_tables(cur)
            weights = conversion_weights(cur)
            live_counter = _get_live_mqtt_counter()

            ref_str = str(roll_ref or '').strip()
            if ref_str.isdigit():
                cur.execute(
                    "SELECT id, nr_palety, nazwa, lokalizacja, stan_magazynowy, nr_partii "
                    "FROM magazyn_opakowania WHERE id = %s LIMIT 1",
                    (int(ref_str),),
                )
            else:
                cur.execute(
                    "SELECT id, nr_palety, nazwa, lokalizacja, stan_magazynowy, nr_partii "
                    "FROM magazyn_opakowania WHERE UPPER(nr_palety) = UPPER(%s) ORDER BY id DESC LIMIT 1",
                    (ref_str,),
                )
            roll = cur.fetchone()
            if not roll:
                return None

            oid = int(roll['id'])
            sscc = roll.get('nr_palety') or ''
            pw = _lookup_piece_weight(weights, roll.get('nazwa'))

            links = _safe_table_query(
                cur,
                """
                SELECT ap.id AS link_id, ap.plan_id, ap.stan_poczatkowy, ap.is_active,
                       ap.licznik_start, ap.created_at AS mount_at,
                       p.data_planu, p.produkt, p.status AS status_planu
                FROM agro_plan_opakowania ap
                LEFT JOIN plan_produkcji_agro p ON p.id = ap.plan_id
                WHERE ap.opakowanie_id = %s
                ORDER BY ap.id ASC
                """,
                (oid,),
            )
            link_ids = [int(x['link_id']) for x in links]

            ev_by_link = {}
            conf_by_link = {}
            if link_ids:
                lph = ','.join(['%s'] * len(link_ids))
                for ev in _safe_table_query(
                    cur,
                    f"SELECT * FROM agro_workowanie_rozliczenie WHERE link_id IN ({lph}) ORDER BY id ASC",
                    link_ids,
                ):
                    ev_by_link.setdefault(int(ev['link_id']), {})[str(ev.get('typ_zdarzenia') or '').upper()] = ev
                for cf in _safe_table_query(
                    cur,
                    f"SELECT * FROM folio_walidacja_potwierdzenia WHERE link_id IN ({lph}) ORDER BY id DESC",
                    link_ids,
                ):
                    conf_by_link.setdefault(int(cf['link_id']), cf)

            inw_events = _safe_table_query(
                cur,
                """
                SELECT id, typ_ruchu, waga_przed, waga_po, lokalizacja_przed, lokalizacja_po,
                       uzytkownik, data_ruchu, uwagi
                FROM palety_historia
                WHERE paleta_id = %s
                  AND typ_ruchu IN ('INWENTARYZACJA_KOREKTA', 'INWENTARYZACJA_BRAK')
                ORDER BY data_ruchu ASC, id ASC
                """,
                (oid,),
            )

            comments = _safe_table_query(
                cur,
                """
                SELECT * FROM folio_walidacja_komentarze
                WHERE opakowanie_id = %s OR (sscc IS NOT NULL AND sscc = %s)
                ORDER BY created_at DESC, id DESC
                """,
                (oid, sscc),
            )

            # Build chronological timeline + continuity checks between uses
            timeline = []
            prev_pozostalo = None
            prev_close_dt = None
            total_mqtt_szt = 0
            total_prod_loss_szt = 0
            total_mount_diff_szt = 0
            total_inw_delta_szt = 0
            continuity_gaps = 0

            used_inw_ids = set()

            for idx, r in enumerate(links, 1):
                lid = int(r['link_id'])
                ev_map = ev_by_link.get(lid, {})
                ev_in = ev_map.get('WSADZENIE') or {}
                ev_out = ev_map.get('ZAMKNIECIE') or {}
                conf = conf_by_link.get(lid)

                mount_dt = ev_in.get('created_at') or r.get('mount_at')
                close_dt = ev_out.get('created_at')

                # Inject any inventory events that occurred between prev_close_dt and mount_dt
                inw_between_delta = 0
                for ie in inw_events:
                    if ie['id'] in used_inw_ids:
                        continue
                    ie_dt = ie.get('data_ruchu')
                    if mount_dt and ie_dt and ie_dt <= mount_dt:
                        used_inw_ids.add(ie['id'])
                        w_before = _to_int(ie.get('waga_przed'), 0)
                        w_after = _to_int(ie.get('waga_po'), 0)
                        delta = w_after - w_before
                        inw_between_delta += delta
                        total_inw_delta_szt += delta
                        timeline.append({
                            'kind': 'inventory',
                            'typ_ruchu': ie.get('typ_ruchu'),
                            'date': _fmt_dt(ie_dt),
                            'before_szt': w_before,
                            'before_kg': _to_kg(w_before, pw),
                            'after_szt': w_after,
                            'after_kg': _to_kg(w_after, pw),
                            'delta_szt': delta,
                            'delta_kg': _to_kg(delta, pw),
                            'user': ie.get('uzytkownik') or '',
                            'uwagi': ie.get('uwagi') or '',
                        })

                stan_start = _to_int(r.get('stan_poczatkowy'), 0)
                eff_start = _to_int(conf['potwierdzone_szt'], stan_start) if conf else stan_start
                mount_diff = _to_int(conf['roznica_szt'], 0) if conf else 0
                total_mount_diff_szt += mount_diff

                continuity_status = 'first'
                continuity_delta = 0
                gap_days = None
                if prev_pozostalo is not None:
                    expected_start = prev_pozostalo + inw_between_delta
                    continuity_delta = stan_start - expected_start
                    if continuity_delta == 0:
                        continuity_status = 'inw_explained' if inw_between_delta != 0 else 'ok'
                    else:
                        continuity_status = 'gap'
                        continuity_gaps += 1
                    if prev_close_dt and mount_dt:
                        try:
                            gap_days = max(0, (mount_dt - prev_close_dt).days)
                        except Exception:
                            gap_days = None

                is_prepared = r.get('licznik_start') is None and not ev_out
                is_active = bool(r.get('is_active'))
                c_start = r.get('licznik_start') if r.get('licznik_start') is not None else ev_out.get('licznik_start')
                c_stop = ev_out.get('licznik_stop') if ev_out else (live_counter if (is_active and not is_prepared) else None)
                mqtt_used = (
                    max(0, int(c_stop) - int(c_start))
                    if (not is_prepared and c_start is not None and c_stop is not None and int(c_stop) >= int(c_start))
                    else 0
                )
                pozostalo = _to_int(ev_out.get('pozostalo_na_rolce'), 0) if ev_out else max(0, eff_start - mqtt_used)
                fiz_used = max(0, eff_start - pozostalo) if ev_out else (mqtt_used if not is_prepared else 0)
                strata = (fiz_used - mqtt_used) if ev_out else 0

                if not is_prepared:
                    total_mqtt_szt += mqtt_used
                    total_prod_loss_szt += strata

                timeline.append({
                    'kind': 'cycle',
                    'use_idx': idx,
                    'link_id': lid,
                    'plan_id': r.get('plan_id'),
                    'data_planu': str(r.get('data_planu') or ''),
                    'produkt': r.get('produkt') or '',
                    'mount_at': _fmt_dt(mount_dt),
                    'close_at': _fmt_dt(close_dt),
                    'gap_days': gap_days,
                    'continuity_status': continuity_status,
                    'continuity_delta_szt': continuity_delta,
                    'continuity_delta_kg': _to_kg(continuity_delta, pw),
                    'stan_start_szt': stan_start,
                    'stan_start_kg': _to_kg(stan_start, pw),
                    'eff_start_szt': eff_start,
                    'eff_start_kg': _to_kg(eff_start, pw),
                    'confirmation': conf,
                    'licznik_start': c_start,
                    'licznik_stop': c_stop,
                    'mqtt_szt': mqtt_used,
                    'mqtt_kg': _to_kg(mqtt_used, pw),
                    'pozostalo_szt': pozostalo,
                    'pozostalo_kg': _to_kg(pozostalo, pw),
                    'strata_szt': strata,
                    'strata_kg': _to_kg(strata, pw),
                    'is_active': is_active,
                    'is_prepared': is_prepared,
                })
                if ev_out:
                    prev_pozostalo = pozostalo
                    prev_close_dt = close_dt

            # Remaining inventory events after the last cycle
            for ie in inw_events:
                if ie['id'] in used_inw_ids:
                    continue
                w_before = _to_int(ie.get('waga_przed'), 0)
                w_after = _to_int(ie.get('waga_po'), 0)
                delta = w_after - w_before
                total_inw_delta_szt += delta
                timeline.append({
                    'kind': 'inventory',
                    'typ_ruchu': ie.get('typ_ruchu'),
                    'date': _fmt_dt(ie.get('data_ruchu')),
                    'before_szt': w_before,
                    'before_kg': _to_kg(w_before, pw),
                    'after_szt': w_after,
                    'after_kg': _to_kg(w_after, pw),
                    'delta_szt': delta,
                    'delta_kg': _to_kg(delta, pw),
                    'user': ie.get('uzytkownik') or '',
                    'uwagi': ie.get('uwagi') or '',
                })

            initial_szt = _to_int(links[0]['stan_poczatkowy'], 0) if links else _to_int(roll.get('stan_magazynowy'), 0)
            current_szt = _to_int(roll.get('stan_magazynowy'), 0)

            return {
                'opakowanie_id': oid,
                'sscc': sscc,
                'nazwa': roll.get('nazwa') or '',
                'lokalizacja': roll.get('lokalizacja') or '',
                'waga_worka_kg': float(pw) if pw is not None else None,
                'initial_szt': initial_szt,
                'initial_kg': _to_kg(initial_szt, pw),
                'current_szt': current_szt,
                'current_kg': _to_kg(current_szt, pw),
                'uses_count': len(links),
                'total_mqtt_szt': total_mqtt_szt,
                'total_mqtt_kg': _to_kg(total_mqtt_szt, pw),
                'total_prod_loss_szt': total_prod_loss_szt,
                'total_prod_loss_kg': _to_kg(total_prod_loss_szt, pw),
                'total_mount_diff_szt': total_mount_diff_szt,
                'total_mount_diff_kg': _to_kg(total_mount_diff_szt, pw),
                'total_inw_delta_szt': total_inw_delta_szt,
                'total_inw_delta_kg': _to_kg(total_inw_delta_szt, pw),
                'continuity_gaps': continuity_gaps,
                'timeline': timeline,
                'comments': [
                    {
                        'id': c['id'],
                        'kategoria': c.get('kategoria') or 'INNE',
                        'tresc': c.get('tresc') or '',
                        'autor_login': c.get('autor_login') or '',
                        'created_at': _fmt_dt(c.get('created_at')),
                    }
                    for c in comments
                ],
            }
        finally:
            conn.close()
