from app.db import get_db_connection, get_table_name
from flask import g, has_request_context

class PalletStatusService:
    @staticmethod
    def toggle_block(pallet_id, pallet_type, worker_login, linia='PSD', sscc=None, reason=None):
        """Toggle lock/block status of a pallet, keeping warehouse and buffer tables in sync."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            p_type_norm = str(pallet_type or '').strip().lower()
            target_sscc = str(sscc).strip() if sscc else None
            
            # Find the pallet across tables to determine current status and nr_palety
            if 'surow' in p_type_norm:
                tables_to_check = [get_table_name('magazyn_surowce', linia)]
            elif 'opakow' in p_type_norm:
                tables_to_check = [get_table_name('magazyn_opakowania', linia)]
            elif 'dodat' in p_type_norm:
                tables_to_check = ['magazyn_dodatki']
            else:
                tables_to_check = ['magazyn_palety', 'palety_workowanie', 'palety_agro']

            found_row = None
            verified = getattr(g, 'warehouse_resource', None) if has_request_context() else None
            if verified:
                tables_to_check = [verified['table']]
                pallet_id = verified['id']
                target_sscc = verified['nr_palety']
            for tbl in tables_to_check:
                try:
                    cursor.execute(
                        f"SELECT id, is_blocked, nr_palety FROM {tbl} WHERE " +
                        ("nr_palety = %s" if target_sscc else "id = %s") + " FOR UPDATE",
                        (target_sscc or (pallet_id if str(pallet_id).isdigit() else -1),)
                    )
                    row = cursor.fetchone()
                    if row:
                        found_row = row
                        break
                except Exception as exc:
                    if getattr(exc, 'errno', None) not in (1146, 1054):
                        raise

            if not found_row and not verified:
                all_tables = [
                    'magazyn_palety', 'palety_workowanie', 'palety_agro',
                    'magazyn_surowce', 'magazyn_agro_surowce',
                    'magazyn_opakowania', 'magazyn_agro_opakowania',
                    'magazyn_dodatki',
                ]
                for tbl in all_tables:
                    try:
                        cursor.execute(
                            f"SELECT id, is_blocked, nr_palety FROM {tbl} WHERE " +
                            ("nr_palety = %s" if target_sscc else "id = %s") + " FOR UPDATE",
                            (target_sscc or (pallet_id if str(pallet_id).isdigit() else -1),)
                        )
                        row = cursor.fetchone()
                        if row:
                            found_row = row
                            break
                    except Exception as exc:
                        if getattr(exc, 'errno', None) not in (1146, 1054):
                            raise

            if not found_row:
                return False, "Paleta nie znaleziona."

            new_status = 0 if found_row.get('is_blocked') else 1
            nr_p = found_row.get('nr_palety') or target_sscc or str(pallet_id)

            action = 'BLOKADA' if new_status else 'ODBLOKOWANIE'
            comment = f"{action}: {reason}" if reason and new_status else f"{action} palety przez użytkownika"
            cursor.execute(
                "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (found_row['id'], nr_p, linia, pallet_type.lower() if pallet_type else 'wyrob_gotowy', action, comment, worker_login)
            )

            if not new_status:
                from app.services.magazyn_dostawy.commands.pallet_lock_manager import PalletLockManager
                new_status = int(PalletLockManager.has_protected_block(cursor, nr_p))

            # Update ALL tables where this pallet (by nr_palety or id) exists to keep them in sync
            synced_tables = [
                'magazyn_palety', 'palety_workowanie', 'palety_agro',
                'magazyn_surowce', 'magazyn_agro_surowce',
                'magazyn_opakowania', 'magazyn_agro_opakowania',
                'magazyn_dodatki',
            ]
            for tbl in synced_tables:
                try:
                    if found_row.get('nr_palety'):
                        cursor.execute(
                            f"UPDATE {tbl} SET is_blocked = %s WHERE nr_palety = %s",
                            (new_status, nr_p)
                        )
                    else:
                        if tbl in tables_to_check:
                            cursor.execute(f"UPDATE {tbl} SET is_blocked = %s WHERE id = %s",
                                           (new_status, found_row['id']))
                except Exception as exc:
                    if getattr(exc, 'errno', None) not in (1146, 1054):
                        raise

            conn.commit()
            return True, f"Paleta {'zablokowana' if new_status else 'odblokowana'}."
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def dispatch_pallet(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Dispatch a pallet to EXPEDITION and move it to archive."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
                col_qty = 'stan_magazynowy'
            else:
                table = get_table_name('magazyn_palety', linia)
                col_qty = 'waga_netto'

            cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (pallet_id,))
            p = cursor.fetchone()
            if not p:
                return False, "Paleta nie znaleziona."
            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                require_no_history(cursor,pallet_id)
            
            if p.get('is_blocked'):
                return False, "NIE MOŻNA WYDAĆ ZABLOKOWANEJ PALETY!"
            
            cursor.execute("""
                INSERT INTO magazyn_archiwum (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii, waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (p['id'], p.get('nr_palety'), p.get('nazwa') or p.get('produkt'), pallet_type, p.get('linia', linia), p.get('nr_partii'), p[col_qty], 'EXPEDITION', worker_login, f"Wydanie z {p.get('lokalizacja')}"))

            cursor.execute(f"DELETE FROM {table} WHERE id = %s", (pallet_id,))
            
            try:
                cursor.execute(
                    "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, lokalizacja_zrodlowa, lokalizacja_docelowa, komentarz, user_login) VALUES (%s, %s, %s, %s, 'WYDANIE', %s, 'EXPEDITION', %s, %s)",
                    (pallet_id, p.get('nr_palety'), linia, pallet_type.lower(), p.get('lokalizacja'), f"Wydanie palety z {p.get('lokalizacja')}", worker_login)
                )
            except Exception as e:
                print("Błąd zapisu historii:", e)

            conn.commit()
            return True, "Paleta została wydana i zarchiwizowana."
        except ValueError as exc:
            conn.rollback()
            return False,str(exc)
        finally:
            conn.close()

    @staticmethod
    def archive_pallet(pallet_id, pallet_type, worker_login, linia='PSD'):
        """Archive a pallet manually from the dashboard."""
        conn = get_db_connection()
        try:
            cursor = conn.cursor(dictionary=True)
            
            if pallet_type == 'Surowiec':
                table = get_table_name('magazyn_surowce', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Opakowanie':
                table = get_table_name('magazyn_opakowania', linia)
                col_qty = 'stan_magazynowy'
            elif pallet_type == 'Dodatek':
                table = 'magazyn_dodatki'
                col_qty = 'stan_magazynowy'
            else:
                table = get_table_name('magazyn_palety', linia)
                col_qty = 'waga_netto'

            cursor.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (pallet_id,))
            p = cursor.fetchone()
            if not p:
                return False, "Paleta nie znaleziona."
            from app.core.shared_inventory_permissions import can_archive_stock
            if has_request_context() and not can_archive_stock(p):
                return False, 'Archiwizacja materiału na magazynie wymaga roli admin, masteradmin, zarzad lub lider.'
            if pallet_type == 'Opakowanie':
                from app.services.folio.stock_guards import require_no_history
                require_no_history(cursor,pallet_id)

            if p.get('is_blocked'):
                return False, "NIE MOŻNA ZARCHIWIZOWAĆ ZABLOKOWANEJ PALETY!"

            from app.services.magazyn_dostawy.delivery_queries import DeliveryQueries
            in_trf, trf_ref = DeliveryQueries.is_pallet_in_pending_transfer(pallet_id=pallet_id, nr_palety=p.get('nr_palety'))
            if in_trf:
                return False, f"BŁĄD: Paleta {p.get('nr_palety') or pallet_id} znajduje się na otwartej liście przesunięć #{trf_ref}. Archiwizacja niemożliwa!"

            cursor.execute("""
                INSERT INTO magazyn_archiwum (original_id, nr_palety, nazwa, typ_palety, linia, nr_partii, waga_ostatnia, lokalizacja_ostatnia, user_login, komentarz)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (p['id'], p.get('nr_palety'), p.get('nazwa') or p.get('produkt'), pallet_type, p.get('linia', linia), p.get('nr_partii'), p[col_qty], p.get('lokalizacja'), worker_login, "Ręczna archiwizacja z dashboardu"))

            cursor.execute(f"DELETE FROM {table} WHERE id = %s", (pallet_id,))
            
            try:
                cursor.execute(
                    "INSERT INTO palety_historia (paleta_id, nr_palety, linia, typ_palety, akcja, komentarz, user_login) VALUES (%s, %s, %s, %s, 'ARCHIWIZACJA', %s, %s)",
                    (pallet_id, p.get('nr_palety'), linia, pallet_type.lower(), "Archiwizacja palety (przeniesienie do archiwum)", worker_login)
                )
            except Exception as e:
                print("Błąd zapisu historii:", e)

            conn.commit()
            return True, "Paleta została przeniesiona do archiwum."
        except ValueError as exc:
            conn.rollback()
            return False,str(exc)
        finally:
            conn.close()
