import time
import pytest
from app.services.folio.counter_snapshot import require_global_counter


@pytest.mark.parametrize('value',[0,250,100000])
def test_fresh_global_counter_including_zero(value):
    assert require_global_counter({'counter':value,'last_update':time.time(),'broker_connected':True}) == value


@pytest.mark.parametrize('changes',[
    {'counter':None},{'counter':True},{'counter':-1},{'counter':1.5},
    {'counter':'nan'},{'last_update':0},{'last_update':time.time()-120},
    {'broker_connected':False},
])
def test_no_valid_reading_is_never_substituted_with_zero(changes):
    data={'counter':0,'last_update':time.time(),'broker_connected':True,**changes}
    with pytest.raises(ValueError,match='Brak aktualnego'):
        require_global_counter(data)


def test_test_counter_can_replace_unavailable_mqtt():
    assert require_global_counter({'counter':0,'simulated':True,'last_update':time.time()}) == 0
