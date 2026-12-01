/* 3D Overhead LED Scoreboard above Bagger (Produced Bags & Rejects) */
(function () {
    'use strict';

    const BAGGER_X = -6.20;
    const BAGGER_Y = 3.65;
    const BAGGER_Z = -0.78;

    let canvas = null;
    let ctx = null;
    let texture = null;
    let lastKey = '';
    let latestState = { produced: 0, local: 0, rejects: 0 };

    function drawBoard(produced, local, rejects) {
        if (!ctx || !canvas) return;
        const w = canvas.width;
        const h = canvas.height;

        ctx.clearRect(0, 0, w, h);

        // Industrial dark HMI housing with rounded corners
        ctx.fillStyle = 'rgba(11, 17, 32, 0.94)';
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 6;
        ctx.beginPath();
        ctx.roundRect(6, 6, w - 12, h - 12, 22);
        ctx.fill();
        ctx.stroke();

        // Top title bar
        ctx.fillStyle = '#94a3b8';
        ctx.font = 'bold 26px Inter, Segoe UI, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('WAGOPAKOWACZKA • LICZNIK', w / 2, 48);

        // Divider line
        ctx.strokeStyle = 'rgba(148, 163, 184, 0.25)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(28, 64);
        ctx.lineTo(w - 28, 64);
        ctx.stroke();

        // Produced bags (green)
        ctx.textAlign = 'left';
        ctx.fillStyle = '#cbd5e1';
        ctx.font = 'bold 28px Inter, Segoe UI, sans-serif';
        ctx.fillText('WYKONANE:', 34, 118);

        ctx.textAlign = 'right';
        ctx.fillStyle = '#10b981';
        ctx.font = 'bold 36px ui-monospace, monospace';
        const prodLabel = produced + ' szt' + (local > 0 ? (' (' + local + ')') : '');
        ctx.fillText(prodLabel, w - 34, 120);

        // Rejects (red/rose)
        ctx.textAlign = 'left';
        ctx.fillStyle = '#cbd5e1';
        ctx.font = 'bold 28px Inter, Segoe UI, sans-serif';
        ctx.fillText('ODRZUTY:', 34, 176);

        ctx.textAlign = 'right';
        ctx.fillStyle = rejects > 0 ? '#f43f5e' : '#38bdf8';
        ctx.font = 'bold 36px ui-monospace, monospace';
        ctx.fillText(rejects + ' szt', w - 34, 178);

        if (texture) {
            texture.needsUpdate = true;
        }
    }

    function mountSignboard(scene) {
        if (typeof THREE === 'undefined' || !scene) return;

        canvas = document.createElement('canvas');
        canvas.width = 560;
        canvas.height = 216;
        ctx = canvas.getContext('2d');

        texture = new THREE.CanvasTexture(canvas);
        texture.anisotropy = 4;

        drawBoard(latestState.produced, latestState.local, latestState.rejects);

        const spriteMat = new THREE.SpriteMaterial({
            map: texture,
            transparent: true,
            depthTest: true
        });
        const sprite = new THREE.Sprite(spriteMat);
        sprite.position.set(BAGGER_X, BAGGER_Y, BAGGER_Z);
        sprite.scale.set(2.15, 0.83, 1);
        sprite.name = 'baggerCountersSignboard3d';
        scene.add(sprite);
    }

    window.addEventListener('maszyny:sceneReady', function (event) {
        const detail = event && event.detail;
        if (detail && detail.kind === 'palletizer' && detail.scene) {
            mountSignboard(detail.scene);
        }
    });

    window.addEventListener('maszyny:telemetry', function (event) {
        const data = event && event.detail;
        const machines = (data && data.machines) || {};
        const bagger = machines.bagger || {};
        const cw = machines.checkweigher || {};

        const produced = Number(bagger.counter_global || 0);
        const local = Number(bagger.counter_local || 0);
        const rejects = Number(cw.reject_count_total || 0);
        const key = produced + '|' + local + '|' + rejects;

        latestState = { produced: produced, local: local, rejects: rejects };
        if (key !== lastKey) {
            lastKey = key;
            drawBoard(produced, local, rejects);
        }
    });
})();
