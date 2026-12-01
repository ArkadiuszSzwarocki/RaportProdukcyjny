/* Three.js PBR Studio Lighting, Industrial Floor & Clickable Stations Enhancer */
(function () {
    'use strict';

    function addIndustrialFloorAndSafetyZone(THREE, scene, width, depth, centerX, floorY) {
        const texApi = window.MaszynyPbrTextures;
        if (!texApi) return;

        const floorTex = texApi.createConcreteFloorTexture(THREE);
        const floorMat = new THREE.MeshStandardMaterial({
            map: floorTex,
            roughness: 0.86,
            metalness: 0.08
        });
        const floor = new THREE.Mesh(new THREE.PlaneGeometry(width, depth), floorMat);
        floor.rotation.x = -Math.PI / 2;
        floor.position.set(centerX, floorY, 0);
        floor.receiveShadow = true;
        floor.name = 'hmiIndustrialFloor';
        scene.add(floor);

        // Yellow/black BHP perimeter frame around machine zone
        const stripeTex = texApi.createHazardStripeTexture(THREE);
        const stripeMat = new THREE.MeshStandardMaterial({
            map: stripeTex,
            roughness: 0.55,
            metalness: 0.1
        });
        const zoneW = width * 0.78;
        const zoneD = depth * 0.62;
        const borderT = 0.09;
        const y = floorY + 0.004;

        [
            [zoneW, borderT, centerX, -zoneD / 2],
            [zoneW, borderT, centerX, zoneD / 2],
            [borderT, zoneD, centerX - zoneW / 2, 0],
            [borderT, zoneD, centerX + zoneW / 2, 0]
        ].forEach(function (spec) {
            const strip = new THREE.Mesh(new THREE.PlaneGeometry(spec[0], spec[1]), stripeMat);
            strip.rotation.x = -Math.PI / 2;
            strip.position.set(spec[2], y, spec[3]);
            scene.add(strip);
        });
    }

    function upgradeSceneMaterials(THREE, scene) {
        const texApi = window.MaszynyPbrTextures;
        const metalMap = texApi ? texApi.createBrushedMetalRoughnessMap(THREE) : null;
        if (!metalMap) return;

        scene.traverse(function (obj) {
            if (!obj.isMesh || !obj.material) return;
            const mat = obj.material;
            if (mat.isMeshStandardMaterial && mat.metalness >= 0.55 && !mat.roughnessMap) {
                mat.roughnessMap = metalMap;
                mat.roughness = Math.max(0.22, Math.min(mat.roughness, 0.48));
                mat.needsUpdate = true;
            }
        });
    }

    function attachStationPicker(THREE, config) {
        const container = config.container;
        const camera = config.camera;
        const controls = config.controls;
        const stations = config.stations || [];
        if (!container || !camera || stations.length === 0) return;

        const tooltip = document.createElement('div');
        tooltip.className = 'hmi-3d-tooltip';
        const parent = container.parentElement || container;
        if (parent) parent.appendChild(tooltip);

        const raycaster = new THREE.Raycaster();
        const pointer = new THREE.Vector2();
        const hitBoxes = [];

        stations.forEach(function (st) {
            const box = new THREE.Mesh(
                new THREE.BoxGeometry(st.size[0], st.size[1], st.size[2]),
                new THREE.MeshBasicMaterial({ visible: false })
            );
            box.position.set(st.pos[0], st.pos[1], st.pos[2]);
            box.userData.hmiStation = st;
            config.scene.add(box);
            hitBoxes.push(box);
        });

        let hideTimer = null;
        let downX = 0;
        let downY = 0;

        container.addEventListener('pointerdown', function (ev) {
            downX = ev.clientX;
            downY = ev.clientY;
        });

        function pickStation(ev) {
            const rect = container.getBoundingClientRect();
            pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
            pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
            raycaster.setFromCamera(pointer, camera);

            const hits = raycaster.intersectObjects(hitBoxes, false);
            return hits.length ? hits[0].object.userData.hmiStation : null;
        }

        function showTooltip(st) {
            tooltip.innerHTML =
                '<div class="hmi-3d-tooltip-title">' + st.label + '</div>' +
                '<div class="hmi-3d-tooltip-meta">' + st.desc + '</div>';
            tooltip.classList.add('is-visible');
            if (hideTimer) clearTimeout(hideTimer);
            hideTimer = setTimeout(function () {
                tooltip.classList.remove('is-visible');
            }, 3500);
        }

        // Pure single-click (no drag) shows info tooltip without moving user's camera
        container.addEventListener('click', function (ev) {
            if (Math.hypot(ev.clientX - downX, ev.clientY - downY) > 4) return;
            const st = pickStation(ev);
            if (st) showTooltip(st);
        });

        // Double-click focuses camera on the chosen station
        container.addEventListener('dblclick', function (ev) {
            const st = pickStation(ev);
            if (!st) return;
            if (controls && st.camPos && st.camTarget) {
                camera.position.set(st.camPos[0], st.camPos[1], st.camPos[2]);
                controls.target.set(st.camTarget[0], st.camTarget[1], st.camTarget[2]);
                controls.update();
            }
            showTooltip(st);
        });
    }

    function enhanceScene(config) {
        if (typeof THREE === 'undefined' || !config || !config.scene || !config.renderer) return;
        const scene = config.scene;
        const renderer = config.renderer;

        if (THREE.ACESFilmicToneMapping) {
            renderer.toneMapping = THREE.ACESFilmicToneMapping;
            renderer.toneMappingExposure = 1.12;
        }
        if (THREE.sRGBEncoding) {
            renderer.outputEncoding = THREE.sRGBEncoding;
        }

        if (!scene.fog) {
            scene.fog = new THREE.FogExp2(0x0b1120, 0.022);
        }

        // Studio Hemisphere & Rim Light
        const hemisphereLight = new THREE.HemisphereLight(0xdbeafe, 0x0f172a, 0.55);
        scene.add(hemisphereLight);

        const rim = new THREE.DirectionalLight(0x38bdf8, 0.35);
        rim.position.set(-6, 5, -6);
        scene.add(rim);

        if (config.addFloor !== false) {
            addIndustrialFloorAndSafetyZone(
                THREE,
                scene,
                config.floorWidth || 16,
                config.floorDepth || 8,
                config.floorCenterX || 0,
                config.floorY !== undefined ? config.floorY : -0.02
            );
        }

        upgradeSceneMaterials(THREE, scene);
        attachStationPicker(THREE, config);
    }

    window.MaszynyPbrEnhancer = { enhanceScene: enhanceScene };

    window.addEventListener('maszyny:sceneReady', function (event) {
        const detail = event && event.detail;
        if (!detail || !detail.scene || !detail.renderer) return;

        if (detail.kind === 'palletizer') {
            enhanceScene({
                scene: detail.scene,
                renderer: detail.renderer,
                camera: detail.camera,
                controls: detail.controls,
                container: document.getElementById('pallet3dCanvasContainer'),
                floorWidth: 16,
                floorDepth: 8,
                floorCenterX: -1.8,
                floorY: -0.015,
                stations: [
                    {
                        label: 'ST-00 Wagopakowaczka & Waga',
                        desc: 'Pakowanie 25 kg • Waga dynamiczna • Zrzut',
                        pos: [-6.0, 1.3, 0],
                        size: [2.2, 2.6, 2.0],
                        camPos: [-5.6, 2.8, 4.2],
                        camTarget: [-5.8, 1.1, 0]
                    },
                    {
                        label: 'ST-02 Paletyzator (Winda)',
                        desc: 'Układanie warstw • Obracak • Popychacz',
                        pos: [0.0, 1.4, 0],
                        size: [2.4, 2.8, 2.2],
                        camPos: [1.8, 3.0, 4.0],
                        camTarget: [0.0, 1.1, 0]
                    },
                    {
                        label: 'ST-03 Rolotok Wyjazdowy',
                        desc: 'Transfer gotowej palety do owijarki',
                        pos: [2.4, 0.8, 0],
                        size: [2.0, 1.6, 1.8],
                        camPos: [3.8, 2.6, 3.6],
                        camTarget: [2.2, 0.7, 0]
                    }
                ]
            });
        } else if (detail.kind === 'wrapper') {
            enhanceScene({
                scene: detail.scene,
                renderer: detail.renderer,
                camera: detail.camera,
                controls: detail.controls,
                container: document.getElementById('wrapper3dCanvasContainer'),
                floorWidth: 7,
                floorDepth: 7,
                floorCenterX: 0,
                floorY: -0.015,
                stations: [
                    {
                        label: 'ST-04 Owijarka Stretch',
                        desc: 'Stół obrotowy • Wózek folii • Kapturek Top Sheet',
                        pos: [0, 1.1, 0],
                        size: [2.2, 2.2, 2.2],
                        camPos: [2.6, 2.2, 2.8],
                        camTarget: [0, 0.85, 0]
                    }
                ]
            });
        }
    });
})();
