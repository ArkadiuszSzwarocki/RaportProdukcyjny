"""A real zero is a valid reading; a missing or stale reading is not zero."""
import math
import time


def require_global_counter(data):
    try:
        age = time.time() - float(data.get('last_update') or 0)
        counter = data.get('counter')
        value = float(counter)
        valid = (not isinstance(counter, bool) and math.isfinite(value)
                 and value.is_integer() and value >= 0
                 and 0 <= age <= 60
                 and (data.get('broker_connected') or data.get('simulated')))
        if valid:
            return int(value)
    except (TypeError, ValueError, OverflowError, AttributeError):
        pass
    raise ValueError('Brak aktualnego globalnego licznika. Przywróć odczyt MQTT albo uruchom licznik testowy. Brak danych nie oznacza zera.')
