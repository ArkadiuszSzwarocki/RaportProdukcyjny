from decimal import Decimal
from unittest.mock import MagicMock, patch
import pytest
from app.services.film_quantity import pieces_from_kg, delivery_pieces
from app.services.inwentaryzacja_service import InwentaryzacjaService

@pytest.mark.parametrize('weight,factor,expected', [(650, '0.116', 5603), ('650,0', '0,116', 5603), (0,'0.116',0), (1,'0.4',3)])
def test_conversion(weight,factor,expected):
    assert pieces_from_kg(weight,factor)==expected
    assert InwentaryzacjaService.calculate_tape_pieces(weight,factor)==expected

@pytest.mark.parametrize('weight,factor', [('nan',1),('inf',1),(-1,1),(1,0),(1,'nan'),('oops',1)])
def test_bad_conversion(weight,factor):
    with pytest.raises(ValueError): pieces_from_kg(weight,factor)


def test_delivery_uses_database_factor_and_preserves_weight_once():
    cur=MagicMock();cur.fetchone.return_value={'waga_worka_kg':Decimal('0.116')}
    item={'unit':'kg','quantity':650,'filmBagWeightKg':1}
    assert delivery_pieces(cur,item,'Biała')==5603
    assert item['filmWeightKg']==650 and item['filmBagWeightKg']==0.116
    item['quantity']=5603
    assert delivery_pieces(cur,item,'Biała')==5603
    item['quantity']=650
    with pytest.raises(ValueError): delivery_pieces(cur,item,'Biała')


def test_missing_conversion_is_rejected():
    cur=MagicMock();cur.fetchone.return_value=None
    with pytest.raises(ValueError): delivery_pieces(cur,{'unit':'kg','quantity':650},'Biała')


def test_piece_delivery_never_gets_converted_again():
    cur=MagicMock()
    assert delivery_pieces(cur,{'unit':'szt','quantity':5536},'Biała')==5536
    cur.execute.assert_not_called()


def test_inventory_kg_persists_only_pieces():
    conn=MagicMock();cur=conn.cursor.return_value
    # conversion, supplied typ/SSCC avoid lookups, then three existing-entry checks
    cur.fetchone.side_effect=[(Decimal('0.116'),),None,None,None]
    with patch('app.services.inwentaryzacja_service.get_db_connection',return_value=conn):
        ok,msg=InwentaryzacjaService.add_entry(1,626,'opakowanie','Biała','MOP01','TEST',5603,650,'operator',linia='AGRO',nr_palety='OPK-TEST',typ_opakowania='Taśma',jednostka='kg')
    assert ok,msg
    insert=next(c.args for c in cur.execute.call_args_list if c.args[0].startswith('INSERT INTO magazyn_inwentaryzacja_wpisy'))
    assert insert[1][10]==5603 and insert[1][-1]=='szt'
    conn.commit.assert_called_once()


def test_piece_weight_metadata_and_subroll_label_use_same_factor():
    from app.services.film_quantity import tape_weight_fields
    from app.services.print_server import PrintServer
    fields=tape_weight_fields('Biała',450,{'biała':Decimal('0.116')})
    assert fields=={'weight_kg':52.2,'piece_weight_kg':0.116}
    assert tape_weight_fields('Nieznana',450,{'biała':Decimal('0.116')})=={}
    with patch('app.services.film_quantity.conversion_weights',return_value={'biała':Decimal('0.116')}):
        zpl=PrintServer().build_pallet_label_zpl(dict(nazwa='Biała',ilosc=450,jednostka='szt.',typ='OPAKOWANIE',nr_palety='OPK000001795894686493'))
    assert '450 szt.' in zpl and '52.2 kg' in zpl
    assert '^FO430,1085^A0N,72,62' in zpl
    assert '^FO180,195^BQN,2,18' in zpl
    assert '^FO40,60^A0N,50,50^FDOPAKOWANIE^FS' not in zpl
    assert '^FO583,975^BQN,2,3' not in zpl
    # ROL labels strip [ROLKA #1] from title, render top-right R1 black circle badge, and retain the configured factor.
    with patch('app.services.film_quantity.conversion_weights',return_value={'biała':Decimal('0.116')}):
        zpl=PrintServer().build_pallet_label_zpl(dict(nazwa='Biała [ROLKA #1]',ilosc=450,jednostka='szt.',typ='OPAKOWANIE',nr_palety='ROL000179580263369295',**fields))
    assert '450 szt.' in zpl and '52.2 kg' in zpl
    assert 'ROLKA #1' not in zpl
    assert '^FO655,35^GC120,60,B^FS' in zpl
    assert '^FDR1^FS' in zpl
    # Raw material labels keep the bottom detail QR code, omit top-left title, and use enlarged SSCC QR.
    raw_zpl=PrintServer().build_pallet_label_zpl(dict(nazwa='Laktoza',ilosc=1000,jednostka='kg',typ='SUROWIEC',nr_palety='SUR000001795894686493'))
    assert '^FO180,195^BQN,2,18' in raw_zpl
    assert '^FO40,60^A0N,50,50^FDSUROWIEC' not in raw_zpl
    assert '^FO583,975^BQN,2,3' in raw_zpl
