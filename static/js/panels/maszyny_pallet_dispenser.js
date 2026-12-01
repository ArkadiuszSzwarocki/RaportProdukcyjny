/* 3D Pallet Magazine Dispenser with 4 Side Claws (2 per side) & Roller Feed */
(function () {
    'use strict';

    const ROLLER_TOP_Y = 0.083; // Roller center 0.055 + radius 0.028
    const PALLET_HEIGHT_M = 0.144;
    const LIFT_HEIGHT_M = 0.090;
    const CYCLE_DURATION_SEC = 7.4;

    let state = null;
    let lastPalletCount = null;
    let lastPalletFeeding = false;

    function smoothStep(t) {
        const c = Math.max(0, Math.min(1, t));
        return c * c * (3 - 2 * c);
    }

    function interpolate(a, b, t) {
        return a + (b - a) * smoothStep(t);
    }

    function buildClawAssembly(THREE, sideSign, dispenserX, trackZ, dispHalfX, isIndustrial, clawMat, actuatorMat) {
        const group = new THREE.Group();
        const baseX = dispenserX + sideSign * (dispHalfX + 0.05);
        const carrierLenZ = isIndustrial ? 0.94 : 0.74;
        const pocketZ = isIndustrial ? 0.215 : 0.165;

        // Short-side lifting carriage bar running along Z
        const carrier = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.06, carrierLenZ), actuatorMat);
        carrier.position.set(baseX, 0, trackZ);
        carrier.castShadow = true;
        group.add(carrier);

        // Two steel lifting claws (pazury) per short side entering pallet pockets along X
        const claws = [];
        const clawGeo = new THREE.BoxGeometry(0.16, 0.032, 0.11);
        [-pocketZ, pocketZ].forEach(function (dz) {
            const claw = new THREE.Mesh(clawGeo, clawMat);
            claw.position.set(baseX - sideSign * 0.06, 0, trackZ + dz);
            claw.castShadow = true;
            group.add(claw);
            claws.push(claw);
        });

        return { group: group, claws: claws, baseX: baseX, sideSign: sideSign };
    }

    function buildDispenser(params) {
        if (typeof THREE === 'undefined' || !params || !params.parentGroup) return;

        const parent = params.parentGroup;
        const dispenserX = params.dispenserX;
        const slipPalletX = params.slipPalletX;
        const trackZ = params.trackZ;
        const dispHalfZ = params.dispHalfZ;
        const isIndustrial = params.isIndustrial;
        const createPalletMesh = params.createPalletMesh;
        const woodMat = params.woodMat;
        const yellowMat = params.yellowMat;
        const chromeMat = params.chromeMat;
        const rollerMeshes = params.rollerMeshes || [];

        const root = new THREE.Group();
        root.name = 'palletDispenserDynamicGroup';
        parent.add(root);

        // Bottom pallet (#1) resting squarely on top of steel rollers
        const bottomPallet = createPalletMesh(isIndustrial, woodMat);
        bottomPallet.position.set(dispenserX, ROLLER_TOP_Y, trackZ);
        root.add(bottomPallet);

        // Upper stack (pallets #2..#6) lifted by the 4 side claws
        const upperStackGroup = new THREE.Group();
        upperStackGroup.position.set(dispenserX, ROLLER_TOP_Y + PALLET_HEIGHT_M, trackZ);
        for (let idx = 0; idx < 5; idx += 1) {
            const stackPallet = createPalletMesh(isIndustrial, woodMat);
            stackPallet.position.set(0, idx * PALLET_HEIGHT_M, 0);
            upperStackGroup.add(stackPallet);
        }
        root.add(upperStackGroup);

        // Intermediate station pallet resting squarely on top of steel rollers
        const stationPallet = createPalletMesh(isIndustrial, woodMat);
        stationPallet.position.set(slipPalletX, ROLLER_TOP_Y, trackZ);
        root.add(stationPallet);

        // 2 claws on left short side (-X) and 2 claws on right short side (+X) at 2nd pallet height
        const dispHalfX = params.dispHalfX || 0.64;
        const clawBaseY = ROLLER_TOP_Y + PALLET_HEIGHT_M + 0.032;
        const leftClaws = buildClawAssembly(THREE, -1, dispenserX, trackZ, dispHalfX, isIndustrial, chromeMat, yellowMat);
        const rightClaws = buildClawAssembly(THREE, 1, dispenserX, trackZ, dispHalfX, isIndustrial, chromeMat, yellowMat);
        leftClaws.group.position.y = clawBaseY;
        rightClaws.group.position.y = clawBaseY;
        root.add(leftClaws.group, rightClaws.group);

        state = {
            dispenserX: dispenserX,
            slipPalletX: slipPalletX,
            rollerMeshes: rollerMeshes,
            bottomPallet: bottomPallet,
            upperStackGroup: upperStackGroup,
            stationPallet: stationPallet,
            leftClaws: leftClaws,
            rightClaws: rightClaws,
            clawBaseY: clawBaseY,
            isDispensing: false,
            cycleElapsed: 0,
            slipTriggered: false
        };

        applyPose(0, 0, dispenserX, true, true, 0);
    }

    function applyPose(stackOffsetY, clampRatio, bottomX, bottomVisible, stationVisible, clawExtraY) {
        if (!state) return;
        const baseStackY = ROLLER_TOP_Y + PALLET_HEIGHT_M;
        state.upperStackGroup.position.y = baseStackY + stackOffsetY;
        state.bottomPallet.visible = Boolean(bottomVisible);
        state.bottomPallet.position.set(bottomX, ROLLER_TOP_Y, state.bottomPallet.position.z);
        state.stationPallet.visible = Boolean(stationVisible);

        const clawY = state.clawBaseY + stackOffsetY + (clawExtraY || 0);
        state.leftClaws.group.position.y = clawY;
        state.rightClaws.group.position.y = clawY;

        // Slide claws inward along X into the 2nd pallet's short-side pockets
        const stroke = 0.10 * Math.max(0, Math.min(1, clampRatio));
        [state.leftClaws, state.rightClaws].forEach(function (side) {
            side.claws.forEach(function (claw) {
                claw.position.x = side.baseX - side.sideSign * (0.04 + stroke);
            });
        });
    }

    function spinRollers(deltaAngle) {
        if (!state || !state.rollerMeshes) return;
        // Spin each cylinder cleanly around its own cylindrical axis (local Y)
        state.rollerMeshes.forEach(function (roller) {
            roller.rotation.y += deltaAngle;
        });
    }

    function triggerDispenseCycle() {
        if (!state || state.isDispensing) return;
        state.isDispensing = true;
        state.cycleElapsed = 0;
        state.slipTriggered = false;
    }

    function update(deltaSec) {
        if (!state || !state.isDispensing) return;
        const dt = Math.min(0.05, Math.max(0.001, deltaSec || 0.016));
        state.cycleElapsed += dt;
        const p = Math.min(1, state.cycleElapsed / CYCLE_DURATION_SEC);

        if (p < 0.14) {
            // Phase 1: Claws engage slowly inward under 2nd pallet on stationary stack
            const t = p / 0.14;
            applyPose(0, smoothStep(t), state.dispenserX, true, false, 0);
        } else if (p < 0.38) {
            // Phase 2: Slowly lift upper stack (pallets #2..#6), freeing bottom pallet #1
            const t = (p - 0.14) / 0.24;
            applyPose(interpolate(0, LIFT_HEIGHT_M, t), 1, state.dispenserX, true, false, 0);
        } else if (p < 0.72) {
            // Phase 3: Rollers spin smoothly and convey bottom pallet #1 to slip-sheet station
            const t = (p - 0.38) / 0.34;
            const curX = interpolate(state.dispenserX, state.slipPalletX, t);
            applyPose(LIFT_HEIGHT_M, 1, curX, true, false, 0);
            spinRollers(0.12);
        } else if (p < 0.90) {
            // Phase 4: Pallet arrived at slip-sheet station -> trigger slip sheet & slowly lower stack onto rollers
            if (!state.slipTriggered) {
                state.slipTriggered = true;
                if (window.MaszynySlipSheetFeeder) {
                    window.MaszynySlipSheetFeeder.triggerFeedCycle();
                }
            }
            const t = (p - 0.72) / 0.18;
            // Lower upper stack smoothly all the way down onto the rollers (no snap!)
            const dropY = interpolate(LIFT_HEIGHT_M, -PALLET_HEIGHT_M, t);
            applyPose(dropY, 1, state.slipPalletX, false, true, 0);
        } else if (p < 1.0) {
            // Phase 5: Claws release and glide back up to 2nd pallet height
            const t = (p - 0.90) / 0.10;
            const release = 1 - smoothStep(Math.min(1, t * 2));
            const clawReturnY = interpolate(0, PALLET_HEIGHT_M, Math.max(0, (t - 0.3) / 0.7));
            applyPose(-PALLET_HEIGHT_M, release, state.slipPalletX, false, true, clawReturnY);
        } else {
            // Seamless reset: newly landed stack becomes the resting stack on rollers
            applyPose(0, 0, state.dispenserX, true, true, 0);
            state.isDispensing = false;
        }
    }

    window.addEventListener('maszyny:telemetry', function (event) {
        const data = event && event.detail;
        const pal = (data && data.machines && data.machines.palletizer) || {};
        const count = Number(pal.counter_pallets || 0);
        const feeding = Boolean(pal.pallet_feeding || pal.podawaniePalety);

        if (lastPalletCount !== null && count > lastPalletCount) {
            triggerDispenseCycle();
        } else if (feeding && !lastPalletFeeding) {
            triggerDispenseCycle();
        }
        lastPalletCount = count;
        lastPalletFeeding = feeding;
    });

    window.MaszynyPalletDispenser = {
        ROLLER_TOP_Y: ROLLER_TOP_Y,
        build: buildDispenser,
        update: update,
        triggerDispenseCycle: triggerDispenseCycle
    };
})();
