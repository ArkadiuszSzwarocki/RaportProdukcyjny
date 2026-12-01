/* Procedural PBR Canvas Textures for Industrial 3D Digital Twins */
(function () {
    'use strict';

    function createConcreteFloorTexture(THREE) {
        const size = 512;
        const canvas = document.createElement('canvas');
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext('2d');

        // Matte industrial epoxy concrete base
        ctx.fillStyle = '#151d2b';
        ctx.fillRect(0, 0, size, size);

        // Fine concrete aggregate speckle
        for (let i = 0; i < 4200; i += 1) {
            const x = (i * 73) % size;
            const y = (i * 137) % size;
            const shade = (i % 3 === 0) ? 'rgba(255,255,255,0.03)' : 'rgba(0,0,0,0.08)';
            ctx.fillStyle = shade;
            ctx.fillRect(x, y, 2, 2);
        }

        // Expansion joint tile lines
        ctx.strokeStyle = 'rgba(148, 163, 184, 0.12)';
        ctx.lineWidth = 2;
        ctx.strokeRect(1, 1, size - 2, size - 2);
        ctx.beginPath();
        ctx.moveTo(size / 2, 0);
        ctx.lineTo(size / 2, size);
        ctx.moveTo(0, size / 2);
        ctx.lineTo(size, size / 2);
        ctx.stroke();

        const texture = new THREE.CanvasTexture(canvas);
        texture.wrapS = THREE.RepeatWrapping;
        texture.wrapT = THREE.RepeatWrapping;
        texture.repeat.set(8, 5);
        texture.anisotropy = 4;
        if (THREE.sRGBEncoding) texture.encoding = THREE.sRGBEncoding;
        return texture;
    }

    function createHazardStripeTexture(THREE) {
        const canvas = document.createElement('canvas');
        canvas.width = 256;
        canvas.height = 64;
        const ctx = canvas.getContext('2d');

        ctx.fillStyle = '#eab308';
        ctx.fillRect(0, 0, 256, 64);

        ctx.fillStyle = '#111827';
        for (let x = -64; x < 320; x += 36) {
            ctx.beginPath();
            ctx.moveTo(x, 0);
            ctx.lineTo(x + 18, 0);
            ctx.lineTo(x + 42, 64);
            ctx.lineTo(x + 24, 64);
            ctx.closePath();
            ctx.fill();
        }

        const texture = new THREE.CanvasTexture(canvas);
        texture.wrapS = THREE.RepeatWrapping;
        texture.wrapT = THREE.RepeatWrapping;
        texture.repeat.set(16, 1);
        if (THREE.sRGBEncoding) texture.encoding = THREE.sRGBEncoding;
        return texture;
    }

    function createBrushedMetalRoughnessMap(THREE) {
        const canvas = document.createElement('canvas');
        canvas.width = 256;
        canvas.height = 256;
        const ctx = canvas.getContext('2d');

        ctx.fillStyle = '#707070';
        ctx.fillRect(0, 0, 256, 256);

        for (let y = 0; y < 256; y += 2) {
            const alpha = ((y * 17) % 10) * 0.015;
            ctx.fillStyle = 'rgba(255,255,255,' + alpha.toFixed(3) + ')';
            ctx.fillRect(0, y, 256, 1);
        }

        const texture = new THREE.CanvasTexture(canvas);
        texture.wrapS = THREE.RepeatWrapping;
        texture.wrapT = THREE.RepeatWrapping;
        texture.repeat.set(2, 2);
        return texture;
    }

    let cachedWoodMat = null;
    let cachedTopBoardMat = null;
    let cachedChipboardMat = null;
    let cachedEpalBlockMats = null;
    let cachedIppcBlockMats = null;
    let cachedGrayCardboardMat = null;
    let cachedBagTopTex = null;

    function createPineCanvas(withNails) {
        const w = 512;
        const h = 128;
        const canvas = document.createElement('canvas');
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d');

        // Natural fresh European pine / spruce lumber tone
        ctx.fillStyle = '#cbb089';
        ctx.fillRect(0, 0, w, h);

        // Longitudinal pine grain fibers
        for (let y = 0; y < h; y += 2) {
            const wave = Math.sin(y * 0.19) * 10 + Math.cos(y * 0.07) * 6;
            const alpha = (0.06 + ((y * 11) % 6) * 0.015).toFixed(3);
            ctx.strokeStyle = (y % 4 === 0)
                ? 'rgba(110, 74, 38, ' + alpha + ')'
                : 'rgba(244, 224, 188, ' + alpha + ')';
            ctx.lineWidth = 1.6;
            ctx.beginPath();
            ctx.moveTo(0, y);
            ctx.bezierCurveTo(w * 0.33, y + wave * 0.25, w * 0.66, y - wave * 0.25, w, y);
            ctx.stroke();
        }

        // Subtle knots
        [[145, 42, 10, 4], [380, 86, 12, 5]].forEach(function (k) {
            ctx.fillStyle = 'rgba(92, 58, 28, 0.32)';
            ctx.beginPath();
            ctx.ellipse(k[0], k[1], k[2], k[3], 0.08, 0, Math.PI * 2);
            ctx.fill();
        });

        // Neat nail head clusters above the 3 cross-stringers
        if (withNails) {
            ctx.fillStyle = '#3f342b';
            [36, w / 2, w - 36].forEach(function (nx) {
                [32, 64, 96].forEach(function (ny) {
                    ctx.beginPath();
                    ctx.arc(nx + (ny === 64 ? 6 : -4), ny, 2.6, 0, Math.PI * 2);
                    ctx.fill();
                });
            });
        }

        return canvas;
    }

    function createChipboardCanvas(stampType) {
        const size = 256;
        const canvas = document.createElement('canvas');
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext('2d');

        // Pressed woodchip spacer block base (slightly darker speckled tan)
        ctx.fillStyle = '#a48d67';
        ctx.fillRect(0, 0, size, size);

        // Dense compressed sawdust / woodchip particles
        for (let i = 0; i < 3200; i += 1) {
            const x = (i * 67) % size;
            const y = (i * 113) % size;
            const sz = (i % 3) + 1;
            ctx.fillStyle = (i % 4 === 0)
                ? 'rgba(235, 212, 170, 0.16)'
                : 'rgba(68, 48, 24, 0.18)';
            ctx.fillRect(x, y, sz + 1, sz);
        }

        if (stampType === 'EPAL') {
            ctx.save();
            ctx.strokeStyle = '#24170c';
            ctx.lineWidth = 10;
            ctx.beginPath();
            ctx.ellipse(size / 2, size / 2, 98, 56, 0, 0, Math.PI * 2);
            ctx.stroke();

            ctx.fillStyle = '#24170c';
            ctx.font = 'bold 58px Arial, sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText('EPAL', size / 2, size / 2 + 3);
            ctx.restore();
        } else if (stampType === 'IPPC') {
            ctx.save();
            ctx.strokeStyle = '#24170c';
            ctx.lineWidth = 7;
            ctx.strokeRect(24, 52, size - 48, size - 104);

            ctx.beginPath();
            ctx.moveTo(96, 52);
            ctx.lineTo(96, size - 52);
            ctx.stroke();

            ctx.fillStyle = '#24170c';
            ctx.font = 'bold 28px Arial, sans-serif';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText('IPPC', 60, size / 2);
            ctx.font = 'bold 26px Arial, sans-serif';
            ctx.fillText('PL-01', 164, size / 2 - 22);
            ctx.fillText('HT DB', 164, size / 2 + 22);
            ctx.restore();
        }

        return canvas;
    }

    function toSrgbTexture(THREE, canvas, repeatX, repeatY) {
        const tex = new THREE.CanvasTexture(canvas);
        if (repeatX || repeatY) {
            tex.wrapS = THREE.RepeatWrapping;
            tex.wrapT = THREE.RepeatWrapping;
            tex.repeat.set(repeatX || 1, repeatY || 1);
        }
        tex.anisotropy = 4;
        if (THREE.sRGBEncoding) tex.encoding = THREE.sRGBEncoding;
        return tex;
    }

    function createGrayCardboardMaterial(THREE) {
        if (cachedGrayCardboardMat) return cachedGrayCardboardMat;
        const size = 256;
        const canvas = document.createElement('canvas');
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext('2d');

        // Recycled industrial gray cardboard (tektura lita szara)
        ctx.fillStyle = '#7e858e';
        ctx.fillRect(0, 0, size, size);

        for (let i = 0; i < 2400; i += 1) {
            const x = (i * 59) % size;
            const y = (i * 107) % size;
            ctx.fillStyle = (i % 3 === 0) ? 'rgba(255,255,255,0.06)' : 'rgba(30,41,59,0.10)';
            ctx.fillRect(x, y, 2, 2);
        }

        cachedGrayCardboardMat = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, canvas, 3, 3),
            roughness: 0.94,
            metalness: 0.02
        });
        return cachedGrayCardboardMat;
    }

    function createPalletWoodMaterial(THREE) {
        if (cachedWoodMat) return cachedWoodMat;
        cachedWoodMat = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, createPineCanvas(false)),
            roughness: 0.84,
            metalness: 0.02
        });
        return cachedWoodMat;
    }

    function createPalletTopBoardMaterial(THREE) {
        if (cachedTopBoardMat) return cachedTopBoardMat;
        cachedTopBoardMat = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, createPineCanvas(true)),
            roughness: 0.82,
            metalness: 0.02
        });
        return cachedTopBoardMat;
    }

    function createChipboardBlockMaterial(THREE) {
        if (cachedChipboardMat) return cachedChipboardMat;
        cachedChipboardMat = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, createChipboardCanvas(null)),
            roughness: 0.92,
            metalness: 0.02
        });
        return cachedChipboardMat;
    }

    function createEpalCornerBlockMaterials(THREE) {
        if (cachedEpalBlockMats) return cachedEpalBlockMats;
        const plain = createChipboardBlockMaterial(THREE);
        const stamped = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, createChipboardCanvas('EPAL')),
            roughness: 0.92,
            metalness: 0.02
        });
        // BoxGeometry faces: [+X, -X, +Y, -Y, +Z (long side), -Z (long side)]
        cachedEpalBlockMats = [plain, plain, plain, plain, stamped, stamped];
        return cachedEpalBlockMats;
    }

    function createIppcCenterBlockMaterials(THREE) {
        if (cachedIppcBlockMats) return cachedIppcBlockMats;
        const plain = createChipboardBlockMaterial(THREE);
        const stamped = new THREE.MeshStandardMaterial({
            map: toSrgbTexture(THREE, createChipboardCanvas('IPPC')),
            roughness: 0.92,
            metalness: 0.02
        });
        cachedIppcBlockMats = [plain, plain, plain, plain, stamped, stamped];
        return cachedIppcBlockMats;
    }

    function getProductBagTexture(THREE) {
        if (cachedBagTopTex) return cachedBagTopTex;
        const canvas = document.createElement('canvas');
        canvas.width = 256;
        canvas.height = 192;
        const ctx = canvas.getContext('2d');

        ctx.fillStyle = '#eef2f6';
        ctx.fillRect(0, 0, 256, 192);
        ctx.fillStyle = '#0369a1';
        ctx.fillRect(0, 0, 256, 52);
        ctx.fillStyle = '#10b981';
        ctx.fillRect(0, 52, 256, 10);

        ctx.fillStyle = '#ffffff';
        ctx.font = 'bold 26px Arial, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('AGRO PREMIUM', 128, 36);

        ctx.fillStyle = '#0f172a';
        ctx.font = 'bold 34px Arial, sans-serif';
        ctx.fillText('20 kg', 128, 114);

        ctx.fillStyle = '#475569';
        ctx.font = 'bold 16px Arial, sans-serif';
        ctx.fillText('MIESZANKA PASZOWA', 128, 144);

        ctx.strokeStyle = '#94a3b8';
        ctx.setLineDash([6, 4]);
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(10, 174);
        ctx.lineTo(246, 174);
        ctx.stroke();

        cachedBagTopTex = toSrgbTexture(THREE, canvas);
        return cachedBagTopTex;
    }

    function createProductBagMesh(THREE, width, height, depth) {
        const w = width || 0.50;
        const h = height || 0.11;
        const d = depth || 0.33;
        const group = new THREE.Group();

        const sideMat = new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.78, metalness: 0.04 });
        const topMat = new THREE.MeshStandardMaterial({ map: getProductBagTexture(THREE), roughness: 0.72, metalness: 0.04 });
        const seamMat = new THREE.MeshStandardMaterial({ color: 0x0284c7, roughness: 0.65, metalness: 0.05 });
        const frontBandMat = new THREE.MeshStandardMaterial({ color: 0x0f172a, roughness: 0.7, metalness: 0.08 });

        const body = new THREE.Mesh(
            new THREE.BoxGeometry(w, h, d),
            [frontBandMat, sideMat, topMat, sideMat, sideMat, sideMat]
        );
        body.castShadow = true;
        body.receiveShadow = true;
        group.add(body);

        const frontMarker = new THREE.Mesh(new THREE.BoxGeometry(w * 0.22, 0.008, d + 0.002), frontBandMat);
        frontMarker.position.set((w / 2) - (w * 0.11), (h / 2) + 0.004, 0);
        group.add(frontMarker);

        const seamGeo = new THREE.BoxGeometry(0.03, Math.min(0.028, h * 0.3), d + 0.01);
        const leftSeam = new THREE.Mesh(seamGeo, seamMat);
        leftSeam.position.set(-(w / 2) - 0.01, 0, 0);
        const rightSeam = new THREE.Mesh(seamGeo, frontBandMat);
        rightSeam.position.set((w / 2) + 0.01, 0, 0);
        group.add(leftSeam, rightSeam);

        return group;
    }

    window.MaszynyPbrTextures = {
        createConcreteFloorTexture: createConcreteFloorTexture,
        createHazardStripeTexture: createHazardStripeTexture,
        createBrushedMetalRoughnessMap: createBrushedMetalRoughnessMap,
        createPalletWoodMaterial: createPalletWoodMaterial,
        createPalletTopBoardMaterial: createPalletTopBoardMaterial,
        createChipboardBlockMaterial: createChipboardBlockMaterial,
        createEpalCornerBlockMaterials: createEpalCornerBlockMaterials,
        createIppcCenterBlockMaterials: createIppcCenterBlockMaterials,
        createGrayCardboardMaterial: createGrayCardboardMaterial,
        createProductBagMesh: createProductBagMesh
    };
})();
