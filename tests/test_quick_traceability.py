from unittest.mock import patch
from app.services.quick_traceability_service import QuickTraceabilityService


def test_parse_tanks_input_normalizes_and_deduplicates():
    assert QuickTraceabilityService.parse_tanks_input('bb1, MZ-8; ko5\nBB01  wz4') == [
        'BB01', 'MZ08', 'KO05', 'WZ04'
    ]


def test_resolve_supplier_direct_chain_and_batch_fallback():
    by_sscc = {
        'SUR000001': {'dostawca': 'Polmlek Sp. z o.o.', 'nr_dostawy': 'DOST-1', 'data_dostawy': '2026-11-10', 'awizacja_ref': '', 'dostawa_id': 1},
    }
    parent_sscc = {
        'SUR000002': 'SUR000001',
    }
    by_batch = {
        ('lactose', 'B123'): {'dostawca': 'Mlekovita', 'nr_dostawy': 'DOST-2', 'data_dostawy': '2026-11-12', 'awizacja_ref': '', 'dostawa_id': 2},
    }

    r1 = QuickTraceabilityService._resolve_supplier('SUR000001', 'Hydro', 'X', by_sscc, parent_sscc, by_batch)
    assert r1['dostawca'] == 'Polmlek Sp. z o.o.'
    assert r1['dopasowanie'] == 'SSCC'

    r2 = QuickTraceabilityService._resolve_supplier('SUR000002', 'Hydro', 'X', by_sscc, parent_sscc, by_batch)
    assert r2['dostawca'] == 'Polmlek Sp. z o.o.'
    assert 'SSCC źródłowe' in r2['dopasowanie']

    r3 = QuickTraceabilityService._resolve_supplier('SUR999999', 'Lactose', 'B123', by_sscc, parent_sscc, by_batch)
    assert r3['dostawca'] == 'Mlekovita'
    assert r3['dopasowanie'] == 'Partia + surowiec'


def test_traceability_routes(client):
    with client.session_transaction() as sess:
        sess['zalogowany'] = True
        sess['rola'] = 'admin'
        sess['login'] = 'szwarark'

    sample_orders = [{'id': 422, 'linia': 'AGRO', 'data_planu': '2026-11-20', 'sekcja': 'Zasyp', 'produkt': 'KREMÓWKA', 'status': 'zakończone', 'tonaz': 1000, 'tonaz_rzeczywisty': 1000, 'real_start': '', 'real_stop': '', 'nr_partii': '261120R231', 'termin_przydatnosci': '2027-07-20', 'zasyp_id': None}]
    sample_payload = {
        'order': {'id': 422, 'produkt': 'KREMÓWKA', 'linia': 'AGRO', 'produced_pallets': []},
        'tanks': [{'zbiornik': 'BB01', 'count': 1, 'pallets': [{'zbiornik': 'BB01', 'surowiec': 'Hydro', 'nr_palety': 'SUR000001', 'dostawca': 'Polmlek'}]}],
        'generated_at': '30.11.2026 07:35',
    }

    with patch.object(QuickTraceabilityService, 'list_orders', return_value=sample_orders):
        r_page = client.get('/agro/traceability')
        assert r_page.status_code == 200
        assert 'Szybkie Traceability Zlecenia' in r_page.get_data(as_text=True)

        r_orders = client.get('/agro/api/traceability/orders?linia=AGRO&q=422')
        assert r_orders.status_code == 200
        assert r_orders.get_json()['orders'][0]['id'] == 422

    with patch.object(QuickTraceabilityService, 'trace_order_tanks', return_value=(True, 'OK', sample_payload)) as mock_trace:
        r_search = client.post(
            '/agro/api/traceability/search',
            json={'order_id': 422, 'tanks': 'BB01, MZ08', 'linia': 'AGRO'},
            content_type='application/json',
        )
        assert r_search.status_code == 200
        assert r_search.get_json()['success'] is True
        mock_trace.assert_called_once()

