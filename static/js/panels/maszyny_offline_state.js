/* Offline & Stale Telemetry State Handler for /maszyny */
(function () {
    'use strict';

    const STALE_THRESHOLD_SEC = 30;

    function formatDuration(sec) {
        const value = Math.max(0, Math.round(Number(sec) || 0));
        if (value < 60) return value + 's';
        const mins = Math.floor(value / 60);
        const rem = value % 60;
        if (mins < 60) return mins + ' min ' + rem + 's';
        const hrs = Math.floor(mins / 60);
        return hrs + ' h ' + (mins % 60) + ' min';
    }

    function updateOfflineState(data) {
        const root = document.getElementById('telemetryAppRoot');
        const banner = document.getElementById('hmiOfflineBanner');
        const titleEl = document.getElementById('hmiOfflineTitle');
        const subEl = document.getElementById('hmiOfflineSub');
        const badgeEl = document.getElementById('hmiOfflineBadge');
        if (!root || !banner) return;

        const broker = (data && data.broker) || {};
        const ageSec = Number(broker.time_since_update_sec || 0);
        const connected = Boolean(broker.is_connected);
        const isStale = !connected || ageSec > STALE_THRESHOLD_SEC;

        root.classList.toggle('hmi-offline-mode', isStale);
        banner.classList.toggle('is-visible', isStale);

        if (!isStale) return;

        if (!connected) {
            if (titleEl) titleEl.textContent = 'Ostatni znany stan linii (BROKER OFFLINE)';
            if (subEl) subEl.textContent = 'Brak połączenia z brokerem MQTT — wyświetlane są ostatnie zapisane odczyty maszyn.';
        } else {
            if (titleEl) titleEl.textContent = 'Ostatni znany stan linii (BRAK NOWYCH PAKIETÓW)';
            if (subEl) subEl.textContent = 'Broker MQTT jest połączony, ale sterowniki PLC nie wysłały aktualizacji od ponad 30 s.';
        }

        if (badgeEl) {
            badgeEl.textContent = ageSec > 86400 ? 'OCZEKIWANIE' : ('OSTATNI SYGNAŁ: ' + formatDuration(ageSec) + ' TEMU');
        }
    }

    window.addEventListener('maszyny:telemetry', function (event) {
        if (event && event.detail) {
            updateOfflineState(event.detail);
        }
    });
})();
