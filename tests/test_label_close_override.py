"""Tests for AGRO stripe label alias matching and Lider/Admin LP01 shortfall override."""
from app.dto.label_settlement_dto import LabelBatchRecord, LabelOrderRequirement
from app.repositories.agro_label_repository import AgroLabelRepository
from app.services.folio.label_queries import AgroLabelQueries
from app.services.folio.label_settlement_service import AgroLabelSettlementService
from app.utils.label_naming import normalize_label_key


def test_stripe_label_aliases_match_warehouse_short_names():
    assert normalize_label_key('Etykieta Biała z paskiem czerwonym') == normalize_label_key('Etykieta Czerwona') == 'czerwona'
    assert normalize_label_key('Biała z paskiem żółtym') == normalize_label_key('Etykieta Żółta') == 'żółta'
    assert normalize_label_key('Biała z paskiem brązowym') == normalize_label_key('Etykieta Brązowa') == 'brązowa'
    assert normalize_label_key('Biała z paskiem fioletowym') == normalize_label_key('Etykieta Fioletowa') == 'fioletowa'
    assert normalize_label_key('Biała') == normalize_label_key('Etykieta Biała') == 'biała'


def test_settle_order_labels_blocks_by_default_and_allows_lider_override(monkeypatch):
    req = LabelOrderRequirement(
        plan_id=99,
        requires_label=True,
        etykieta_id=5,
        label_key='czerwona',
        label_name='Etykieta Biała z paskiem czerwonym',
        start_machine_counter=100,
        stop_machine_counter=601,
    )
    batches = [
        LabelBatchRecord(
            batch_id=282, pallet_sscc='OPK282', batch_number='B1',
            name='Etykieta Czerwona', packaging_type='Opakowanie', location='LP01', stock_qty=100.0,
        ),
    ]
    deducted = []

    monkeypatch.setattr(AgroLabelRepository, 'has_settled_labels_for_plan', staticmethod(lambda cur, pid: False))
    monkeypatch.setattr(AgroLabelQueries, 'resolve_label_requirement', staticmethod(lambda cur, pid: req))
    monkeypatch.setattr(AgroLabelRepository, 'fetch_closed_rolls_counter_bags', staticmethod(lambda cur, pid: 501))
    monkeypatch.setattr(AgroLabelRepository, 'fetch_lp01_label_batches', staticmethod(lambda cur, for_update=True: batches))
    monkeypatch.setattr(
        AgroLabelSettlementService,
        'apply_fifo_deductions',
        staticmethod(lambda cur, **kw: deducted.append(kw['counter_bags']) or 1),
    )

    # Without override -> hard block
    ok, err, metrics = AgroLabelSettlementService.settle_order_labels(None, 99, 'op1', allow_shortfall=False)
    assert ok is False
    assert 'brakuje 401 szt.' in (err or '')
    assert metrics['deficit_szt'] == 401
    assert deducted == []

    # With Lider/Admin override -> deducts available 100 szt and allows closing
    ok2, err2, metrics2 = AgroLabelSettlementService.settle_order_labels(None, 99, 'lider1', allow_shortfall=True)
    assert ok2 is True
    assert err2 is None
    assert metrics2['override_shortfall'] is True
    assert metrics2['settled_szt'] == 100
    assert metrics2['deficit_szt'] == 401
    assert deducted == [100]
