(function () {
    'use strict';
    function remainingError(initial, used, remaining, fresh, confirmedError) {
        if (!fresh || confirmedError || remaining === '' || !Number.isFinite(Number(remaining))) return '';
        const available = Math.max(initial - used, 0);
        if (used > initial || Number(remaining) > available) {
            const difference = Math.max(used - (initial - Number(remaining)), 0);
            return 'Licznik wskazuje zużycie ' + used + ' szt. Z rolki ' + initial +
                ' szt. może pozostać najwyżej ' + available + ' szt. Rozbieżność: ' + difference +
                ' szt. Sprawdź pozostałość, zarejestruj wymianę albo wyjaśnij błąd licznika z liderem.';
        }
        return '';
    }
    if (typeof module !== 'undefined' && module.exports) module.exports = {remainingError};
    if (typeof document === 'undefined') return;
    document.querySelectorAll('[data-foil-settlement]').forEach(function (form) {
        const input = form.querySelector('[name=pozostalo_szt]');
        const confirmation = form.querySelector('[name=confirm_counter_error]');
        const reason = form.querySelector('[name=counter_error_reason]');
        const error = form.querySelector('[data-remaining-error]');
        function validate() {
            const confirmed = Boolean(confirmation && confirmation.checked);
            if (reason) reason.required = confirmed;
            const fresh=form.dataset.fresh === '1';
            const message = fresh ? remainingError(Number(form.dataset.initial), Number(form.dataset.used),
                input.value, true, confirmed) : 'Brak aktualnego licznika. Zamknięcie używanej rolki jest zablokowane do przywrócenia odczytu.';
            form.querySelector('button[type=submit]').disabled=!fresh;
            input.setCustomValidity(message);
            error.textContent = message;
            error.hidden = !message;
            return !message;
        }
        form.addEventListener('input', validate);
        form.addEventListener('change', validate);
        form.addEventListener('folio-count-changed', validate);
        document.addEventListener('folio-counter-availability',function(event) {
            if (!event.detail) {
                form.dataset.fresh='0';
                validate();
            }
        });
        form.addEventListener('submit', function (event) {
            if (!validate() || !form.checkValidity()) {
                event.preventDefault();
                event.stopImmediatePropagation();
                form.reportValidity();
            }
        }, true);
        validate();
    });
})();
