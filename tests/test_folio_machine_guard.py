from unittest.mock import MagicMock
import pytest
from app.services.folio.machine_guard import require_single_consuming_order


def test_second_order_cannot_consume_the_same_global_counter():
    cur=MagicMock()
    cur.fetchone.return_value={'plan_id':328}
    with pytest.raises(ValueError,match='328'):
        require_single_consuming_order(cur,400)


def test_no_other_consuming_order_allows_first_roll():
    cur=MagicMock()
    cur.fetchone.return_value=None
    require_single_consuming_order(cur,328)
