/* Live 3D Production Simulation: 5 BPM (4 on belt, turner -> pusher -> split plates -> 4-bag layer drop) */
(function () {
    'use strict';

    const SPAWN_INTERVAL_SEC = 12.0;   // 5 bags/min = 1 new bag every 12.0s
    const TRANSIT_DURATION_SEC = 60.0; // 4 bags on belts + 5th entering turner/pusher
    const DROP_CYCLE_SEC = 2.4;        // Split plates open -> 4 bags drop -> plates close
    const TARGET_BPM = 5.0;
    const BAG_WEIGHT_KG = 20.0;        // 50 bags x 20 kg = 1 000 kg (1.00 t)
    const BAGS_PER_LAYER = 4;
    const FULL_LAYERS = 12;
    const TOP_BAGS = 2;
    const TOTAL_PALLET_BAGS = (FULL_LAYERS * BAGS_PER_LAYER) + TOP_BAGS;

    const CONVEYOR_Z = -0.78;
    const PLATE_CENTER_Z = 0.18;
    const PLATE_Y = 1.84;
    const INCLINE_ANGLE = 0.796;

    // 4-bag Pinwheel placement order matching numbered photo (front row 1,2 pushed first -> back row 3,4):
    // 1: Bottom-Right horizontal (front -X), 2: Bottom-Left vertical (front -Z),
    // 3: Top-Right vertical (front +Z), 4: Top-Left horizontal (front +X)
    const LAYER_SLOTS = [
        { x: 0.17, z: PLATE_CENTER_Z + 0.26, rotY: Math.PI },
        { x: -0.26, z: PLATE_CENTER_Z + 0.17, rotY: Math.PI / 2 },
        { x: 0.26, z: PLATE_CENTER_Z - 0.17, rotY: -Math.PI / 2 },
        { x: -0.17, z: PLATE_CENTER_Z - 0.26, rotY: 0 }
    ];
    const TOP_SLOTS = [
        { x: -0.22, z: PLATE_CENTER_Z, rotY: Math.PI / 2 },
        { x: 0.22, z: PLATE_CENTER_Z, rotY: -Math.PI / 2 }
    ];

    let isRunning = false;
    let sceneRef = null;
    let partsRef = null;
    let bagsGroup = null;
    let bagTexture = null;
    let activeBags = [];
    let plateBags = [];
    let dropAnim = null;
    let spawnTimer = 0;
    let lastFrameTs = 0;
    let lastTelemetryPushTs = 0;

    let sim = {
        counterGlobal: 0,
        counterLocal: 0,
        rejectCount: 0,
        palletsDone: 0,
        stackedBagsOnPallet: 0,
        reservedBagCount: 0,
        lastWeightKg: 20.02,
        rejectFlapUntilTs: 0,
        emptyingUntilTs: 0
    };

    function smoothStep(t) {
        const c = Math.max(0, Math.min(1, t));
        return c * c * (3 - 2 * c);
    }

    function interpolate(a, b, t) {
        return a + (b - a) * Math.max(0, Math.min(1, t));
    }

    function createProductBagMesh() {
        if (window.MaszynyPbrTextures && window.MaszynyPbrTextures.createProductBagMesh) {
            return window.MaszynyPbrTextures.createProductBagMesh(THREE, 0.50, 0.11, 0.33);
        }
        return new THREE.Mesh(
            new THREE.BoxGeometry(0.50, 0.11, 0.33),
            new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.78 })
        );
    }

    function ensureGroup(scene) {
        if (!scene || typeof THREE === 'undefined') return;
        sceneRef = scene;
        if (bagsGroup) return;
        bagsGroup = new THREE.Group();
        bagsGroup.name = 'simConveyorBagsGroup';
        scene.add(bagsGroup);
    }

    function clearAllMeshes() {
        activeBags.forEach(function (item) {
            if (bagsGroup && item.mesh) bagsGroup.remove(item.mesh);
        });
        plateBags.forEach(function (mesh) {
            if (bagsGroup && mesh) bagsGroup.remove(mesh);
        });
        if (dropAnim && dropAnim.meshes) {
            dropAnim.meshes.forEach(function (mesh) {
                if (bagsGroup && mesh) bagsGroup.remove(mesh);
            });
        }
        activeBags = [];
        plateBags = [];
        dropAnim = null;
        resetMechanismParts();
    }

    function resetMechanismParts() {
        if (!partsRef) return;
        if (partsRef.turnerClamp) partsRef.turnerClamp.rotation.y = 0;
        if (partsRef.pusherPaddle) partsRef.pusherPaddle.position.z = CONVEYOR_Z - 0.16;
        if (partsRef.upperPlateLeft) partsRef.upperPlateLeft.position.x = -0.25;
        if (partsRef.upperPlateRight) partsRef.upperPlateRight.position.x = 0.25;
    }

    function reserveNextBagSlot() {
        const idxInPallet = sim.reservedBagCount % TOTAL_PALLET_BAGS;
        sim.reservedBagCount += 1;
        const isTopLayer = idxInPallet >= (FULL_LAYERS * BAGS_PER_LAYER);
        const slots = isTopLayer ? TOP_SLOTS : LAYER_SLOTS;
        const slotIdx = isTopLayer
            ? (idxInPallet - (FULL_LAYERS * BAGS_PER_LAYER))
            : (idxInPallet % BAGS_PER_LAYER);
        return { slot: slots[slotIdx], maxInLayer: slots.length };
    }

    function spawnBag(initialAgeSec) {
        if (!bagsGroup) return;
        const mesh = createProductBagMesh();
        bagsGroup.add(mesh);
        const age = initialAgeSec || 0;
        activeBags.push({
            mesh: mesh,
            ageSec: age,
            weighed: age > 22,
            rejected: false,
            targetSlot: null
        });
        if (age === 0) {
            sim.counterGlobal += 1;
            sim.counterLocal += 1;
        }
    }

    function positionBagAlongConveyor(item) {
        const p = Math.max(0, Math.min(1, item.ageSec / TRANSIT_DURATION_SEC));
        const mesh = item.mesh;

        if (p < 0.05) {
            const t = p / 0.05;
            mesh.position.set(-6.20, interpolate(0.95, 0.44, t), CONVEYOR_Z);
            mesh.rotation.set(0, 0, 0);
        } else if (p < 0.14) {
            const t = (p - 0.05) / 0.09;
            mesh.position.set(interpolate(-6.20, -5.15, t), 0.44, CONVEYOR_Z);
            mesh.rotation.set(0, 0, 0);
        } else if (p < 0.36) {
            const t = (p - 0.14) / 0.22;
            const bx = interpolate(-5.15, -3.75, t);
            const by = interpolate(0.375, 1.805, t);
            const normalOffset = 0.085;
            mesh.position.set(
                bx - Math.sin(INCLINE_ANGLE) * normalOffset,
                by + Math.cos(INCLINE_ANGLE) * normalOffset,
                CONVEYOR_Z
            );
            mesh.rotation.set(0, 0, INCLINE_ANGLE);
        } else if (p < 0.56) {
            const t = (p - 0.36) / 0.20;
            if (!item.weighed && t > 0.35) {
                item.weighed = true;
                const isReject = (sim.counterGlobal > 0 && sim.counterGlobal % 12 === 0);
                item.rejected = isReject;
                sim.lastWeightKg = isReject
                    ? Number((19.42 + Math.random() * 0.20).toFixed(2))
                    : Number((19.90 + Math.random() * 0.20).toFixed(2));
                if (isReject) {
                    sim.rejectCount += 1;
                    sim.rejectFlapUntilTs = Date.now() + 2400;
                }
            }
            if (item.rejected && t > 0.45) {
                const rt = (t - 0.45) / 0.55;
                mesh.position.set(-2.85, interpolate(1.87, 0.35, rt), interpolate(CONVEYOR_Z, CONVEYOR_Z - 0.72, rt));
                mesh.rotation.set(-rt * 1.1, 0, 0);
            } else {
                mesh.position.set(interpolate(-3.75, -1.95, t), 1.875, CONVEYOR_Z);
                mesh.rotation.set(0, 0, 0);
            }
        } else if (item.rejected) {
            mesh.visible = false;
        } else if (p < 0.86) {
            // Approach turner (-1.05), rotate ONLY if targetSlot.rotY !== 0, then advance to pusher X
            if (!item.targetSlot) {
                const reserved = reserveNextBagSlot();
                item.targetSlot = reserved.slot;
                item.maxInLayer = reserved.maxInLayer;
            }
            const targetRot = item.targetSlot.rotY;
            if (targetRot === 0) {
                // Bag goes straight through without stopping at turner
                const t = (p - 0.56) / 0.30;
                mesh.position.set(interpolate(-1.95, item.targetSlot.x, t), 1.875, CONVEYOR_Z);
                mesh.rotation.set(0, 0, 0);
            } else if (p < 0.66) {
                const t = (p - 0.56) / 0.10;
                mesh.position.set(interpolate(-1.95, -1.05, t), 1.875, CONVEYOR_Z);
                mesh.rotation.set(0, 0, 0);
            } else if (p < 0.75) {
                const t = smoothStep((p - 0.66) / 0.09);
                mesh.position.set(-1.05, 1.875, CONVEYOR_Z);
                mesh.rotation.set(0, t * targetRot, 0);
            } else {
                const t = (p - 0.75) / 0.11;
                mesh.position.set(interpolate(-1.05, item.targetSlot.x, t), 1.875, CONVEYOR_Z);
                mesh.rotation.set(0, targetRot, 0);
            }
        } else {
            // Pusher stroke (t: 0..0.70) pushes bag onto split plate; retract (t: 0.70..1.0) leaves bag in slot
            if (!item.targetSlot) {
                const reserved = reserveNextBagSlot();
                item.targetSlot = reserved.slot;
                item.maxInLayer = reserved.maxInLayer;
            }
            const t = (p - 0.86) / 0.14;
            const s = t < 0.70 ? smoothStep(t / 0.70) : 1.0;
            mesh.position.set(
                item.targetSlot.x,
                interpolate(1.875, PLATE_Y, s),
                interpolate(CONVEYOR_Z, item.targetSlot.z, s)
            );
            mesh.rotation.set(0, item.targetSlot.rotY, 0);
        }
    }

    function driveTurnerAndPusher() {
        if (!partsRef) return;

        let turnerAngle = 0;
        let pusherZ = CONVEYOR_Z - 0.16;

        activeBags.forEach(function (item) {
            if (item.rejected || !item.targetSlot) return;
            const p = item.ageSec / TRANSIT_DURATION_SEC;
            const targetRot = item.targetSlot.rotY;

            // Turner rotates ONLY when gripping a bag that needs rotation (targetRot !== 0)
            if (targetRot !== 0) {
                if (p >= 0.66 && p < 0.75) {
                    turnerAngle = smoothStep((p - 0.66) / 0.09) * targetRot;
                } else if (p >= 0.75 && p < 0.80) {
                    turnerAngle = (1 - smoothStep((p - 0.75) / 0.05)) * targetRot;
                }
            }

            // Pusher paddle touches the exact rear edge of the bag during push (0..0.70), then retracts (0.70..1.0)
            if (p >= 0.86 && p <= 1.0) {
                const t = (p - 0.86) / 0.14;
                const halfBagZ = (Math.abs(Math.sin(targetRot)) > 0.5) ? 0.25 : 0.165;
                const endPusherZ = item.targetSlot.z - halfBagZ - 0.025;
                if (t < 0.70) {
                    const s = smoothStep(t / 0.70);
                    const bagZ = interpolate(CONVEYOR_Z, item.targetSlot.z, s);
                    pusherZ = Math.max(pusherZ, bagZ - halfBagZ - 0.025);
                } else {
                    const rt = smoothStep((t - 0.70) / 0.30);
                    pusherZ = Math.max(pusherZ, interpolate(endPusherZ, CONVEYOR_Z - 0.16, rt));
                }
            }
        });

        if (partsRef.turnerClamp) partsRef.turnerClamp.rotation.y = turnerAngle;
        if (partsRef.pusherPaddle) partsRef.pusherPaddle.position.z = pusherZ;
    }

    function startLayerDrop() {
        const count = plateBags.length;
        dropAnim = {
            elapsed: 0,
            meshes: plateBags.slice(),
            count: count,
            committed: false
        };
        plateBags = [];
    }

    function updateLayerDrop(dt) {
        if (!dropAnim) return;
        dropAnim.elapsed += dt;
        const p = Math.min(1, dropAnim.elapsed / DROP_CYCLE_SEC);

        if (p < 0.34) {
            // 1. Split plates slide open smoothly (-0.25 -> -0.62 / +0.25 -> +0.62)
            const t = smoothStep(p / 0.34);
            if (partsRef && partsRef.upperPlateLeft) partsRef.upperPlateLeft.position.x = interpolate(-0.25, -0.62, t);
            if (partsRef && partsRef.upperPlateRight) partsRef.upperPlateRight.position.x = interpolate(0.25, 0.62, t);
        } else if (p < 0.64) {
            // 2. All 4 bags drop together onto the pallet
            const t = smoothStep((p - 0.34) / 0.30);
            const dropY = interpolate(PLATE_Y, 1.54, t);
            dropAnim.meshes.forEach(function (mesh) {
                mesh.position.y = dropY;
            });
        } else if (p < 1.0) {
            // 3. Commit full layer to pallet -> elevator lowers by 1 layer & split plates close
            if (!dropAnim.committed) {
                dropAnim.committed = true;
                dropAnim.meshes.forEach(function (mesh) {
                    if (bagsGroup) bagsGroup.remove(mesh);
                });
                sim.stackedBagsOnPallet += dropAnim.count;
                if (sim.stackedBagsOnPallet >= TOTAL_PALLET_BAGS) {
                    sim.stackedBagsOnPallet = 0;
                    sim.palletsDone += 1;
                    sim.emptyingUntilTs = Date.now() + 7500;
                    if (window.MaszynyPalletDispenser) {
                        window.MaszynyPalletDispenser.triggerDispenseCycle();
                    }
                }
                pushTelemetry();
            }
            const t = smoothStep((p - 0.64) / 0.36);
            if (partsRef && partsRef.upperPlateLeft) partsRef.upperPlateLeft.position.x = interpolate(-0.62, -0.25, t);
            if (partsRef && partsRef.upperPlateRight) partsRef.upperPlateRight.position.x = interpolate(0.62, 0.25, t);
        } else {
            if (partsRef && partsRef.upperPlateLeft) partsRef.upperPlateLeft.position.x = -0.25;
            if (partsRef && partsRef.upperPlateRight) partsRef.upperPlateRight.position.x = 0.25;
            dropAnim = null;
        }
    }

    function onBagArrivedOnPlate(item) {
        if (item.rejected) {
            if (bagsGroup && item.mesh) bagsGroup.remove(item.mesh);
            return;
        }

        const slot = item.targetSlot || LAYER_SLOTS[plateBags.length % BAGS_PER_LAYER];
        const maxInLayer = item.maxInLayer || BAGS_PER_LAYER;
        item.mesh.position.set(slot.x, PLATE_Y, slot.z);
        item.mesh.rotation.set(0, slot.rotY, 0);
        plateBags.push(item.mesh);

        if (plateBags.length >= maxInLayer && !dropAnim) {
            startLayerDrop();
        }
        pushTelemetry();
    }

    function buildTelemetryPayload() {
        const now = Date.now();
        const emptying = now < sim.emptyingUntilTs;
        const rejectOpen = now < sim.rejectFlapUntilTs;
        const completedLayers = Math.floor(sim.stackedBagsOnPallet / BAGS_PER_LAYER);
        const totalDisplayBags = sim.stackedBagsOnPallet + plateBags.length;
        const pct = Math.min(100, (totalDisplayBags / TOTAL_PALLET_BAGS) * 100);
        const inTol = sim.lastWeightKg >= 19.75 && sim.lastWeightKg <= 20.25;

        const jawsClosed = activeBags.some(function (b) { return b.ageSec < 1.6; });
        const turnerActive = activeBags.some(function (b) { return !b.rejected && b.ageSec >= 39 && b.ageSec < 46; });
        const pusherActive = activeBags.some(function (b) { return !b.rejected && b.ageSec >= 51; });
        const bagOnScale = activeBags.some(function (b) { return b.ageSec >= 22 && b.ageSec < 31; });

        return {
            broker: {
                is_connected: true,
                messages_total: sim.counterGlobal * 4 + 20,
                time_since_update_sec: 0
            },
            machines: {
                bagger: {
                    status: 'PRACA (SYM 5 BPM)',
                    is_running: true,
                    bpm: TARGET_BPM,
                    tons_per_hour: (TARGET_BPM * 60 * BAG_WEIGHT_KG) / 1000,
                    counter_global: sim.counterGlobal,
                    counter_local: sim.counterLocal,
                    recipe_name: 'AGRO 20kg • 12W×4 + 2 = 1.00 t',
                    jaws_closed: jawsClosed
                },
                checkweigher: {
                    current_weight_kg: sim.lastWeightKg,
                    min_tolerance_kg: 19.75,
                    max_tolerance_kg: 20.25,
                    is_in_tolerance: inTol,
                    reject_count_total: sim.rejectCount,
                    reject_flap_open: rejectOpen,
                    bag_on_scale: bagOnScale
                },
                palletizer: {
                    status: emptying ? 'OPRÓŻNIANIE' : 'PRACA (SYM)',
                    is_running: true,
                    // 1-indexed active layer so rebuild3dBags renders all completedLayers (current_layer - 1) on the pallet!
                    current_layer: completedLayers + 1,
                    total_layers: FULL_LAYERS,
                    current_bag_on_layer: plateBags.length,
                    bags_per_layer: BAGS_PER_LAYER,
                    accumulated_bags: totalDisplayBags,
                    progress_percent: pct,
                    counter_pallets: sim.palletsDone,
                    emptying: emptying,
                    turner_active: turnerActive,
                    pusher_active: pusherActive,
                    pallet_feeding: emptying
                },
                wrapper: {
                    status: emptying ? 'OWIJANIE' : 'CZUWANIE',
                    progress_percent: emptying ? 45 : 0,
                    phase_code: emptying ? 'ASCENDING' : 'IDLE',
                    phase_label: emptying ? 'Owijanie palety 1.00 t' : 'Oczekiwanie na paletę',
                    top_sheet_applied: false,
                    top_sheet_active: false,
                    rotations_count: emptying ? 6 : 0,
                    carriage_height_percent: emptying ? 45 : 0,
                    roller1_occupied: false,
                    roller2_occupied: false,
                    buffer_full: false
                }
            },
            errors: [],
            logs: []
        };
    }

    function pushTelemetry() {
        const payload = buildTelemetryPayload();
        if (typeof window.renderMaszynyDashboard === 'function') {
            window.renderMaszynyDashboard(payload);
        } else {
            window.dispatchEvent(new CustomEvent('maszyny:telemetry', { detail: payload }));
        }
    }

    function update(nowMs) {
        if (!isRunning) return;
        const ts = nowMs || performance.now();
        const dt = lastFrameTs ? Math.min(0.1, (ts - lastFrameTs) / 1000) : 0.016;
        lastFrameTs = ts;

        spawnTimer += dt;
        if (spawnTimer >= SPAWN_INTERVAL_SEC) {
            spawnTimer -= SPAWN_INTERVAL_SEC;
            spawnBag(0);
            pushTelemetry();
        }

        const remaining = [];
        for (let i = 0; i < activeBags.length; i += 1) {
            const item = activeBags[i];
            item.ageSec += dt;
            if (item.ageSec >= TRANSIT_DURATION_SEC) {
                onBagArrivedOnPlate(item);
            } else {
                positionBagAlongConveyor(item);
                remaining.push(item);
            }
        }
        activeBags = remaining;

        driveTurnerAndPusher();
        updateLayerDrop(dt);

        if (ts - lastTelemetryPushTs >= 900) {
            lastTelemetryPushTs = ts;
            pushTelemetry();
        }
    }

    function updateToggleButton() {
        const btn = document.getElementById('btnSim5Bpm');
        if (!btn) return;
        btn.classList.toggle('active', isRunning);
        btn.innerHTML = isRunning
            ? '<span class="material-icons">stop_circle</span> STOP SYM (5 BPM)'
            : '<span class="material-icons">play_circle</span> SYM 5 BPM';
    }

    function toggle() {
        isRunning = !isRunning;
        window.__maszynySimActive = isRunning;
        lastFrameTs = performance.now();
        lastTelemetryPushTs = 0;
        clearAllMeshes();

        if (isRunning) {
            if (sceneRef) ensureGroup(sceneRef);
            sim.reservedBagCount = sim.stackedBagsOnPallet;
            spawnTimer = 0;
            [48.0, 36.0, 24.0, 12.0].forEach(function (age) {
                spawnBag(age);
            });
            spawnBag(0);
            activeBags.forEach(positionBagAlongConveyor);
            pushTelemetry();
        }
        updateToggleButton();
    }

    window.addEventListener('maszyny:sceneReady', function (event) {
        const detail = event && event.detail;
        if (detail && detail.kind === 'palletizer' && detail.scene) {
            partsRef = detail.parts || null;
            ensureGroup(detail.scene);
        }
    });

    window.MaszynyLiveSim = {
        toggle: toggle,
        update: update,
        isRunning: function () { return isRunning; }
    };
})();
