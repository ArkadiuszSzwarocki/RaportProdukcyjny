/* Management Live Line 3D Digital Twin Controller */
/* cspell:ignore sygnal Pelny ulozone */
(function () {
    'use strict';

    const shell = document.getElementById('liveLineShell');
    const apiUrl = (shell && shell.getAttribute('data-api-url')) || '/zarzad/live-line/api?linia=AGRO';

    function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
    function interpolate(a, b, t) { return a + (b - a) * t; }
    function setText(id, v) { const e = document.getElementById(id); if (e) e.textContent = v; }

    function statusCode(v) {
        const s = String(v || '').toUpperCase();
        if (s.includes('OFFLINE') || s.includes('BLAD') || s.includes('ERROR')) return 'off';
        if (s.includes('GOTOW') || s.includes('IDLE') || s === '-') return 'idle';
        return 'ok';
    }

    let scene, camera, renderer, controls, raf;
    let autoRotate = false;
    let trackRollers = [], stationMeshes = [], stationLamps = [];
    let bagMesh, palletGroup, wrapArm, wrapRingMesh, turnerDisc, bufR1Mesh, bufR2Mesh;
    let bagTargetX = -8.2, bagCurrentX = -8.2;
    let wrapRingTargetY = 0.55, wrapRingCurrentY = 0.55;
    const liveState = { pct: 0, wrapPct: 0, st: {}, connected: false };

    function mkMat(hex, rough, metal, emissive, emInt) {
        const opts = { color: hex, roughness: rough, metalness: metal };
        if (emissive) {
            opts.emissive = new THREE.Color(emissive);
            opts.emissiveIntensity = emInt || 0.3;
        }
        return new THREE.MeshStandardMaterial(opts);
    }

    function buildConveyor(group, cx, cy, cz, len, depth) {
        const half = len / 2;
        const steelM = mkMat(0x334155, 0.4, 0.8);
        const chromeM = mkMat(0xcbd5e1, 0.18, 0.95);
        const railGeo = new THREE.BoxGeometry(len, 0.12, 0.07);
        [-depth / 2, depth / 2].forEach(function (dz) {
            const rail = new THREE.Mesh(railGeo, steelM.clone());
            rail.position.set(cx, cy + 0.06, cz + dz);
            rail.castShadow = true;
            group.add(rail);
        });
        const legCnt = Math.max(2, Math.round(len / 1.2));
        const legGeo = new THREE.BoxGeometry(0.06, cy, 0.06);
        for (let i = 0; i < legCnt; i += 1) {
            const lx = cx - half + (len / (legCnt - 1)) * i;
            [-depth / 2 + 0.04, depth / 2 - 0.04].forEach(function (dz) {
                const leg = new THREE.Mesh(legGeo, steelM.clone());
                leg.position.set(lx, cy / 2, cz + dz);
                group.add(leg);
            });
        }
        const rR = 0.038;
        const rollerGeo = new THREE.CylinderGeometry(rR, rR, depth + 0.02, 16);
        const rCnt = Math.max(4, Math.round(len / 0.19));
        for (let i = 0; i < rCnt; i += 1) {
            const rx = cx - half + (len / (rCnt - 1)) * i;
            const rm = new THREE.Mesh(rollerGeo, chromeM.clone());
            rm.rotation.x = Math.PI / 2;
            rm.position.set(rx, cy + rR + 0.02, cz);
            rm.castShadow = true;
            group.add(rm);
            trackRollers.push(rm);
        }
    }

    function buildStation(group, x, y, z, mat) {
        const body = new THREE.Mesh(new THREE.BoxGeometry(1.05, 1.1, 0.82), mat.clone());
        body.position.set(x, y + 0.55, z);
        body.castShadow = true;
        group.add(body);
        stationMeshes.push(body);
        const lamp = new THREE.PointLight(0x38bdf8, 0.55, 2.8);
        lamp.position.set(x, y + 1.38, z);
        group.add(lamp);
        stationLamps.push(lamp);
    }

    function buildScene() {
        const mount = document.getElementById('line3dMount');
        const wrap = document.getElementById('sceneCanvasWrap');
        if (!mount || !wrap || typeof THREE === 'undefined') return;
        const W = wrap.clientWidth || wrap.offsetWidth || 1200;
        const H = wrap.clientHeight || wrap.offsetHeight || 600;

        scene = new THREE.Scene();
        scene.background = new THREE.Color(0x030b17);

        camera = new THREE.PerspectiveCamera(46, W / H, 0.1, 120);
        camera.position.set(3, 7, 13);

        renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.setSize(W, H);
        renderer.shadowMap.enabled = true;
        renderer.shadowMap.type = THREE.PCFSoftShadowMap;
        mount.innerHTML = '';
        mount.appendChild(renderer.domElement);

        if (typeof THREE.OrbitControls !== 'undefined') {
            controls = new THREE.OrbitControls(camera, renderer.domElement);
            controls.target.set(1, 1.2, 0);
            controls.enableDamping = true;
            controls.dampingFactor = 0.06;
            controls.minDistance = 4;
            controls.maxDistance = 24;
            controls.maxPolarAngle = Math.PI / 2.05;
        }

        const sun = new THREE.DirectionalLight(0xffffff, 1.1);
        sun.position.set(6, 14, 5);
        sun.castShadow = true;
        sun.shadow.mapSize.width = 2048;
        sun.shadow.mapSize.height = 2048;
        Object.assign(sun.shadow.camera, { left: -20, right: 20, top: 15, bottom: -15 });
        scene.add(sun);

        const group = new THREE.Group();
        scene.add(group);
        const idleMat = mkMat(0x0ea5e9, 0.32, 0.5, 0x023854, 0.28);

        // 1. Bagger X = -9
        const bagX = -9;
        const colGeo = new THREE.BoxGeometry(0.07, 3.2, 0.07);
        [[-0.55, -0.42], [-0.55, 0.42], [0.55, -0.42], [0.55, 0.42]].forEach(function (pt) {
            const col = new THREE.Mesh(colGeo, mkMat(0x111827, 0.45, 0.6));
            col.position.set(bagX + pt[0], 1.6, pt[1]);
            col.castShadow = true;
            group.add(col);
        });
        const funnelMesh = new THREE.Mesh(new THREE.CylinderGeometry(0.32, 0.12, 0.45, 20), mkMat(0x475569, 0.7, 0.3));
        funnelMesh.position.set(bagX, 2.55, 0);
        group.add(funnelMesh);
        const baggerBody = new THREE.Mesh(new THREE.BoxGeometry(0.88, 1.6, 0.88), mkMat(0x1e293b, 0.55, 0.42));
        baggerBody.position.set(bagX, 1.2, 0);
        baggerBody.castShadow = true;
        group.add(baggerBody);
        buildConveyor(group, bagX + 1.6, 0.82, 0, 2.2, 0.62);
        buildStation(group, bagX, 0, -1.2, idleMat);

        // 2. Turner X = -3.5
        const turnerX = -3.5;
        buildConveyor(group, -6.4, 0.82, 0, 4.6, 0.62);
        turnerDisc = new THREE.Mesh(new THREE.CylinderGeometry(0.82, 0.82, 0.1, 48), mkMat(0x475569, 0.32, 0.68));
        turnerDisc.position.set(turnerX, 0.9, 0);
        turnerDisc.castShadow = true;
        group.add(turnerDisc);
        buildStation(group, turnerX, 0, -1.1, idleMat);

        // 3. Palletizer X = 1
        const palX = 1;
        buildConveyor(group, -1.5, 0.82, 0, 3.8, 0.62);
        const mastMesh = new THREE.Mesh(new THREE.BoxGeometry(0.36, 3.6, 0.36), mkMat(0x111827, 0.45, 0.6));
        mastMesh.position.set(palX - 1.8, 1.8, -1.6);
        group.add(mastMesh);
        const armH = new THREE.Mesh(new THREE.BoxGeometry(3.4, 0.22, 0.22), mkMat(0x0891b2, 0.26, 0.72));
        armH.position.set(palX, 3.28, -1.6);
        group.add(armH);
        buildConveyor(group, palX + 0.8, 0.55, 0, 2.6, 0.88);
        buildStation(group, palX, 0, -2.2, idleMat);

        palletGroup = new THREE.Group();
        const woodMat = (window.MaszynyPbrTextures && window.MaszynyPbrTextures.createPalletWoodMaterial)
            ? window.MaszynyPbrTextures.createPalletWoodMaterial(THREE)
            : mkMat(0xc8964a, 0.85, 0.04);
        const palBase = new THREE.Mesh(new THREE.BoxGeometry(1.1, 0.15, 0.82), woodMat);
        palletGroup.add(palBase);
        const bagStack = new THREE.Mesh(new THREE.BoxGeometry(1.0, 0.8, 0.78), mkMat(0xe2e8f0, 0.65, 0.05));
        bagStack.position.y = 0.475;
        palletGroup.add(bagStack);
        palletGroup.position.set(palX, 0.64, 0);
        group.add(palletGroup);

        // 4. Wrapper X = 7.5
        const owX = 7.5;
        buildConveyor(group, 4.6, 0.55, 0, 4.8, 0.88);
        const turntable = new THREE.Mesh(new THREE.CylinderGeometry(1.62, 1.62, 0.14, 72), mkMat(0x334155, 0.3, 0.72));
        turntable.position.set(owX, 0.58, 0);
        group.add(turntable);
        scene.userData.turntable = turntable;
        wrapArm = new THREE.Mesh(new THREE.BoxGeometry(0.22, 0.22, 3.4), mkMat(0x0891b2, 0.25, 0.74));
        wrapArm.position.set(owX + 2.2, 1.35, 0.1);
        group.add(wrapArm);
        wrapRingMesh = new THREE.Mesh(
            new THREE.TorusGeometry(0.78, 0.045, 18, 72),
            new THREE.MeshStandardMaterial({ color: 0x7dd3fc, roughness: 0.12, metalness: 0.85, transparent: true, opacity: 0.7 })
        );
        wrapRingMesh.rotation.x = Math.PI / 2;
        wrapRingMesh.position.set(owX, 0.55, 0);
        group.add(wrapRingMesh);
        buildStation(group, owX, 0, -2.4, idleMat);

        // 5. Buffer R1/R2
        [11, 13].forEach(function (bx, idx) {
            const bMesh = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.13, 1.3, 22), mkMat(0x64748b, 0.35, 0.84));
            bMesh.rotation.x = Math.PI / 2;
            bMesh.position.set(bx, 0.68, 0);
            group.add(bMesh);
            if (idx === 0) bufR1Mesh = bMesh;
            else bufR2Mesh = bMesh;
        });

        bagMesh = (window.MaszynyPbrTextures && window.MaszynyPbrTextures.createProductBagMesh)
            ? window.MaszynyPbrTextures.createProductBagMesh(THREE, 0.50, 0.14, 0.34)
            : new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.26, 0.36), mkMat(0xfde68a, 0.72, 0.06));
        bagMesh.position.set(bagCurrentX, 0.96, 0.04);
        group.add(bagMesh);

        if (window.MaszynyPbrEnhancer) {
            window.MaszynyPbrEnhancer.enhanceScene({
                scene: scene,
                renderer: renderer,
                camera: camera,
                controls: controls,
                container: mount,
                floorWidth: 34,
                floorDepth: 14,
                floorCenterX: 1.5,
                floorY: 0.002
            });
        }

        bindCamButtons();
        animateLoop();
        window.addEventListener('resize', onResize);
    }

    function bindCamButtons() {
        const goTo = function (px, py, pz, tx, ty, tz) {
            camera.position.set(px, py, pz);
            if (controls) { controls.target.set(tx, ty, tz); controls.update(); }
        };
        const btnRot = document.getElementById('camRotate');
        if (btnRot) {
            btnRot.addEventListener('click', function () {
                autoRotate = !autoRotate;
                btnRot.classList.toggle('active-cam', autoRotate);
                if (controls) controls.autoRotate = autoRotate;
            });
        }
        const bind = function (id, fn) { const el = document.getElementById(id); if (el) el.addEventListener('click', fn); };
        bind('camIso', function () { goTo(3, 7, 13, 1, 1.2, 0); });
        bind('camTop', function () { goTo(1, 17, 0.1, 1, 0, 0); });
        bind('camFront', function () { goTo(1, 2.5, 13, 1, 1.2, 0); });
        bind('camReset', function () { autoRotate = false; if (controls) controls.autoRotate = false; goTo(3, 7, 13, 1, 1.2, 0); });
        bind('camClose', function () {
            const w = document.getElementById('sceneCanvasWrap');
            if (w) w.style.display = (w.style.display === 'none') ? '' : 'none';
        });
    }

    function onResize() {
        if (!renderer || !camera) return;
        const wrap = document.getElementById('sceneCanvasWrap');
        if (!wrap) return;
        const w = wrap.clientWidth || 1200;
        const h = wrap.clientHeight || 600;
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
    }

    function applyStationMode(idx, mode) {
        const mesh = stationMeshes[idx];
        const lamp = stationLamps[idx];
        if (!mesh || !lamp) return;
        const palette = {
            ok: [0x22c55e, 0x052e16, 0.75],
            warn: [0xf59e0b, 0x5d3a00, 0.6],
            off: [0xef4444, 0x5e0808, 0.7],
            idle: [0x0ea5e9, 0x023854, 0.5]
        };
        const cfg = palette[mode] || palette.idle;
        mesh.material = mkMat(cfg[0], 0.34, 0.48, cfg[1], 0.3);
        lamp.color.setHex(cfg[0]);
        lamp.intensity = cfg[2];
    }

    function updateScene(st, pct, wrapPct, connected) {
        Object.assign(liveState, { pct: pct, wrapPct: wrapPct, st: st, connected: connected });
        applyStationMode(0, statusCode(st.pakowaczka_status));
        applyStationMode(1, st.obracak_aktywny ? 'ok' : 'idle');
        applyStationMode(2, (st.popychacz_aktywny || Number(st.warstwa || 0) > 0) ? 'ok' : 'idle');
        applyStationMode(3, (st.oproznianie || st.sygnal_start_owijarki) ? 'ok' : 'idle');
        const r1 = Boolean(st.rolki1zajete);
        const r2 = Boolean(st.rolki2zajete);
        if (bufR1Mesh) bufR1Mesh.material.color.setHex(r1 ? 0xf59e0b : 0x64748b);
        if (bufR2Mesh) bufR2Mesh.material.color.setHex(r2 ? 0xf59e0b : 0x64748b);
        bagTargetX = -8.2 + clamp(pct / 100, 0, 1) * 14.8;
        wrapRingTargetY = 0.55 + clamp(wrapPct / 100, 0, 1) * 1.3;
        setText('hPak', st.pakowaczka_status || 'IDLE');
        setText('hObr', st.obracak_aktywny ? 'PRACA' : 'IDLE');
        setText('hPal', (st.popychacz_aktywny || Number(st.warstwa || 0) > 0) ? ('W:' + (st.warstwa || 0) + ' B:' + (st.worek_na_warstwie || 0)) : 'IDLE');
        setText('hOwi', st.owijarka_status || 'IDLE');
        setText('hBuf', (r1 ? 'R1' : '-') + ' / ' + (r2 ? 'R2' : '-') + (st.buforPelny ? ' PEŁNY' : ''));
        setText('hWrap', Number(wrapPct || 0).toFixed(1) + '%');
    }

    function animateLoop() {
        if (!scene || !renderer || !camera) return;
        raf = requestAnimationFrame(animateLoop);
        const t = performance.now() * 0.001;
        const st = liveState.st || {};
        bagCurrentX = interpolate(bagCurrentX, bagTargetX, 0.04);
        if (bagMesh) bagMesh.position.x = bagCurrentX;
        if (palletGroup) {
            const wn = clamp(liveState.wrapPct / 100, 0, 1);
            palletGroup.position.x = interpolate(palletGroup.position.x, 1 + wn * 6.5, 0.035);
            palletGroup.position.y = interpolate(palletGroup.position.y, 0.64 + clamp(liveState.pct / 100, 0, 1) * 0.5, 0.04);
        }
        if (turnerDisc && st.obracak_aktywny) turnerDisc.rotation.y += 0.09;
        wrapRingCurrentY = interpolate(wrapRingCurrentY, wrapRingTargetY, 0.06);
        if (wrapRingMesh) {
            wrapRingMesh.position.y = wrapRingCurrentY;
            wrapRingMesh.rotation.z += 0.11;
            if (palletGroup) wrapRingMesh.position.x = palletGroup.position.x;
        }
        if (wrapArm) {
            const wrapping = liveState.wrapPct > 2 && liveState.wrapPct < 98;
            wrapArm.position.y = 1.35 + (wrapping ? Math.sin(t * 2.8) * 0.18 : 0);
        }
        if (scene.userData.turntable && liveState.wrapPct > 2 && liveState.wrapPct < 98) {
            scene.userData.turntable.rotation.y += 0.012;
        }
        const rSpd = liveState.connected ? 0.08 : 0.015;
        trackRollers.forEach(function (r) { r.rotation.y += rSpd; });
        if (controls) controls.update();
        renderer.render(scene, camera);
    }

    function renderErrors(errors) {
        const box = document.getElementById('errorsBox');
        if (!box) return;
        if (!errors || !errors.length) {
            box.innerHTML = '<div class="kpi-sub">Brak błędów.</div>';
            return;
        }
        box.innerHTML = errors.slice(0, 6).map(function (e) {
            return '<div class="err-row"><strong>' + (e.timestamp_iso || '') + '</strong> ' + (e.message || e.description || 'Brak opisu') + '</div>';
        }).join('');
    }

    async function refreshLive() {
        try {
            const res = await fetch(apiUrl, { cache: 'no-store', credentials: 'same-origin' });
            const json = await res.json();
            if (!json || !json.success) return;
            const conn = json.broker || {}, order = json.order || {}, kpi = json.kpi || {}, st = json.line_state || {};
            const connected = Boolean(conn.is_connected);
            const dot = document.getElementById('connDot');
            if (dot) dot.className = connected ? 'dot ok' : 'dot';
            setText('connText', connected ? 'MQTT ONLINE' : 'MQTT OFFLINE');
            setText('orderId', order.plan_id || '-');
            setText('orderProduct', order.product_name || '-');
            setText('orderBatch', order.batch_number || '-');
            setText('kpiBpm', Number(kpi.wydajnosc_bpm || 0).toFixed(1));
            setText('kpiTph', Number(kpi.ton_per_hour || 0).toFixed(2));
            setText('kpiPacked', kpi.ulozone_worki || 0);
            setText('kpiTarget', kpi.target_worki_na_palete || 0);
            setText('kpiProgress', Number(kpi.postep_palety_percent || 0).toFixed(1));
            setText('kpiBags', kpi.worki_licznik_global || 0);
            setText('kpiPallets', kpi.palety_licznik_global || 0);
            setText('kpiMsgs', conn.messages_total || 0);
            setText('topicsCount', (conn.topics_seen || []).length);
            setText('ageSec', conn.time_since_update_sec || 0);
            setText('lastTs', json.timestamp_iso || '-');
            updateScene(st, Number(kpi.postep_palety_percent || 0), Number(st.owijanie_postep_percent || 0), connected);
            renderErrors(json.recent_errors || []);
        } catch (err) {
            const dot = document.getElementById('connDot');
            if (dot) dot.className = 'dot';
            setText('connText', 'Błąd odświeżania');
        }
    }

    setTimeout(buildScene, 200);
    setTimeout(onResize, 350);
    const pollTimer = setInterval(refreshLive, 3000);
    refreshLive();
    window.addEventListener('beforeunload', function () {
        clearInterval(pollTimer);
        if (raf) cancelAnimationFrame(raf);
        if (renderer) renderer.dispose();
    });
})();
