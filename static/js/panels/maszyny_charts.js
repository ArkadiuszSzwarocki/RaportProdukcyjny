/* Real-Time Canvas Charts for Bagger BPM and Dynamic Checkweigher Weight */
(function () {
    'use strict';

    const MAX_BPM_POINTS = 60;
    const MAX_WEIGHT_POINTS = 40;
    const bpmHistory = [];
    const weightHistory = [];
    let lastMinTol = 24.75;
    let lastMaxTol = 25.25;

    function prepareCanvas(canvas) {
        if (!canvas) return null;
        const rect = canvas.getBoundingClientRect();
        const width = Math.max(220, Math.round(rect.width || 320));
        const height = Math.max(68, Math.round(rect.height || 76));
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
            canvas.width = width * dpr;
            canvas.height = height * dpr;
        }
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);
        return { ctx: ctx, width: width, height: height };
    }

    function drawBpmChart() {
        const canvas = document.getElementById('hmiBpmChartCanvas');
        const surface = prepareCanvas(canvas);
        if (!surface) return;
        const { ctx, width, height } = surface;
        const pad = { top: 8, right: 8, bottom: 14, left: 28 };
        const plotW = width - pad.left - pad.right;
        const plotH = height - pad.top - pad.bottom;
        const maxVal = Math.max(20, ...bpmHistory, 1);

        ctx.strokeStyle = 'rgba(148, 163, 184, 0.16)';
        ctx.lineWidth = 1;
        [0, 0.5, 1].forEach(function (ratio) {
            const y = pad.top + plotH * ratio;
            ctx.beginPath();
            ctx.moveTo(pad.left, y);
            ctx.lineTo(width - pad.right, y);
            ctx.stroke();
        });

        ctx.fillStyle = '#94a3b8';
        ctx.font = '10px ui-monospace, monospace';
        ctx.fillText(maxVal.toFixed(0), 2, pad.top + 8);
        ctx.fillText('0', 10, pad.top + plotH);

        if (bpmHistory.length < 2) return;

        ctx.beginPath();
        bpmHistory.forEach(function (val, idx) {
            const x = pad.left + (idx / (MAX_BPM_POINTS - 1)) * plotW;
            const y = pad.top + plotH - (Math.min(val, maxVal) / maxVal) * plotH;
            if (idx === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2;
        ctx.stroke();

        const lastX = pad.left + ((bpmHistory.length - 1) / (MAX_BPM_POINTS - 1)) * plotW;
        ctx.lineTo(lastX, pad.top + plotH);
        ctx.lineTo(pad.left, pad.top + plotH);
        ctx.closePath();
        const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + plotH);
        grad.addColorStop(0, 'rgba(56, 189, 248, 0.30)');
        grad.addColorStop(1, 'rgba(56, 189, 248, 0.02)');
        ctx.fillStyle = grad;
        ctx.fill();
    }

    function drawWeightChart() {
        const canvas = document.getElementById('hmiWeightChartCanvas');
        const surface = prepareCanvas(canvas);
        if (!surface) return;
        const { ctx, width, height } = surface;
        const pad = { top: 8, right: 8, bottom: 14, left: 36 };
        const plotW = width - pad.left - pad.right;
        const plotH = height - pad.top - pad.bottom;

        const minY = Math.min(lastMinTol - 0.6, 24.0);
        const maxY = Math.max(lastMaxTol + 0.6, 26.0);
        const toY = function (val) {
            const clamped = Math.max(minY, Math.min(maxY, val));
            return pad.top + plotH - ((clamped - minY) / (maxY - minY)) * plotH;
        };

        // Tolerance band (green safe corridor)
        const bandTop = toY(lastMaxTol);
        const bandBot = toY(lastMinTol);
        ctx.fillStyle = 'rgba(16, 185, 129, 0.16)';
        ctx.fillRect(pad.left, bandTop, plotW, Math.max(2, bandBot - bandTop));

        // Nominal 25.00 kg dashed target line
        const targetY = toY((lastMinTol + lastMaxTol) / 2);
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = 'rgba(16, 185, 129, 0.65)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.left, targetY);
        ctx.lineTo(width - pad.right, targetY);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = '#94a3b8';
        ctx.font = '10px ui-monospace, monospace';
        ctx.fillText(maxY.toFixed(1), 2, pad.top + 8);
        ctx.fillText(minY.toFixed(1), 2, pad.top + plotH);

        if (weightHistory.length === 0) return;

        ctx.beginPath();
        weightHistory.forEach(function (entry, idx) {
            const x = pad.left + (idx / Math.max(1, MAX_WEIGHT_POINTS - 1)) * plotW;
            const y = toY(entry.weight);
            if (idx === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = '#94a3b8';
        ctx.lineWidth = 1.5;
        ctx.stroke();

        weightHistory.forEach(function (entry, idx) {
            const x = pad.left + (idx / Math.max(1, MAX_WEIGHT_POINTS - 1)) * plotW;
            const y = toY(entry.weight);
            ctx.beginPath();
            ctx.arc(x, y, entry.ok ? 2.4 : 3.6, 0, Math.PI * 2);
            ctx.fillStyle = entry.ok ? '#10b981' : '#ef4444';
            ctx.fill();
        });
    }

    function onTelemetry(data) {
        const machines = (data && data.machines) || {};
        const bagger = machines.bagger || {};
        const cw = machines.checkweigher || {};

        const bpm = Number(bagger.bpm || 0);
        bpmHistory.push(bpm);
        if (bpmHistory.length > MAX_BPM_POINTS) bpmHistory.shift();

        const bpmAvg = bpmHistory.reduce(function (acc, val) { return acc + val; }, 0) / bpmHistory.length;
        const bpmMeta = document.getElementById('hmiBpmChartMeta');
        if (bpmMeta) bpmMeta.textContent = 'ŚR: ' + bpmAvg.toFixed(1) + ' BPM';

        lastMinTol = Number(cw.min_tolerance_kg || 24.75);
        lastMaxTol = Number(cw.max_tolerance_kg || 25.25);
        const curWeight = Number(cw.current_weight_kg || 0);
        if (curWeight > 0.5) {
            const ok = curWeight >= lastMinTol && curWeight <= lastMaxTol;
            weightHistory.push({ weight: curWeight, ok: ok });
            if (weightHistory.length > MAX_WEIGHT_POINTS) weightHistory.shift();
        }

        const cwMeta = document.getElementById('hmiWeightChartMeta');
        if (cwMeta) {
            cwMeta.textContent = 'PASMO: ' + lastMinTol.toFixed(2) + '–' + lastMaxTol.toFixed(2) + ' kg';
        }

        drawBpmChart();
        drawWeightChart();
    }

    window.addEventListener('maszyny:telemetry', function (event) {
        if (event && event.detail) onTelemetry(event.detail);
    });

    window.addEventListener('resize', function () {
        drawBpmChart();
        drawWeightChart();
    });
})();
