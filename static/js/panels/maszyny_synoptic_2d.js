/* 2D Synoptic SCADA Controller & Global View Mode Switcher */
(function () {
    'use strict';

    const STORAGE_KEY = 'maszyny_hmi_view_mode';

    function setStationState(id, state) {
        const el = document.getElementById(id);
        if (!el) return;
        el.classList.remove('state-run', 'state-idle', 'state-warn', 'state-alarm');
        el.classList.add('state-' + state);
    }

    function setFlowActive(id, active) {
        const el = document.getElementById(id);
        if (el) el.classList.toggle('is-active', Boolean(active));
    }

    function setSvgText(id, value) {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    }

    function updateSynoptic(data) {
        const broker = (data && data.broker) || {};
        const machines = (data && data.machines) || {};
        const bagger = machines.bagger || {};
        const cw = machines.checkweigher || {};
        const pal = machines.palletizer || {};
        const wrap = machines.wrapper || {};
        const stations = data.pallet_stations || {};
        const offline = !broker.is_connected;

        // Bagger
        const baggerRunning = Boolean(bagger.is_running || Number(bagger.bpm || 0) > 0);
        setStationState('synStationBagger', offline ? 'alarm' : (baggerRunning ? 'run' : 'idle'));
        setSvgText('synBaggerBpm', Number(bagger.bpm || 0).toFixed(1) + ' BPM');
        setSvgText('synBaggerTph', Number(bagger.tons_per_hour || 0).toFixed(2) + ' t/h');
        setSvgText('synBaggerJaws', bagger.jaws_closed ? 'Szczęki: ZGRZEW' : 'Szczęki: OTWARTE');

        // Scale & Checkweigher
        const cwWeight = Number(cw.current_weight_kg || 0);
        const flapOpen = Boolean(cw.reject_flap_open);
        setStationState('synStationScale', offline ? 'alarm' : (flapOpen ? 'warn' : (cwWeight > 0.5 ? 'run' : 'idle')));
        setSvgText('synScaleWeight', cwWeight.toFixed(2) + ' kg');
        setSvgText('synScaleFlap', flapOpen ? 'Klapa: ZRZUT!' : 'Klapa: ZAMKNIĘTA');
        setSvgText('synScaleRejects', 'Odrzuty: ' + Number(cw.reject_count_total || 0) + ' szt');

        // Turner & Pusher
        const turnerActive = Boolean(pal.turner_active || pal.obracak_praca);
        const pusherActive = Boolean(pal.pusher_active || pal.popychacz_praca);
        setStationState('synStationTurner', offline ? 'alarm' : ((turnerActive || pusherActive) ? 'run' : 'idle'));
        setSvgText('synTurnerState', turnerActive ? 'OBRÓT' : 'IDLE');
        setSvgText('synPusherState', pusherActive ? 'Popychacz: PRACA' : 'Popychacz: STOP');
        setSvgText('synMagazineState', pal.pallet_feeding ? 'Magazynek: PODAJE' : 'Magazynek: GOTOWY');

        // Palletizer
        const layer = Number(pal.current_layer || 0);
        const totalLayers = Number(pal.total_layers || 12);
        const bag = Number(pal.current_bag_on_layer || 0);
        const bagsPerLayer = Number(pal.bags_per_layer || 4);
        const pct = Number(pal.progress_percent || 0);
        const palActive = Boolean(pal.is_running || pal.emptying || layer > 0);
        setStationState('synStationPalletizer', offline ? 'alarm' : (pal.emptying ? 'warn' : (palActive ? 'run' : 'idle')));
        setSvgText('synPalLayer', 'W: ' + layer + '/' + totalLayers + ' • B: ' + bag + '/' + bagsPerLayer);
        setSvgText('synPalProgress', 'Postęp: ' + pct.toFixed(0) + '%');
        setSvgText('synPalCount', 'Palety: ' + Number(pal.counter_pallets || 0) + ' szt');
        setSvgText('synPalEmptying', pal.emptying ? 'Opróżnianie: TAK' : 'Opróżnianie: NIE');

        // Transfer Roller
        const transferOn = Boolean(pal.emptying || wrap.transfer_signal || (stations.st3 && stations.st3.occupied));
        setStationState('synStationTransfer', offline ? 'alarm' : (transferOn ? 'warn' : 'idle'));
        setSvgText('synTransferState', transferOn ? 'TRANSFER' : 'WOLNY');
        setSvgText('synTransferSig', 'Start owij.: ' + (transferOn ? '1' : '0'));

        // Wrapper
        const wrapPct = Number(wrap.progress_percent || 0);
        const wrapping = wrapPct > 0 && wrapPct < 100;
        setStationState('synStationWrapper', offline ? 'alarm' : (wrapping ? 'run' : (wrapPct >= 100 ? 'warn' : 'idle')));
        setSvgText('synWrapPct', wrapPct.toFixed(0) + '%');
        setSvgText('synWrapCap', wrap.top_sheet_applied ? 'Kapturek: TAK' : 'Kapturek: BRAK');
        setSvgText('synWrapRot', 'Obroty: ' + Number(wrap.rotations_count || 0) + ' obr');

        // Buffer R1/R2
        const r1 = Boolean(wrap.roller1_occupied || (stations.st5 && stations.st5.r1));
        const r2 = Boolean(wrap.roller2_occupied || (stations.st5 && stations.st5.r2));
        const full = Boolean(wrap.buffer_full || (r1 && r2));
        setStationState('synStationBuffer', offline ? 'alarm' : (full ? 'warn' : ((r1 || r2) ? 'run' : 'idle')));
        setSvgText('synBufSlots', 'R1:' + (r1 ? '1' : '0') + ' R2:' + (r2 ? '1' : '0'));
        setSvgText('synBufFull', full ? 'PEŁNY!' : ((r1 || r2) ? 'ZAJĘTY' : 'WOLNY'));

        // Animated flow lines
        setFlowActive('synFlow1', baggerRunning);
        setFlowActive('synFlow2', baggerRunning && !flapOpen);
        setFlowActive('synFlow3', turnerActive || pusherActive || baggerRunning);
        setFlowActive('synFlow4', transferOn);
        setFlowActive('synFlow5', transferOn || wrapping);
        setFlowActive('synFlow6', wrapPct >= 95 || r1 || r2);
    }

    function applyViewMode(mode) {
        const synoptic = document.getElementById('hmiSynopticCard');
        const mainGrid = document.querySelector('.cyber-grid');
        const btn3d = document.getElementById('btnHmiMode3d');
        const btn2d = document.getElementById('btnHmiMode2d');
        const is2d = mode === '2d';

        if (synoptic) synoptic.classList.toggle('is-visible', is2d);
        if (mainGrid) mainGrid.classList.toggle('hmi-hidden', is2d);
        if (btn3d) btn3d.classList.toggle('active', !is2d);
        if (btn2d) btn2d.classList.toggle('active', is2d);
        localStorage.setItem(STORAGE_KEY, is2d ? '2d' : '3d');
    }

    window.setHmiDashboardMode = function (mode) {
        applyViewMode(mode);
    };

    function bindStationClicks() {
        document.querySelectorAll('.syn-station[data-focus]').forEach(function (node) {
            node.addEventListener('click', function () {
                const target = node.getAttribute('data-focus');
                applyViewMode('3d');
                if (target === 'wrapper') {
                    const wrapCard = document.querySelector('.machine-wrapper');
                    if (wrapCard) wrapCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    if (typeof window.setWrapper3dCameraView === 'function') window.setWrapper3dCameraView('iso');
                } else if (typeof window.set3dCameraView === 'function') {
                    window.set3dCameraView(target === 'bagger' ? 'bagger' : 'iso');
                }
            });
        });
    }

    window.addEventListener('maszyny:telemetry', function (event) {
        if (event && event.detail) updateSynoptic(event.detail);
    });

    document.addEventListener('DOMContentLoaded', function () {
        bindStationClicks();
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved === '2d') applyViewMode('2d');
    });
})();
