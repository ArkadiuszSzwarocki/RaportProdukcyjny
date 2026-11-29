(function () {
    'use strict';
    document.querySelectorAll('[data-test-counter]').forEach(function (panel) {
        if (panel.dataset.bound) return;
        panel.dataset.bound = '1';
        const buttons = panel.querySelectorAll('[data-test-counter-add]');
        const output = panel.querySelector('[data-test-counter-value]');
        const message = panel.querySelector('[data-test-counter-message]');
        async function request(amount) {
            buttons.forEach(button => { button.disabled = true; });
            try {
                const options = amount === undefined ? {} : {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({add_counter: amount, add_pallets: 0})
                };
                const response = await fetch('/api/machines/telemetry/simulate', options);
                const result = await response.json();
                if (!response.ok || !result.success) throw new Error(result.message || 'Błąd licznika');
                if (!result.data || !Number.isFinite(result.data.counter)) {
                    throw new Error('Brak danych licznika. Uruchom ponownie lokalną aplikację.');
                }
                output.textContent = result.data.counter + ' szt.';
                message.textContent = result.data.simulated ? 'Aktywna symulacja — MQTT nie zmienia tego licznika.' : 'Kliknij, aby uruchomić symulację.';
                document.querySelectorAll('[data-machine-counter-pill]').forEach(function (element) {
                    const count = element.dataset.counterType === 'real'
                        ? Math.max(0, result.data.counter - Number(element.dataset.startCounter || 0))
                        : result.data.counter;
                    element.textContent = count + ' szt.';
                });
                document.dispatchEvent(new CustomEvent('test-counter-updated'));
            } catch (error) {
                message.textContent = error.message;
            } finally {
                buttons.forEach(button => { button.disabled = false; });
            }
        }
        buttons.forEach(button => button.addEventListener('click', function () {
            request(Number(button.dataset.testCounterAdd));
        }));
        request();
    });
})();
