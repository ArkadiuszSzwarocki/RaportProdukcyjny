"""Individual film withdrawals; NULL start counter means prepared, not consuming.

Each withdrawal owns a separate packaging row. Source pallet identity is preserved
in the warehouse ledger; nested roll storage must support InnoDB transactions.
"""
import math
import unicodedata
import hashlib
import json
from app.core.database import get_db_connection
from app.repositories.packaging_subroll_repository import PackagingSubrollRepository
from app.dto.folio_events import FoilRollTarget, FoilSourceSnapshot, FoilWithdrawalEvent
from app.services.folio.folio_ledger_writer import FolioLedgerWriter
from app.services.folio.folio_queries import FolioQueries
from app.services.folio.machine_guard import acquire_machine,release_machine,require_single_consuming_order


def _film_name(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).casefold().split())


class FolioAssignmentService:
    @staticmethod
    def plans(source_id=None):
        conn = get_db_connection()
        try:
            cur = conn.cursor(dictionary=True)
            source_name = None
            if source_id is not None:
                cur.execute("SELECT nazwa FROM magazyn_opakowania WHERE id=%s", (int(source_id),))
                source = cur.fetchone()
                if not source:
                    return []
                source_name = _film_name(source['nazwa'])
            cur.execute("""SELECT p.id, p.produkt, p.data_planu, p.status, o.nazwa AS wymagana_folia,
                (SELECT COUNT(*) FROM agro_plan_opakowania ap WHERE ap.plan_id=p.id AND ap.is_active=TRUE AND ap.licznik_start IS NOT NULL) AS used_rolls,
                (SELECT COUNT(*) FROM agro_plan_opakowania ap WHERE ap.plan_id=p.id AND ap.is_active=TRUE) AS total_rolls
                FROM plan_produkcji_agro p LEFT JOIN magazyn_opakowania o ON o.id=p.opakowanie_id
                WHERE p.sekcja='Workowanie' AND p.status IN ('zaplanowane','w toku','zawieszone')
                AND COALESCE(p.is_deleted,0)=0
                AND (p.status <> 'zaplanowane' OR p.data_planu BETWEEN CURRENT_DATE - INTERVAL 6 DAY AND CURRENT_DATE)
                ORDER BY FIELD(p.status,'w toku','zawieszone','zaplanowane'),p.data_planu,p.id""")
            plans = cur.fetchall()
            if source_name is not None:
                plans = [plan for plan in plans if plan.get('wymagana_folia') and _film_name(plan['wymagana_folia']) == source_name]
            for plan in plans:
                plan['data_planu'] = str(plan.get('data_planu') or '')
            return plans
        finally:
            conn.close()

    @staticmethod
    def assign(source_id, plan_id, amount, user, role='prepared', request_key=None, previous_remaining=None,
               *, subroll_id=None, assignment_result=None, replacement_at=None, replacement_reason=None, recovery_reason=None,
               confirmed_szt=None, confirmed_kg=None, confirm_note=''):
        recovering = role == 'recover_first'
        if role not in ('auto', 'active', 'prepared', 'replace', 'recover_first'):
            return False, 'Nieprawidłowe przeznaczenie rolki.'
        try:
            amount = float(amount)
            source_id, plan_id = int(source_id), int(plan_id)
            if not math.isfinite(amount) or amount <= 0 or not amount.is_integer():
                raise ValueError()
        except (ValueError, TypeError, OverflowError):
            return False, 'Podaj dodatnią, całkowitą liczbę sztuk na rolce.'
        if request_key:
            import uuid
            try:
                request_key = str(uuid.UUID(str(request_key)))
            except ValueError:
                return False, 'Nieprawidłowy identyfikator pobrania.'
        request_signature = hashlib.sha256(json.dumps({
            'source':source_id,'plan':plan_id,'amount':amount,'role':role,'subroll':subroll_id,
            'previous_remaining':str(previous_remaining or 0),
            'replacement_at':str(replacement_at) if replacement_at is not None else None,
            'replacement_reason':str(replacement_reason or '').strip(),
            'recovery_reason':str(recovery_reason or '').strip(),
        },sort_keys=True).encode('utf-8')).hexdigest()
        conn = get_db_connection()
        labels = []
        replacing = role == 'replace'
        machine_acquired=False
        try:
            acquire_machine(conn)
            machine_acquired=True
            cur = conn.cursor(dictionary=True)
            PackagingSubrollRepository.require_transactional_storage(cur)
            # Lock the order before slots/source: concurrent requests cannot overfill it.
            cur.execute(
                "SELECT id, produkt, data_planu, status, opakowanie_id, start_machine_counter "
                "FROM plan_produkcji_agro "
                "WHERE id=%s AND sekcja='Workowanie' AND COALESCE(is_deleted,0)=0 FOR UPDATE",
                (plan_id,),
            )
            plan = cur.fetchone()
            if not plan or plan['status'] not in ('zaplanowane','w toku','zawieszone','wstrzymane'):
                raise ValueError('Wybierz niezakończone zlecenie Workowania AGRO.')
            previous_request = FolioLedgerWriter.find_request(cur, request_key) if request_key else None
            if previous_request:
                if previous_request['metadata'].get('request_signature') != request_signature:
                    raise ValueError('Identyfikator pobrania był użyty dla innych danych. Odśwież formularz i sprawdź poprzednią operację.')
                if subroll_id is not None:
                    previous = PackagingSubrollRepository.find_by_id(cur, int(subroll_id), for_update=True)
                    if (not previous or previous.get('status') != 'WYDANA_LP01'
                            or int(previous.get('lp01_opakowanie_id') or 0) != int(previous_request['surowiec_id'])):
                        raise ValueError('Identyfikator pobrania nie odpowiada tej rolce.')
                    if assignment_result is not None:
                        assignment_result['lp01_id'] = int(previous['lp01_opakowanie_id'])
                elif assignment_result is not None:
                    assignment_result['lp01_id'] = int(previous_request['surowiec_id'])
                conn.rollback()
                return True, 'To pobranie zostało już zapisane.'
            cur.execute("SELECT id,licznik_start FROM agro_plan_opakowania WHERE plan_id=%s AND is_active=TRUE FOR UPDATE", (plan_id,))
            slots = cur.fetchall()
            used = [row for row in slots if row['licznik_start'] is not None]
            if recovering:
                if plan['status'] != 'w toku' or used or plan.get('start_machine_counter') is None:
                    raise ValueError('Odtworzenie pierwszej rolki wymaga zlecenia w toku z zapisanym początkiem i bez używanej rolki.')
                if len(str(recovery_reason or '').strip()) < 10:
                    raise ValueError('Podaj powód pominięcia pierwszego skanu (minimum 10 znaków).')
                cur.execute('SELECT COUNT(*) AS cnt FROM agro_plan_opakowania WHERE plan_id=%s AND licznik_start IS NOT NULL', (plan_id,))
                if int((cur.fetchone() or {}).get('cnt') or 0):
                    raise ValueError('Pierwsza rolka była już zarejestrowana. Użyj wymiany zamiast ponownego odtwarzania.')
                from app.services.folio.counter_snapshot import require_global_counter
                from app.services.mqtt_service import get_latest_data
                require_global_counter(get_latest_data())
                role = 'active'
            if replacing and (plan['status'] != 'w toku' or len(used) != 1):
                raise ValueError('Zmiana rolki wymaga zlecenia w toku z jedną używaną rolką.')
            if replacing:
                try:
                    previous_remaining = float(previous_remaining)
                    if not math.isfinite(previous_remaining) or previous_remaining < 0 or not previous_remaining.is_integer():
                        raise ValueError()
                except (ValueError, TypeError, OverflowError):
                    raise ValueError('Wpisz pozostałość na poprzedniej rolce (szt.), również gdy wynosi 0.')
            if len(slots) - int(replacing) >= 2:
                raise ValueError('Zlecenie ma już dwie rolki. Najpierw rozlicz lub zwróć jedną z nich.')
            has_active = bool(used)
            if role == 'auto':
                role = 'active' if plan['status']=='w toku' and not has_active else 'prepared'
            if role == 'active' and (has_active or plan['status']!='w toku'):
                raise ValueError('Używana rolka wymaga zlecenia w toku bez innej używanej rolki. Wybierz przygotowanie do wymiany.')
            if role == 'active' or replacing:
                require_single_consuming_order(cur,plan_id)
            cur.execute("SELECT * FROM magazyn_opakowania WHERE id=%s FOR UPDATE", (source_id,))
            source = cur.fetchone()
            if not source or source.get('is_blocked') or amount > float(source['stan_magazynowy'] or 0):
                raise ValueError('Brak wystarczającego, niezablokowanego zapasu na wskazanej palecie.')
            if subroll_id is not None:
                subroll = PackagingSubrollRepository.find_by_id(cur, int(subroll_id), for_update=True)
                if (not subroll or subroll.get('status') != 'NA_PALECIE'
                        or int(subroll['parent_opakowanie_id']) != source_id
                        or int(subroll['ilosc_szt']) != amount):
                    raise ValueError('Wybrana podrolka nie znajduje się już na palecie lub zmieniła ilość.')
            from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
            if PalletLockManager.has_protected_block(cur, source.get('nr_palety')):
                raise ValueError('Paleta ma blokadę LAB, ręczną lub rezerwację do innej operacji.')
            if subroll_id is None:
                reserved = sum(int(row.get('ilosc_szt') or 0) for row in
                               PackagingSubrollRepository.list_active_by_parent(cur, source_id, for_update=True))
                if amount > float(source['stan_magazynowy'] or 0) - reserved:
                    raise ValueError('Ta ilość obejmuje rolki z kodem ROL. Wybierz lub zeskanuj konkretną rolkę.')
            cur.execute("SELECT id FROM agro_plan_opakowania WHERE opakowanie_id=%s AND is_active=TRUE LIMIT 1", (source_id,))
            if cur.fetchone():
                raise ValueError('Ta rolka jest już przypisana do zlecenia. Zeskanuj paletę źródłową.')
            if not plan.get('opakowanie_id'):
                raise ValueError('To zlecenie nie ma przypisanej folii w planowaniu.')
            if plan.get('opakowanie_id'):
                cur.execute("SELECT nazwa FROM magazyn_opakowania WHERE id=%s", (plan['opakowanie_id'],))
                required = cur.fetchone()
                if not required or _film_name(required['nazwa']) != _film_name(source['nazwa']):
                    raise ValueError('Ta folia nie odpowiada folii wymaganej przez wybrane zlecenie.')
            from app.utils.pallet_id import generate_pallet_id
            from app.services.folio_service import _get_mqtt_counter
            swap_counter = None
            if replacing:
                from app.services.folio_service import FolioService
                from app.services.folio.roll_replacement import replacement_counter
                registration_counter = _get_mqtt_counter()
                swap_counter = replacement_counter(registration_counter, replacement_at,
                    replacement_reason, amount=amount)
                ok, error = FolioService.close_roll(used[0]['id'], previous_remaining, user,
                    custom_licznik_stop=swap_counter, external_conn=conn, label_jobs=labels,
                    reconcile_empty=previous_remaining is not None and float(previous_remaining)==0)
                if not ok:
                    raise ValueError(error)
                role = 'active'
            source_qty_before = float(source['stan_magazynowy'] or 0)
            remaining = source_qty_before - amount
            source_loc = str(source.get('lokalizacja') or '').strip()
            if source_loc.upper() in ('ZUŻYTE','ZUZYTE','ARCHIWUM'):
                raise ValueError('Nie można pobrać folii z pozycji zużytej lub archiwalnej.')
            source_sscc = str(source.get('nr_palety') or '').strip()
            prior_origin = {}
            if source_loc.upper() in ('LP01', 'MASZYNA'):
                from app.services.folio.roll_origin import find_roll_origin
                prior_origin = find_roll_origin(cur, source_id)
                if not prior_origin and remaining > 0:
                    raise ValueError('Ta resztka na LP01 nie ma potwierdzonej palety-matki. Przypisz całą resztkę bez dzielenia; system nie utworzy zastępczej matki.')
            if not source_sscc:
                source_sscc = generate_pallet_id('AGRO', 'opakowanie')
                cur.execute("UPDATE magazyn_opakowania SET nr_palety=%s WHERE id=%s", (source_sscc, source_id))

            reused_lp01_roll = (
                source_loc.upper() in ('LP01', 'MASZYNA')
                and abs(remaining) < 1e-6
            )
            if reused_lp01_roll:
                prior_meta = prior_origin
                origin_sscc = str(prior_meta.get('source_sscc') or source_sscc)
                origin_id = int(prior_meta.get('source_id') or source_id)
                cur.execute(
                    "UPDATE magazyn_opakowania SET stan_magazynowy=%s, lokalizacja='LP01', updated_at=NOW() WHERE id=%s",
                    (amount, source_id),
                )
                roll_id = source_id
                roll_sscc = source_sscc
            else:
                origin_sscc = str(prior_origin.get('source_sscc') or source_sscc)
                origin_id = int(prior_origin.get('source_id') or source_id)
                if remaining <= 0:
                    cur.execute(
                        "UPDATE magazyn_opakowania SET stan_magazynowy=%s, updated_at=NOW() WHERE id=%s",
                        (0.0, source_id),
                    )
                else:
                    cur.execute(
                        "UPDATE magazyn_opakowania SET stan_magazynowy=%s,updated_at=NOW() WHERE id=%s",
                        (remaining, source_id),
                    )
                roll_sscc = None
                if subroll_id is not None:
                    sub_row = PackagingSubrollRepository.find_by_id(cur, int(subroll_id))
                    if sub_row and sub_row.get('kod_rolki'):
                        roll_sscc = str(sub_row['kod_rolki']).strip()
                if not roll_sscc:
                    roll_sscc = generate_pallet_id('AGRO', 'opakowanie')
                cur.execute(
                    """INSERT INTO magazyn_opakowania
                    (nazwa,stan_magazynowy,lokalizacja,nr_palety,nr_partii,data_produkcji,data_przydatnosci,typ_opakowania,linia)
                    VALUES (%s,%s,'LP01',%s,%s,%s,%s,%s,%s)""",
                    (
                        source['nazwa'],
                        amount,
                        roll_sscc,
                        source.get('nr_partii'),
                        source.get('data_produkcji'),
                        source.get('data_przydatnosci'),
                        source.get('typ_opakowania'),
                        'AGRO',
                    ),
                )
                roll_id = cur.lastrowid

            counter = None
            if swap_counter is not None:
                counter = swap_counter
            elif role == 'active':
                live_cnt = _get_mqtt_counter()
                order_start_cnt = plan.get('start_machine_counter')
                counter = (
                    FolioQueries.resolve_effective_start_counter(cur, plan_id, order_start_cnt, live_cnt)
                    if order_start_cnt is not None
                    else live_cnt
                )
            cur.execute(
                "INSERT INTO agro_plan_opakowania (plan_id,opakowanie_id,stan_poczatkowy,is_active,licznik_start) VALUES (%s,%s,%s,TRUE,%s)",
                (plan_id, roll_id, amount, counter),
            )
            link_id = cur.lastrowid
            if recovering:
                cur.execute(
                    "INSERT INTO magazyn_agro_ruch "
                    "(surowiec_id,lokalizacja,typ_ruchu,ilosc,status,autor_login,autor_data,plan_id,komentarz) "
                    "VALUES (%s,'LP01','KOREKTA',0,'POTWIERDZONE',%s,NOW(),%s,%s)",
                    (roll_id,user,plan_id,f'Odtworzenie pominiętej pierwszej rolki; link={link_id}; '
                     f'licznik od startu zlecenia={counter}; powód: {str(recovery_reason).strip()[:500]}'),
                )
            if replacing:
                from app.services.folio.roll_replacement import record_replacement
                record_replacement(cur, plan_id=plan_id, old_link=used[0]['id'], new_link=link_id,
                    current=registration_counter, boundary=swap_counter, user=user, reason=replacement_reason)
            FolioLedgerWriter.record_foil_withdrawal(
                cur,
                FoilWithdrawalEvent(
                    source=FoilSourceSnapshot(
                        source_id=source_id,
                        source_sscc=source_sscc,
                        source_name=source['nazwa'],
                        source_location=source_loc,
                        qty_before=source_qty_before,
                        qty_after=max(remaining, 0.0),
                    ),
                    roll=FoilRollTarget(
                        roll_id=roll_id,
                        roll_sscc=roll_sscc,
                        amount=amount,
                    ),
                    plan_id=plan_id,
                    link_id=link_id,
                    user_login=user,
                    request_key=request_key,
                    origin_source_id=origin_id,
                    origin_source_sscc=origin_sscc,
                    request_signature=request_signature,
                ),
            )
            cur.execute("""INSERT INTO agro_workowanie_rozliczenie
                (plan_id,data_planu,produkt,opakowanie_id,opakowanie_nazwa,stan_przed,zuzyte_worki,stan_po,autor_login,typ_zdarzenia,licznik_start,link_id)
                VALUES (%s,%s,%s,%s,%s,%s,0,%s,%s,'WSADZENIE',%s,%s)""",
                (plan_id,plan['data_planu'],plan['produkt'],roll_id,source['nazwa'],amount,amount,user,counter,link_id))
            if confirmed_szt is not None or confirmed_kg is not None:
                from app.services.folio.folio_validation_service import FoilValidationService
                FoilValidationService.record_mount_confirmation(
                    cur,
                    link_id=link_id,
                    plan_id=plan_id,
                    opakowanie_id=roll_id,
                    sscc=roll_sscc,
                    roll_name=source['nazwa'],
                    system_szt=int(amount),
                    confirmed_szt=confirmed_szt,
                    confirmed_kg=confirmed_kg,
                    user_login=user,
                    uwagi=confirm_note,
                )
            if subroll_id is not None:
                PackagingSubrollRepository.mark_dispatched_to_lp01(cur, int(subroll_id), int(roll_id))
            conn.commit()
            if assignment_result is not None:
                assignment_result['lp01_id'] = int(roll_id)
            if labels:
                from app.services.folio_service import FolioService
                FolioService.print_closed_roll_labels(labels)
            if replacing:
                return True, 'Poprzednia rolka została rozliczona i zamknięta. Nowa rolka jest używana.'
            return True, 'Rolka przypisana: '+('używana.' if role=='active' else 'przygotowana do wymiany.')
        except Exception as exc:
            conn.rollback()
            return False, str(exc)
        finally:
            try:
                if machine_acquired:
                    release_machine(conn)
            finally:
                conn.close()

    @staticmethod
    def activate(link_id, user, close_link_id=None, remaining=None, *, replacement_at=None, replacement_reason=None, expected_counter=None):
        from app.services.folio_service import FolioService, _get_mqtt_counter
        conn = get_db_connection()
        labels = []
        machine_acquired=False
        try:
            acquire_machine(conn)
            machine_acquired=True
            cur = conn.cursor(dictionary=True)
            cur.execute("SELECT plan_id FROM agro_plan_opakowania WHERE id=%s", (link_id,))
            target = cur.fetchone()
            if not target:
                raise ValueError('Nie znaleziono przygotowanej rolki.')
            cur.execute("SELECT status, start_machine_counter FROM plan_produkcji_agro WHERE id=%s FOR UPDATE", (target['plan_id'],))
            plan = cur.fetchone()
            if not plan or plan['status']!='w toku':
                raise ValueError('Rolkę można założyć dopiero, gdy zlecenie jest w toku.')
            require_single_consuming_order(cur,target['plan_id'])
            cur.execute("SELECT id, opakowanie_id, licznik_start, stan_poczatkowy FROM agro_plan_opakowania WHERE plan_id=%s AND is_active=TRUE FOR UPDATE", (target['plan_id'],))
            slots = cur.fetchall()
            prepared = next((row for row in slots if row['id']==int(link_id) and row['licznik_start'] is None),None)
            if not prepared:
                raise ValueError('Rolka nie jest przygotowana do wymiany.')
            active = [row for row in slots if row['licznik_start'] is not None]
            live_cnt = _get_mqtt_counter()
            if expected_counter is not None and live_cnt != expected_counter:
                raise ValueError('Licznik zmienił się podczas potwierdzania. Zeskanuj ponownie i sprawdź aktualne rozliczenie.')
            counter = None
            if active:
                if len(active)!=1 or not close_link_id or active[0]['id']!=int(close_link_id):
                    raise ValueError('Najpierw zamknij używaną rolkę, wpisując jej pozostałość.')
                from app.services.folio.roll_replacement import replacement_counter, record_replacement
                counter = replacement_counter(live_cnt, replacement_at, replacement_reason,
                    amount=prepared.get('stan_poczatkowy'))
                ok,error = FolioService.close_roll(int(close_link_id),remaining,user,
                    custom_licznik_stop=counter, external_conn=conn,label_jobs=labels,
                    reconcile_empty=remaining is not None and float(remaining)==0)
                if not ok:
                    raise ValueError(error)
            elif replacement_at is not None and str(replacement_at).strip():
                raise ValueError('Spóźniona wymiana wymaga wskazania poprzedniej używanej rolki.')
            order_start_cnt = plan.get('start_machine_counter')
            counter = counter if counter is not None else (
                FolioQueries.resolve_effective_start_counter(cur, target['plan_id'], order_start_cnt, live_cnt)
                if order_start_cnt is not None
                else live_cnt
            )
            cur.execute("UPDATE agro_plan_opakowania SET licznik_start=%s WHERE id=%s",(counter,link_id))
            cur.execute("UPDATE agro_workowanie_rozliczenie SET licznik_start=%s WHERE link_id=%s AND typ_zdarzenia='WSADZENIE'",(counter,link_id))
            if active:
                record_replacement(cur, plan_id=target['plan_id'], old_link=close_link_id, new_link=link_id,
                    current=live_cnt, boundary=counter, user=user, reason=replacement_reason)
            cur.execute(
                "INSERT INTO magazyn_agro_ruch (surowiec_id,lokalizacja,typ_ruchu,ilosc,status,autor_login,autor_data,plan_id,komentarz) "
                "SELECT opakowanie_id,'LP01','ZALOZENIE_ROLKI',0,'POTWIERDZONE',%s,NOW(),%s,%s FROM agro_plan_opakowania WHERE id=%s",
                (user, target['plan_id'], 'Założenie przygotowanej rolki do zlecenia #' + str(target['plan_id']), link_id),
            )
            conn.commit()
            FolioService.print_closed_roll_labels(labels)
            message = 'Przygotowana rolka jest teraz używana.'
            if active and remaining is not None and float(remaining) == 0:
                used = counter - int(active[0]['licznik_start'])
                declared = float(active[0].get('stan_poczatkowy') or 0)
                difference = used - declared
                message += (f' Poprzednia rolka: deklarowano {declared:g} szt., zużyto {used:g} szt., '
                            f'korekta {difference:+g} szt. (nie strata). Start nowej rolki: {counter}.')
            return True, message
        except Exception as exc:
            conn.rollback()
            return False, str(exc)
        finally:
            try:
                if machine_acquired:
                    release_machine(conn)
            finally:
                conn.close()
