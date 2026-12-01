/* 3D Slip-Sheet Feeder Magazine & Vacuum Suction Arm (5cm clearance above stack) */
(function () {
    'use strict';

    const CLEARANCE_ABOVE_STACK_M = 0.05;
    const CYCLE_DURATION_SEC = 4.2;

    let state = null;
    let lastPalletCount = null;
    let lastPalletFeeding = false;

    function interpolate(a, b, t) {
        return a + (b - a) * Math.max(0, Math.min(1, t));
    }

    function buildFeeder(params) {
        if (typeof THREE === 'undefined' || !params || !params.parentGroup) return;

        const parent = params.parentGroup;
        const x = params.slipPalletX;
        const trackZ = params.trackZ;
        const halfRailZ = params.halfRailZ;
        const pLength = params.pLength;
        const pWidth = params.pWidth;
        const steelMat = params.steelMat;
        const yellowMat = params.yellowMat;
        const chromeMat = params.chromeMat;

        const sheetW = pLength - 0.04;
        const sheetD = pWidth - 0.04;
        const feederZ = trackZ - halfRailZ - (pWidth / 2) - 0.22;
        const baseTopY = 0.16;
        const stackHeight = 0.44;
        const stackTopY = baseTopY + stackHeight; // 0.60m
        const restCupBottomY = stackTopY + CLEARANCE_ABOVE_STACK_M; // 0.65m (5cm above stack)
        const palletTopY = 0.083 + 0.144; // 0.227m (roller top 0.083m + pallet 0.144m)
        const travelCupBottomY = 0.96;
        const beamY = 1.48;

        const feederGroup = new THREE.Group();
        feederGroup.name = 'slipSheetFeederGroup';
        parent.add(feederGroup);

        const texApi = window.MaszynyPbrTextures;
        const cardboardMat = (texApi && texApi.createGrayCardboardMaterial)
            ? texApi.createGrayCardboardMaterial(THREE)
            : new THREE.MeshStandardMaterial({
                color: 0x8b929a,
                roughness: 0.94,
                metalness: 0.02
            });
        const rubberCupMat = new THREE.MeshStandardMaterial({
            color: 0x1e293b,
            roughness: 0.85,
            metalness: 0.08
        });
        const ledMat = new THREE.MeshStandardMaterial({
            color: 0x38bdf8,
            emissive: 0x0284c7,
            emissiveIntensity: 0.5,
            roughness: 0.3
        });

        // 1. Slip-Sheet Magazine Pedestal & Side Guide Posts
        const baseMesh = new THREE.Mesh(
            new THREE.BoxGeometry(sheetW + 0.08, baseTopY, sheetD + 0.08),
            steelMat
        );
        baseMesh.position.set(x, baseTopY / 2, feederZ);
        baseMesh.castShadow = true;
        baseMesh.receiveShadow = true;
        feederGroup.add(baseMesh);

        const guideGeo = new THREE.BoxGeometry(0.035, 0.72, 0.035);
        const gx = (sheetW / 2) + 0.03;
        const gz = (sheetD / 2) + 0.03;
        [[-gx, -gz], [gx, -gz], [-gx, gz], [gx, gz]].forEach(function (pt) {
            const post = new THREE.Mesh(guideGeo, yellowMat);
            post.position.set(x + pt[0], 0.36, feederZ + pt[1]);
            post.castShadow = true;
            feederGroup.add(post);
        });

        // Layered Cardboard Slip-Sheet Stack
        const stackLayers = 14;
        const layerH = stackHeight / stackLayers;
        const layerGeo = new THREE.BoxGeometry(sheetW, layerH - 0.003, sheetD);
        for (let i = 0; i < stackLayers; i += 1) {
            const sheet = new THREE.Mesh(layerGeo, cardboardMat);
            sheet.position.set(x, baseTopY + (i + 0.5) * layerH, feederZ);
            sheet.castShadow = true;
            sheet.receiveShadow = true;
            feederGroup.add(sheet);
        }

        // 2. Cantilever Overhead Bridge (mounted behind the feeder, clear of palletizer columns)
        const rearSupportZ = feederZ - (sheetD / 2) - 0.14;
        const bridgeSpanZ = (trackZ + 0.16) - rearSupportZ;
        const bridgeMidZ = rearSupportZ + (bridgeSpanZ / 2);

        const rearColGeo = new THREE.BoxGeometry(0.06, beamY + 0.06, 0.06);
        [-0.56, 0.56].forEach(function (dx) {
            const col = new THREE.Mesh(rearColGeo, steelMat);
            col.position.set(x + dx, (beamY + 0.06) / 2, rearSupportZ);
            col.castShadow = true;
            feederGroup.add(col);

            const rail = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.07, bridgeSpanZ), yellowMat);
            rail.position.set(x + dx, beamY, bridgeMidZ);
            rail.castShadow = true;
            feederGroup.add(rail);
        });

        const rearTie = new THREE.Mesh(new THREE.BoxGeometry(1.18, 0.06, 0.06), steelMat);
        rearTie.position.set(x, beamY, rearSupportZ);
        feederGroup.add(rearTie);

        // 3. Moving Z-Carriage + Vertical Pneumatic Rod + Vacuum Suction Head
        const carriageGroup = new THREE.Group();
        carriageGroup.position.set(x, 0, feederZ);
        feederGroup.add(carriageGroup);

        const trolleyBar = new THREE.Mesh(new THREE.BoxGeometry(1.22, 0.06, 0.12), steelMat);
        trolleyBar.position.set(0, beamY - 0.03, 0);
        carriageGroup.add(trolleyBar);

        const ledBeacon = new THREE.Mesh(new THREE.CylinderGeometry(0.028, 0.028, 0.05, 12), ledMat);
        ledBeacon.position.set(0, beamY + 0.03, 0);
        carriageGroup.add(ledBeacon);

        // Telescopic rod connecting carriage (beamY) down to suction head
        const rodMesh = new THREE.Mesh(new THREE.CylinderGeometry(0.022, 0.022, 1.0, 14), chromeMat);
        carriageGroup.add(rodMesh);

        // Suction Head Group (origin Y = bottom tip of suction cups)
        const headGroup = new THREE.Group();
        carriageGroup.add(headGroup);

        const frameBarX = new THREE.Mesh(new THREE.BoxGeometry(0.66, 0.035, 0.045), chromeMat);
        frameBarX.position.set(0, 0.055, 0);
        headGroup.add(frameBarX);

        [-0.28, 0.28].forEach(function (cx) {
            const subBarZ = new THREE.Mesh(new THREE.BoxGeometry(0.035, 0.03, 0.50), chromeMat);
            subBarZ.position.set(cx, 0.055, 0);
            headGroup.add(subBarZ);
        });

        const cupGeo = new THREE.CylinderGeometry(0.018, 0.038, 0.04, 14);
        [[-0.28, -0.20], [0.28, -0.20], [-0.28, 0.20], [0.28, 0.20]].forEach(function (pt) {
            const cup = new THREE.Mesh(cupGeo, rubberCupMat);
            cup.position.set(pt[0], 0.02, pt[1]);
            cup.castShadow = true;
            headGroup.add(cup);
        });

        // Sheet carried under suction cups
        const carriedSheet = new THREE.Mesh(new THREE.BoxGeometry(sheetW, 0.008, sheetD), cardboardMat);
        carriedSheet.position.set(0, -0.004, 0);
        carriedSheet.visible = false;
        carriedSheet.castShadow = true;
        headGroup.add(carriedSheet);

        // Placed slip sheet resting on intermediate pallet
        const placedSheet = new THREE.Mesh(new THREE.BoxGeometry(sheetW, 0.008, sheetD), cardboardMat);
        placedSheet.position.set(x, palletTopY + 0.004, trackZ);
        placedSheet.castShadow = true;
        placedSheet.visible = true;
        feederGroup.add(placedSheet);

        state = {
            carriageGroup: carriageGroup,
            headGroup: headGroup,
            rodMesh: rodMesh,
            carriedSheet: carriedSheet,
            placedSheet: placedSheet,
            ledMat: ledMat,
            feederZ: feederZ,
            trackZ: trackZ,
            stackTopY: stackTopY,
            restCupBottomY: restCupBottomY,
            travelCupBottomY: travelCupBottomY,
            palletTopY: palletTopY,
            beamY: beamY,
            isFeeding: false,
            cycleElapsed: 0
        };

        applyArmPose(feederZ, restCupBottomY, false);
    }

    function applyArmPose(zPos, cupBottomY, vacuumOn) {
        if (!state) return;
        state.carriageGroup.position.z = zPos;
        state.headGroup.position.y = cupBottomY;

        const rodTopY = state.beamY - 0.04;
        const rodBotY = cupBottomY + 0.07;
        const rodLen = Math.max(0.08, rodTopY - rodBotY);
        state.rodMesh.scale.y = rodLen;
        state.rodMesh.position.y = rodBotY + (rodLen / 2);

        state.carriedSheet.visible = Boolean(vacuumOn);
        state.ledMat.color.setHex(vacuumOn ? 0x10b981 : 0x38bdf8);
        state.ledMat.emissive.setHex(vacuumOn ? 0x059669 : 0x0284c7);
    }

    function triggerFeedCycle() {
        if (!state || state.isFeeding) return;
        state.isFeeding = true;
        state.cycleElapsed = 0;
        state.placedSheet.visible = false;
    }

    function update(deltaSec) {
        if (!state || !state.isFeeding) return;
        const dt = Math.min(0.05, Math.max(0.001, deltaSec || 0.016));
        state.cycleElapsed += dt;
        const p = Math.min(1, state.cycleElapsed / CYCLE_DURATION_SEC);

        if (p < 0.15) {
            const t = p / 0.15;
            applyArmPose(state.feederZ, interpolate(state.restCupBottomY, state.stackTopY + 0.008, t), false);
        } else if (p < 0.35) {
            const t = (p - 0.15) / 0.20;
            applyArmPose(state.feederZ, interpolate(state.stackTopY + 0.008, state.travelCupBottomY, t), true);
        } else if (p < 0.60) {
            const t = (p - 0.35) / 0.25;
            applyArmPose(interpolate(state.feederZ, state.trackZ, t), state.travelCupBottomY, true);
        } else if (p < 0.78) {
            const t = (p - 0.60) / 0.18;
            applyArmPose(state.trackZ, interpolate(state.travelCupBottomY, state.palletTopY + 0.012, t), true);
        } else if (p < 0.88) {
            state.placedSheet.visible = true;
            const t = (p - 0.78) / 0.10;
            applyArmPose(state.trackZ, interpolate(state.palletTopY + 0.012, state.travelCupBottomY, t), false);
        } else if (p < 1.0) {
            const t = (p - 0.88) / 0.12;
            const zPos = interpolate(state.trackZ, state.feederZ, Math.min(1, t * 1.4));
            const yPos = interpolate(state.travelCupBottomY, state.restCupBottomY, t);
            applyArmPose(zPos, yPos, false);
        } else {
            state.placedSheet.visible = true;
            applyArmPose(state.feederZ, state.restCupBottomY, false);
            state.isFeeding = false;
        }
    }

    window.addEventListener('maszyny:telemetry', function (event) {
        const data = event && event.detail;
        const pal = (data && data.machines && data.machines.palletizer) || {};
        const count = Number(pal.counter_pallets || 0);
        const feeding = Boolean(pal.pallet_feeding || pal.podawaniePalety);

        if (lastPalletCount !== null && count > lastPalletCount) {
            triggerFeedCycle();
        } else if (feeding && !lastPalletFeeding) {
            triggerFeedCycle();
        }
        lastPalletCount = count;
        lastPalletFeeding = feeding;
    });

    window.MaszynySlipSheetFeeder = {
        build: buildFeeder,
        update: update,
        triggerFeedCycle: triggerFeedCycle
    };
})();
