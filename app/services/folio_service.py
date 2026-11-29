"""
FolioService — Rozliczenie rolek folii dla AGRO Workowanie.

Obsługuje:
- Pobieranie aktywnych rolek podpiętych do zlecenia
- Zamykanie rolki przez operatora (z wyliczeniem strat)
- Automatyczne zamknięcie rolki (gdy zapełniona lista palet)
- Podsumowanie rolek dla zlecenia
"""
from __future__ import annotations

from datetime import datetime
import json
import math
from typing import Optional

from app.core.database import get_db_connection, get_table_name
from app.dto.folio_events import FoilClosureEvent
from app.services.folio.folio_ledger_writer import FolioLedgerWriter


def _get_mqtt_counter() -> int:
    """Return a valid current counter; missing telemetry must never become zero."""
    from app.services.mqtt_service import get_latest_data
    from app.services.folio.counter_snapshot import require_global_counter
    return require_global_counter(get_latest_data())


class FolioService:
    """Serwis zarządzania rolkami folii dla linii AGRO Workowanie."""

    # Dostępne lokalizacje zwrotu resztki rolki
    LOKALIZACJE_ZWROTU = ['MOP01', 'R06', 'Odpad'] + [f'R06{str(i+1).zfill(2)}01' for i in range(10)]

    @staticmethod
    def get_active_rolls(plan_id: int, external_conn=None) -> list[dict]:
        """
        Zwraca listę aktywnych rolek podpiętych do zlecenia Workowanie.

        Każda rolka wzbogacona jest o:
        - live_zuzyte: zużycie z licznika MQTT (counter_current - licznik_start)
        - szacowane_pozostalo: stan_poczatkowy - live_zuzyte
        """
        conn = external_conn if external_conn is not None else get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT ap.id AS link_id, ap.plan_id, ap.opakowanie_id,
                       ap.stan_poczatkowy, ap.stan_koncowy, ap.is_active,
                       ap.licznik_start,
                       o.nazwa, o.stan_magazynowy AS stan_na_maszynie,
                       o.lokalizacja, o.nr_palety,
                       (SELECT mor.kod_rolki FROM magazyn_opakowania_rolki mor WHERE mor.lp01_opakowanie_id=o.id ORDER BY mor.id DESC LIMIT 1) AS kod_rolki,
                       COALESCE(
                           (SELECT mar.komentarz FROM magazyn_agro_ruch mar WHERE mar.surowiec_id=o.id AND mar.typ_ruchu='POBRANIE_NA_MASZYNE' ORDER BY mar.id DESC LIMIT 1),
                           (SELECT mr.komentarz FROM magazyn_ruch mr WHERE mr.surowiec_id=o.id AND mr.typ_ruchu='POBRANIE_NA_MASZYNE' ORDER BY mr.id DESC LIMIT 1)
                       ) AS source_metadata,
                       (SELECT r.autor_login FROM agro_workowanie_rozliczenie r WHERE r.link_id=ap.id AND r.typ_zdarzenia='WSADZENIE' ORDER BY r.id LIMIT 1) AS assigned_by,
                       ap.created_at
                FROM agro_plan_opakowania ap
                JOIN magazyn_opakowania o ON ap.opakowanie_id = o.id
                WHERE ap.plan_id = %s AND ap.is_active = TRUE
                ORDER BY ap.created_at ASC
                """,
                (plan_id,)
            )
            rows = cursor.fetchall() or []

            from app.services.mqtt_service import get_latest_data
            from app.services.folio.counter_snapshot import require_global_counter
            latest = get_latest_data()
            try:
                current_counter = require_global_counter(latest)
                telemetry_fresh = True
            except ValueError:
                current_counter = None
                telemetry_fresh = False

            result = []
            for r in rows:
                stan_poczatkowy = float(r.get('stan_poczatkowy') or 0)
                is_prepared = r.get('licznik_start') is None
                licznik_start = int(r.get('licznik_start') or 0)
                try:
                    source_meta = json.loads(r.get('source_metadata') or '{}')
                    if not isinstance(source_meta,dict):
                        source_meta = {}
                except (ValueError, TypeError):
                    source_meta = {}

                # Zużycie z licznika MQTT
                live_zuzyte = 0
                if not is_prepared and current_counter is not None and current_counter >= licznik_start >= 0:
                    live_zuzyte = current_counter - licznik_start

                szacowane_pozostalo = max(stan_poczatkowy - live_zuzyte, 0)

                result.append({
                    'is_prepared': is_prepared,
                    'telemetry_available': telemetry_fresh and current_counter is not None and current_counter >= licznik_start,
                    'kod_rolki': r.get('kod_rolki') or '',
                    'roll_sscc': r.get('nr_palety') or '',
                    'source_sscc': source_meta.get('source_sscc', ''),
                    'assigned_by': r.get('assigned_by') or '',
                    'assigned_at': str(r.get('created_at') or ''),
                    'link_id': r['link_id'],
                    'plan_id': r['plan_id'],
                    'opakowanie_id': r['opakowanie_id'],
                    'nazwa': r.get('nazwa') or '',
                    'lokalizacja': r.get('lokalizacja') or '',
                    'stan_poczatkowy': stan_poczatkowy,
                    'licznik_start': licznik_start,
                    'current_counter': current_counter,
                    'live_zuzyte': live_zuzyte,
                    'counter_excess': max(live_zuzyte - stan_poczatkowy, 0),
                    'reserved_szt': min(live_zuzyte, stan_poczatkowy) if telemetry_fresh and current_counter >= licznik_start and not is_prepared else 0,
                    'available_remaining_szt': szacowane_pozostalo if is_prepared or (telemetry_fresh and current_counter >= licznik_start) else None,
                    'szacowane_pozostalo': szacowane_pozostalo,
                })
            return result
        finally:
            cursor.close()
            if external_conn is None:
                conn.close()

    @staticmethod
    def get_plan_folio_history(plan_id: int) -> list[dict]:
        """Zwraca historię wszystkich zdarzeń rolek dla zlecenia."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT r.id, r.typ_zdarzenia, r.opakowanie_nazwa,
                       r.stan_przed, r.zuzyte_worki, r.stan_po,
                       r.straty_worki, r.pozostalo_na_rolce,
                       r.lokalizacja_zwrotu, r.licznik_start, r.licznik_stop,
                       r.link_id, r.autor_login, r.created_at,
                       (
                           EXISTS(SELECT 1 FROM magazyn_agro_ruch mar WHERE mar.surowiec_id=r.opakowanie_id AND mar.typ_ruchu='POBRANIE_NA_MASZYNE' AND LOCATE('source_sscc',mar.komentarz)>0)
                           OR EXISTS(SELECT 1 FROM magazyn_ruch mr WHERE mr.surowiec_id=r.opakowanie_id AND mr.typ_ruchu='POBRANIE_NA_MASZYNE' AND LOCATE('source_sscc',mr.komentarz)>0)
                       ) AS individual_roll
                FROM agro_workowanie_rozliczenie r
                WHERE r.plan_id = %s
                ORDER BY r.created_at ASC
                """,
                (plan_id,)
            )
            rows = cursor.fetchall() or []
            cursor.execute("SELECT komentarz,autor_login,autor_data FROM magazyn_agro_ruch "
                           "WHERE plan_id=%s AND typ_ruchu='WYJASNIENIE_FOLII' ORDER BY id",(plan_id,))
            notes = cursor.fetchall() or []
            indexed = {row['id']:row for row in rows}
            for note in notes:
                try:
                    data = json.loads(note.get('komentarz') or '{}')
                    target = indexed.get(int(data.get('settlement_id')))
                    if target is not None:
                        target.setdefault('explanations',[]).append({
                            'reason':data.get('reason',''),'author':note.get('autor_login'),
                            'created_at':str(note.get('autor_data') or '')})
                except (ValueError, TypeError, AttributeError):
                    continue
            return rows
        finally:
            conn.close()

    @staticmethod
    def get_plan_folio_summary(plan_id: int) -> dict:
        """
        Zwraca podsumowanie rozliczenia folii dla zlecenia:
        suma pobranych, zużytych (licznik), strat, pozostałych.
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN typ_zdarzenia IN ('WSADZENIE','KOREKTA_ILOSCI') THEN stan_przed ELSE 0 END), 0) AS suma_pobranych,
                    COALESCE(SUM(CASE WHEN typ_zdarzenia='ZAMKNIECIE' THEN zuzyte_worki ELSE 0 END), 0) AS suma_zuzyto,
                    COALESCE(SUM(straty_worki), 0) AS suma_strat,
                    COALESCE(SUM(pozostalo_na_rolce), 0) AS suma_pozostalo
                FROM agro_workowanie_rozliczenie
                WHERE plan_id = %s
                """,
                (plan_id,)
            )
            row = cursor.fetchone() or {}
            return {
                'suma_pobranych': float(row.get('suma_pobranych') or 0),
                'suma_zuzyto': float(row.get('suma_zuzyto') or 0),
                'suma_strat': float(row.get('suma_strat') or 0),
                'suma_pozostalo': float(row.get('suma_pozostalo') or 0),
            }
        finally:
            conn.close()

    @staticmethod
    def close_roll(link_id: int, pozostalo_szt: float, user_login: str, custom_licznik_start=None, custom_licznik_stop=None, *, external_conn=None, label_jobs=None, counter_error_reason=None, reconcile_empty=False) -> tuple[bool, str]:
        """
        Zamyka aktywną rolkę folii.
        - Zapisuje stan końcowy w `agro_plan_opakowania`.
        - Przywraca do magazynu `pozostalo_szt` (status: DO_ZWROTU).
        - Zapisuje log w `agro_workowanie_rozliczenie` jako 'ZAMKNIECIE'.
        - Zapisuje ruch magazynowy 'ZWROT_Z_PRODUKCJI'.
        """
        if external_conn is not None and label_jobs is None:
            raise ValueError('External roll closure requires deferred label jobs')
        conn = external_conn if external_conn is not None else get_db_connection()
        pending_labels = label_jobs if label_jobs is not None else []
        cursor = conn.cursor(dictionary=True)
        try:
            # 1. Pobierz dane podpięcia i rolki
            cursor.execute(
                """
                SELECT ap.plan_id, ap.opakowanie_id, ap.stan_poczatkowy, ap.licznik_start,
                       o.nazwa AS opak_nazwa, o.stan_magazynowy AS stan_na_maszynie,
                       o.nr_palety AS opak_sscc
                FROM agro_plan_opakowania ap
                JOIN magazyn_opakowania o ON ap.opakowanie_id = o.id
                WHERE ap.id = %s AND ap.is_active = TRUE FOR UPDATE
                """,
                (link_id,)
            )
            link = cursor.fetchone()
            if not link:
                return False, 'Nie znaleziono aktywnego podpięcia rolki (link_id=%s).' % link_id

            plan_id = link['plan_id']
            opakowanie_id = link['opakowanie_id']
            opak_nazwa = link.get('opak_nazwa') or ''
            stan_poczatkowy = float(link.get('stan_poczatkowy') or 0)
            if not math.isfinite(stan_poczatkowy) or stan_poczatkowy <= 0:
                raise ValueError('Nieprawidłowa ilość początkowa rolki. Wymagana weryfikacja historii.')
            actual_stock = link.get('stan_na_maszynie')
            if actual_stock is not None and float(actual_stock) != stan_poczatkowy:
                raise ValueError('Stan rolki zmienił się poza rozliczeniem. Najpierw wyjaśnij rozbieżność magazynową.')
            
            is_prepared = link.get('licznik_start') is None
            licznik_start = int(link.get('licznik_start') or 0)
            if custom_licznik_start is not None:
                if custom_licznik_start != licznik_start:
                    raise ValueError('Nie można zmienić początku licznika przy zamykaniu rolki.')
                
            pozostalo_szt = float(pozostalo_szt)
            if not math.isfinite(pozostalo_szt) or not pozostalo_szt.is_integer() or not 0 <= pozostalo_szt <= stan_poczatkowy:
                raise ValueError('Pozostała ilość musi być między 0 a ilością pobraną na rolkę.')

            if is_prepared and pozostalo_szt != stan_poczatkowy:
                raise ValueError('Przygotowana rolka nie była używana: zwróć całą pobraną ilość.')

            # 2. Pobierz aktualny licznik MQTT (stop)
            if is_prepared:
                licznik_start = licznik_stop = 0
            elif custom_licznik_stop is not None:
                if custom_licznik_stop < 0 or custom_licznik_stop > _get_mqtt_counter():
                    raise ValueError('Stan licznika wymiany wykracza poza bieżący licznik.')
                licznik_stop = custom_licznik_stop
            else:
                licznik_stop = _get_mqtt_counter()


            # 3. Wylicz zużycie z licznika i straty
            zuzyte_licznik = 0
            if not is_prepared and licznik_stop >= 0 and licznik_start >= 0 and licznik_stop >= licznik_start:
                zuzyte_licznik = licznik_stop - licznik_start

            quantity_correction = 0
            declared_amount = stan_poczatkowy
            if reconcile_empty:
                if is_prepared or pozostalo_szt != 0 or counter_error_reason:
                    raise ValueError('Korekta ilości wymaga potwierdzenia pustej używanej rolki przy wymianie.')
                if licznik_stop <= licznik_start:
                    raise ValueError('Brak zużycia z licznika. Sprawdź punkt wymiany rolki.')
                quantity_correction = zuzyte_licznik - declared_amount
                stan_poczatkowy = float(zuzyte_licznik)
                if quantity_correction:
                    cursor.execute(
                        "INSERT INTO magazyn_agro_ruch "
                        "(surowiec_id,lokalizacja,typ_ruchu,ilosc,ilosc_po,status,autor_login,autor_data,plan_id,komentarz) "
                        "VALUES (%s,'LP01','KOREKTA',%s,%s,'POTWIERDZONE',%s,NOW(),%s,%s)",
                        (opakowanie_id, quantity_correction, stan_poczatkowy, user_login, plan_id,
                         json.dumps({'event':'KOREKTA_ILOSCI_ROLKI','link_id':link_id,
                             'declared_szt':declared_amount,'actual_szt':zuzyte_licznik,
                             'difference_szt':quantity_correction,'counter_start':licznik_start,
                             'counter_stop':licznik_stop,'reason':'Operator potwierdził pustą rolkę przy założeniu następnej'},ensure_ascii=False)))
                    cursor.execute('UPDATE magazyn_opakowania SET stan_magazynowy=%s WHERE id=%s',
                                   (stan_poczatkowy,opakowanie_id))

            # Fizyczne zużycie folii (ile faktycznie zniknęło z rolki)
            fizycznie_zuzyto = stan_poczatkowy - pozostalo_szt
            if not is_prepared:
                if licznik_stop < licznik_start:
                    raise ValueError('Licznik cofnął się. Wyjaśnij reset licznika przed rozliczeniem rolki.')
                if zuzyte_licznik > fizycznie_zuzyto and not counter_error_reason:
                    raise ValueError(
                        f'Rozbieżność: licznik wskazuje {zuzyte_licznik:.0f} worków, '
                        f'a fizyczne zużycie rolki wynosi {fizycznie_zuzyto:.0f} szt. '
                        'Zarejestruj spóźnioną wymianę z rzeczywistym licznikiem wymiany '
                        'lub wyjaśnij ilość rolki/licznik. Nie można zamknąć rolki z tą rozbieżnością.'
                    )
                if counter_error_reason:
                    reason = str(counter_error_reason).strip()
                    if len(reason) < 10 or len(reason) > 500:
                        raise ValueError('Uzasadnienie błędu licznika musi mieć od 10 do 500 znaków.')
                    cursor.execute(
                        "INSERT INTO magazyn_agro_ruch "
                        "(surowiec_id,lokalizacja,typ_ruchu,ilosc,status,autor_login,autor_data,plan_id,komentarz) "
                        "VALUES (%s,'LP01','KOREKTA',0,'POTWIERDZONE',%s,NOW(),%s,%s)",
                        (opakowanie_id, user_login, plan_id,
                         f'Potwierdzony błąd licznika; rolka link={link_id}; start={licznik_start}; '
                         f'stop={licznik_stop}; licznik={zuzyte_licznik}; fizyczne zużycie={fizycznie_zuzyto}; '
                         f'różnica={zuzyte_licznik-fizycznie_zuzyto}; powód: {reason}'),
                    )
            
            # Straty = to co fizycznie zniknęło z rolki MINUS to co faktycznie maszyna wybiła na liczniku
            straty = max(fizycznie_zuzyto - zuzyte_licznik, 0)

            # 4. Pobierz metadane zlecenia
            cursor.execute("SELECT data_planu, produkt FROM plan_produkcji_agro WHERE id = %s", (plan_id,))
            p_meta = cursor.fetchone() or {'data_planu': None, 'produkt': ''}

            if quantity_correction:
                cursor.execute(
                    "INSERT INTO agro_workowanie_rozliczenie "
                    "(plan_id,data_planu,produkt,opakowanie_id,opakowanie_nazwa,stan_przed,stan_po,"
                    "zuzyte_worki,straty_worki,pozostalo_na_rolce,licznik_start,licznik_stop,typ_zdarzenia,link_id,autor_login) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,0,0,0,%s,%s,'KOREKTA_ILOSCI',%s,%s)",
                    (plan_id,p_meta['data_planu'],p_meta['produkt'],opakowanie_id,opak_nazwa,
                     quantity_correction,stan_poczatkowy,licznik_start,licznik_stop,link_id,user_login))

            # 5. Close active roll link
            cursor.execute(
                "UPDATE agro_plan_opakowania SET stan_koncowy = %s, is_active = FALSE WHERE id = %s",
                (pozostalo_szt, link_id)
            )

            # 6. Keep remainder on LP01 (or mark ZUŻYTE when 0)
            initial_sscc = str(link.get('opak_sscc') or '').strip()
            if pozostalo_szt > 0:
                cursor.execute(
                    "UPDATE magazyn_opakowania SET stan_magazynowy = %s, lokalizacja = 'LP01', updated_at = NOW() WHERE id = %s",
                    (pozostalo_szt, opakowanie_id)
                )
            else:
                cursor.execute(
                    "UPDATE magazyn_opakowania SET stan_magazynowy = 0, lokalizacja = 'ZUŻYTE', updated_at = NOW() WHERE id = %s",
                    (opakowanie_id,)
                )

            # 8. Write unified movement and pallet history records
            FolioLedgerWriter.record_foil_closure(
                cursor,
                FoilClosureEvent(
                    opakowanie_id=int(opakowanie_id),
                    opak_nazwa=opak_nazwa,
                    nr_palety=initial_sscc,
                    plan_id=int(plan_id),
                    stan_poczatkowy=stan_poczatkowy,
                    pozostalo_szt=pozostalo_szt,
                    user_login=user_login,
                ),
            )

            # 9. Wpis do agro_workowanie_rozliczenie z typem ZAMKNIECIE
            cursor.execute(
                """
                INSERT INTO agro_workowanie_rozliczenie (
                    plan_id, data_planu, produkt, opakowanie_id, opakowanie_nazwa,
                    stan_przed, zuzyte_worki, stan_po,
                    straty_worki, pozostalo_na_rolce, lokalizacja_zwrotu,
                    licznik_start, licznik_stop,
                    typ_zdarzenia, link_id, autor_login
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ZAMKNIECIE', %s, %s)
                """,
                (
                    plan_id, p_meta['data_planu'], p_meta['produkt'],
                    opakowanie_id, opak_nazwa,
                    stan_poczatkowy, fizycznie_zuzyto, pozostalo_szt,
                    straty, pozostalo_szt, 'LP01' if pozostalo_szt > 0 else 'ZUŻYTE',
                    licznik_start, licznik_stop,
                    link_id, user_login,
                )
            )

            # --- AUTO DRUKOWANIE ETYKIETY ZEBRA (ZAMKNIĘCIE ROLKI) ---
            if pozostalo_szt > 0:
                try:
                    # Szukamy domyślnej drukarki (Zebra)
                    cursor.execute("SELECT ip, nazwa FROM drukarki WHERE aktywna = 1 AND nazwa LIKE %s LIMIT 1", ('%Zebra%',))
                    printer = cursor.fetchone()
                    if not printer:
                        # Fallback do jakiejkolwiek aktywnej drukarki etykiet
                        cursor.execute("SELECT ip, nazwa FROM drukarki WHERE aktywna = 1 LIMIT 1")
                        printer = cursor.fetchone()

                    cursor.execute(
                        "SELECT nr_palety, nr_partii, data_produkcji, data_przydatnosci FROM magazyn_opakowania WHERE id = %s",
                        (opakowanie_id,),
                    )
                    rolka_dane = cursor.fetchone() or {}
                    from app.utils.pallet_id import is_valid_pallet_id, generate_pallet_id
                    sscc = str(rolka_dane.get('nr_palety') or initial_sscc).strip()
                    if not sscc or not is_valid_pallet_id(sscc):
                        sscc = generate_pallet_id('AGRO', 'opakowanie')
                        cursor.execute("UPDATE magazyn_opakowania SET nr_palety = %s WHERE id = %s", (sscc, opakowanie_id))

                    dp = rolka_dane.get('data_produkcji')
                    dp_str = dp.strftime('%Y-%m-%d') if hasattr(dp, 'strftime') else (str(dp) if dp else datetime.now().strftime('%Y-%m-%d'))
                    dz = rolka_dane.get('data_przydatnosci')
                    dz_str = dz.strftime('%Y-%m-%d') if hasattr(dz, 'strftime') else (str(dz) if dz else '---')

                    label_data = {
                        "id": opakowanie_id,
                        "nr_palety": sscc,
                        "sscc": sscc,
                        "nazwa": opak_nazwa,
                        "partia": rolka_dane.get('nr_partii') or '---',
                        "data": dp_str,
                        "termin": dz_str,
                        "ilosc": float(pozostalo_szt),
                        "linia": "AGRO",
                        "lokalizacja": "LP01"
                    }

                    target_ip = printer['ip'] if printer else None
                    target_name = printer['nazwa'] if printer else None

                    pending_labels.append((label_data, target_ip, target_name))
                except Exception as print_ex:
                    print(f"[FolioService] Błąd automatycznego druku po zamknięciu rolki: {print_ex}")


            if external_conn is None:
                conn.commit()
                FolioService.print_closed_roll_labels(pending_labels)
            return True, None
        except Exception as e:
            try:
                if external_conn is None:
                    conn.rollback()
            except Exception:
                pass
            return False, str(e)
        finally:
            cursor.close()
            if external_conn is None:
                conn.close()

    @staticmethod
    def print_closed_roll_labels(label_jobs):
        """Send labels only after the transaction owning the roll closure committed."""
        for label_data, target_ip, target_name in label_jobs:
            try:
                from app.services.print_server import get_printer
                get_printer().print_pallet_label(
                    label_data, override_ip=target_ip, override_name=target_name, copies=2)
            except Exception as error:
                print(f'[FolioService] Closed roll label failed: {error}')

    @staticmethod
    def get_live_status(plan_id: int) -> dict:
        """
        Zwraca live status dla widoku AJAX:
        aktywne rolki + aktualny licznik MQTT.
        """
        rolls = FolioService.get_active_rolls(plan_id)
        if rolls:
            current_counter = rolls[0]['current_counter']
        else:
            try:
                current_counter = _get_mqtt_counter()
            except ValueError:
                current_counter = None
        return {
            'current_counter': current_counter,
            'active_rolls': rolls,
        }

    @staticmethod
    def add_settlement_explanation(settlement_id, user, reason):
        reason = str(reason or '').strip()
        if not 10 <= len(reason) <= 1000:
            return False, 'Wyjaśnienie musi mieć od 10 do 1000 znaków.'
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            cur.execute('SELECT id,plan_id,opakowanie_id FROM agro_workowanie_rozliczenie WHERE id=%s FOR UPDATE',(settlement_id,))
            record = cur.fetchone()
            if not record:
                return False, 'Nie znaleziono rozliczenia do wyjaśnienia.'
            cur.execute(
                "INSERT INTO magazyn_agro_ruch "
                "(surowiec_id,lokalizacja,typ_ruchu,ilosc,status,autor_login,autor_data,plan_id,komentarz) "
                "VALUES (%s,'LP01','WYJASNIENIE_FOLII',0,'POTWIERDZONE',%s,NOW(),%s,%s)",
                (record['opakowanie_id'],user,record['plan_id'],json.dumps({
                    'settlement_id':int(record['id']),'reason':reason},ensure_ascii=False)),
            )
            conn.commit()
            return True, 'Dopisano wyjaśnienie. Oryginalne rozliczenie i ilości pozostają zachowane.'
        except Exception as exc:
            conn.rollback()
            return False,str(exc)
        finally:
            conn.close()

    @staticmethod
    def undo_close_roll(rozliczenie_id: int, user_login: str) -> tuple[bool, str | None]:
        return False, 'Historia zamknięcia jest nieusuwalna. Dodaj wyjaśnienie do rozliczenia; pozostałość pobierz jako kolejną rolkę.'

    @staticmethod
    def edit_active_roll(link_id: int, new_amount: float, user_login: str) -> tuple[bool, str | None]:
        return False, 'Nie można nadpisywać ilości historycznego pobrania. Rozlicz rolkę i zapisz wyjaśnienie; stan fizyczny uzgodnij korektą magazynową.'
