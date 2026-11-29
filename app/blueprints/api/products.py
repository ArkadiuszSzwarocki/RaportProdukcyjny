import mysql.connector

from flask import current_app, jsonify, request

from app.db import get_db_connection, get_table_name
from app.decorators import login_required


def register_api_product_routes(api_bp):
    @api_bp.route('/produkty', methods=['GET'])
    def get_produkty():
        """Zwraca listę dostępnych produktów (public - dla UI dropdownów)."""
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)

            cursor.execute(
                """
                SELECT id, nazwa_produktu, nr_receptury, typ_produkcji, opakowanie_id, etykieta_id
                FROM produkty_receptury
                ORDER BY nazwa_produktu ASC
                """
            )

            produkty = cursor.fetchall()
            from app.services.folio.label_queries import AgroLabelQueries
            label_id_map = AgroLabelQueries.build_canonical_label_id_map(cursor)
            for prod in produkty:
                raw_et_id = prod.get('etykieta_id')
                if raw_et_id is not None:
                    prod['etykieta_id'] = label_id_map.get(int(raw_et_id), int(raw_et_id))
            cursor.close()
            conn.close()

            return jsonify({'success': True, 'produkty': produkty}), 200
        except Exception as error:
            current_app.logger.exception('Error fetching produkty: %s', error)
            return jsonify({'success': False, 'message': f'Błąd serwera: {str(error)}'}), 500

    @api_bp.route('/produkty', methods=['POST'])
    @login_required
    def add_produkt():
        """Dodaje nowy produkt do listy."""
        try:
            data = request.get_json() or {}
            nazwa = (data.get('nazwa_produktu') or '').strip()
            nr_receptury = (data.get('nr_receptury') or '').strip()
            typ_produkcji = (data.get('typ_produkcji') or 'worki_zgrzewane_25').strip()
            
            opakowanie_id = data.get('opakowanie_id')
            if opakowanie_id == '' or opakowanie_id is None:
                opakowanie_id = None
            else:
                try:
                    opakowanie_id = int(opakowanie_id)
                except ValueError:
                    opakowanie_id = None

            etykieta_id = data.get('etykieta_id')
            if etykieta_id == '' or etykieta_id is None:
                etykieta_id = None
            else:
                try:
                    etykieta_id = int(etykieta_id)
                except ValueError:
                    etykieta_id = None

            if not nazwa:
                return jsonify({'success': False, 'message': 'Nazwa produktu jest wymagana'}), 400

            conn = get_db_connection()
            cursor = conn.cursor()

            try:
                if opakowanie_id is not None:
                    from app.services.folio.folio_queries import FolioQueries
                    opakowanie_id = FolioQueries.resolve_warehouse_packaging_id(cursor, opakowanie_id)
                if etykieta_id is not None:
                    from app.services.folio.label_queries import AgroLabelQueries
                    etykieta_id = AgroLabelQueries.resolve_warehouse_label_id(cursor, etykieta_id)
                cursor.execute(
                    """
                    INSERT INTO produkty_receptury (nazwa_produktu, nr_receptury, typ_produkcji, opakowanie_id, etykieta_id)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (nazwa, nr_receptury, typ_produkcji, opakowanie_id, etykieta_id),
                )

                conn.commit()
                product_id = cursor.lastrowid
                return jsonify({'success': True, 'message': f'Produkt "{nazwa}" dodany do listy', 'product_id': product_id}), 201
            except mysql.connector.errors.IntegrityError:
                return jsonify({'success': False, 'message': f'Produkt "{nazwa}" już istnieje na liście'}), 409
            finally:
                cursor.close()
                conn.close()
        except Exception as error:
            current_app.logger.exception('Error adding produkt: %s', error)
            return jsonify({'success': False, 'message': f'Błąd serwera: {str(error)}'}), 500

    @api_bp.route('/produkty/<int:product_id>', methods=['PUT'])
    @login_required
    def update_produkt(product_id):
        """Aktualizuje produkt."""
        try:
            data = request.get_json() or {}
            nazwa = (data.get('nazwa_produktu') or '').strip()
            nr_receptury = (data.get('nr_receptury') or '').strip()
            typ_produkcji = (data.get('typ_produkcji') or 'worki_zgrzewane_25').strip()

            opakowanie_id = data.get('opakowanie_id')
            if opakowanie_id == '' or opakowanie_id is None:
                opakowanie_id = None
            else:
                try:
                    opakowanie_id = int(opakowanie_id)
                except ValueError:
                    opakowanie_id = None

            etykieta_id = data.get('etykieta_id')
            if etykieta_id == '' or etykieta_id is None:
                etykieta_id = None
            else:
                try:
                    etykieta_id = int(etykieta_id)
                except ValueError:
                    etykieta_id = None

            if not nazwa:
                return jsonify({'success': False, 'message': 'Nazwa produktu jest wymagana'}), 400

            conn = get_db_connection()
            cursor = conn.cursor()

            try:
                cursor.execute("SELECT id FROM produkty_receptury WHERE id = %s", (product_id,))
                if not cursor.fetchone():
                    return jsonify({'success': False, 'message': 'Produkt nie znaleziony'}), 404

                if opakowanie_id is not None:
                    from app.services.folio.folio_queries import FolioQueries
                    opakowanie_id = FolioQueries.resolve_warehouse_packaging_id(cursor, opakowanie_id)
                if etykieta_id is not None:
                    from app.services.folio.label_queries import AgroLabelQueries
                    etykieta_id = AgroLabelQueries.resolve_warehouse_label_id(cursor, etykieta_id)
                cursor.execute(
                    """
                    UPDATE produkty_receptury
                    SET nazwa_produktu=%s, nr_receptury=%s, typ_produkcji=%s, opakowanie_id=%s, etykieta_id=%s
                    WHERE id=%s
                    """,
                    (nazwa, nr_receptury, typ_produkcji, opakowanie_id, etykieta_id, product_id),
                )
                conn.commit()

                return jsonify({'success': True, 'message': f'Produkt "{nazwa}" zaktualizowany'}), 200
            except mysql.connector.errors.IntegrityError:
                return jsonify({'success': False, 'message': f'Produkt "{nazwa}" już istnieje na liście'}), 409
            finally:
                cursor.close()
                conn.close()
        except Exception as error:
            current_app.logger.exception('Error updating produkt: %s', error)
            return jsonify({'success': False, 'message': f'Błąd serwera: {str(error)}'}), 500

    @api_bp.route('/produkty/<int:product_id>', methods=['DELETE'])
    @login_required
    def delete_produkt(product_id):
        """Usuwa produkt z listy."""
        try:
            conn = get_db_connection()
            cursor = conn.cursor()

            table_plan_psd = get_table_name('plan_produkcji', 'PSD')
            table_plan_agro = get_table_name('plan_produkcji', 'Agro')

            cursor.execute(
                f"""
                SELECT (
                    SELECT COUNT(*) FROM {table_plan_psd}
                    WHERE produkt = (SELECT nazwa_produktu FROM produkty_receptury WHERE id=%s)
                ) + (
                    SELECT COUNT(*) FROM {table_plan_agro}
                    WHERE produkt = (SELECT nazwa_produktu FROM produkty_receptury WHERE id=%s)
                ) as total_count
                """,
                (product_id, product_id),
            )

            result = cursor.fetchone()
            if result and result[0] > 0:
                return jsonify({'success': False, 'message': 'Nie można usunąć produktu - jest używany w planach'}), 409

            cursor.execute('DELETE FROM produkty_receptury WHERE id=%s', (product_id,))
            conn.commit()

            if cursor.rowcount == 0:
                return jsonify({'success': False, 'message': 'Produkt nie znaleziony'}), 404

            return jsonify({'success': True, 'message': 'Produkt usunięty z listy'}), 200
        except Exception as error:
            current_app.logger.exception('Error deleting produkt: %s', error)
            return jsonify({'success': False, 'message': f'Błąd serwera: {str(error)}'}), 500
        finally:
            cursor.close()
            conn.close()