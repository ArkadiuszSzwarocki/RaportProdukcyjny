function loadCountedBlindItems(loc) {
    const sesjaId = (window.INVENTORY_CONFIG && window.INVENTORY_CONFIG.sesjaId) || null;
    const list = document.getElementById('blindScannedItems');
    if (!list) return;
    
    fetch(window.INVENTORY_CONFIG.url_szukaj_lokalizacji, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ lokalizacja: loc, sesja_id: sesjaId })
    })
    .then(r => r.json())
    .then(data => {
        list.innerHTML = '';
        if (data.success && data.pallets) {
            const allPallets = data.pallets.filter(p => p.nazwa !== 'PUSTE GNIAZDO');
            const counted = allPallets.filter(p => p.counted);
            
            // Summary counter header
            const summaryDiv = document.createElement('div');
            summaryDiv.style.cssText = 'display:flex; justify-content:space-between; align-items:center; background:white; padding:10px 14px; border-radius:10px; border:1px solid #fed7aa; margin-bottom:10px;';
            summaryDiv.innerHTML = `
                <div style="font-size:13px; font-weight:800; color:#1e293b;">
                    Zeskanowano: <span style="color:#f97316; font-size:15px;">${counted.length} / ${allPallets.length}</span>
                </div>
                <div style="font-size:11px; font-weight:800; color:${counted.length === allPallets.length && allPallets.length > 0 ? '#10b981' : '#64748b'};">
                    ${counted.length === allPallets.length && allPallets.length > 0 ? '✅ KOMPLET' : `Pozostało: ${allPallets.length - counted.length}`}
                </div>
            `;
            list.appendChild(summaryDiv);
            
            if (allPallets.length === 0) {
                const emptyDiv = document.createElement('div');
                emptyDiv.style.cssText = 'color:#94a3b8; font-size:12px; text-align:center; padding:12px; background:white; border-radius:8px;';
                emptyDiv.textContent = 'Brak palet przypisanych do tej lokalizacji';
                list.appendChild(emptyDiv);
                return;
            }
            
            // Sort: counted first, then uncounted
            const sorted = [...allPallets].sort((a, b) => (b.counted ? 1 : 0) - (a.counted ? 1 : 0));
            
            sorted.forEach(p => {
                const item = document.createElement('div');
                const isCounted = p.counted;
                item.style.cssText = isCounted
                    ? 'padding:10px 12px; background:#f0fdf4; border-radius:10px; border:2px solid #10b981; display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;'
                    : 'padding:10px 12px; background:white; border-radius:10px; border:1px solid #e2e8f0; display:flex; justify-content:space-between; align-items:center; margin-bottom:6px; opacity:0.85;';
                
                const icon = isCounted 
                    ? '<span class="material-icons" style="font-size:18px; color:#10b981;">check_circle</span>'
                    : '<span class="material-icons" style="font-size:18px; color:#cbd5e1;">radio_button_unchecked</span>';
                
                const statusText = isCounted
                    ? `<span style="font-size:14px; font-weight:900; color:#166534;">${p.waga_faktyczna} ${p.jednostka || 'kg'}</span>`
                    : `<span style="font-size:11px; font-weight:700; color:#94a3b8;">${p.stan_magazynowy || 0} ${p.jednostka || 'kg'}</span>`;
                
                item.innerHTML = `
                    <div style="display:flex; align-items:center; gap:8px; overflow:hidden; flex:1; padding-right:8px;">
                        ${icon}
                        <div style="overflow:hidden;">
                            <div style="font-size:13px; font-weight:800; color:${isCounted ? '#0f172a' : '#334155'}; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${p.nazwa}</div>
                            <div style="font-size:10px; color:#64748b; font-family:monospace;">${p.nr_palety || p.displayId} ${p.nr_partii ? '| Partia: ' + p.nr_partii : ''}</div>
                        </div>
                    </div>
                    <div style="text-align:right; flex-shrink:0;">
                        ${statusText}
                    </div>
                `;
                list.appendChild(item);
            });
        }
    })
    .catch(err => {
        console.error('Błąd pobierania pozycji:', err);
    });
}


function searchLocation(locOverride) {
    const inputEl = document.getElementById('lokalizacjaInput');
    let rawLoc = (locOverride !== undefined && locOverride !== null ? String(locOverride) : (inputEl ? inputEl.value : '')).trim().toUpperCase();
    if (!rawLoc && lastLocation) {
        rawLoc = lastLocation.trim().toUpperCase();
    }
    if(!rawLoc) return;
    if (inputEl) inputEl.value = '';
    
    // Zabezpieczenie przed zeskanowaniem palety jako lokalizacji
    // Usuwamy znaki specjalne (np. nawiasy (00), prefiksy GS1 ]C1) i sprawdzamy czy ma 15+ cyfr
    const digitsOnly = rawLoc.replace(/\D/g, '');
    const isPalletPrefix = /^(SUR|AGR|PSD|OP|P\d)\d+/.test(rawLoc);
    
    if (digitsOnly.length >= 15 || rawLoc.includes('00359') || isPalletPrefix) {
        safeToast('Błąd: Oczekiwano LOKALIZACJI, a nie palety!', 'error');
        if (typeof AppDialog !== 'undefined') {
            AppDialog.alert('Zeskanowałeś kod palety zamiast lokalizacji. Najpierw zeskanuj LOKALIZACJĘ (np. R010101, MGW01)!', 'Zła kolejność skanowania');
        }
        if (inputEl) inputEl.value = '';
        return;
    }
    
    // 1. If it's a Rack code (e.g. "R01", "R-01", "R1", "R-1")
    if (isRackCode(rawLoc)) {
        const rackPrefix = normalizeRackPrefix(rawLoc);
        loadRack(rackPrefix);
        return;
    }

    // 2. If it's a Rack Slot code (e.g. "R010101", "R-01-01-01", "R10101")
    if (isLocationCode(rawLoc)) {
        const normalized = normalizeLocationCode(rawLoc);
        const rackPrefix = normalized.substring(0, 3);
        loadRack(rackPrefix, normalized);
        return;
    }

    const sesjaId = (window.INVENTORY_CONFIG && window.INVENTORY_CONFIG.sesjaId) || (window.inventoryConfig && window.inventoryConfig.sesjaId) || null;

    // Verify location against DB and session limits
    const verifyUrl = window.INVENTORY_CONFIG && window.INVENTORY_CONFIG.url_verify_location 
        ? window.INVENTORY_CONFIG.url_verify_location 
        : '/api/verify-location';
        
    fetch(verifyUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lokalizacja: rawLoc, sesja_id: sesjaId })
    })
    .then(r => r.json())
    .then(data => {
        if (!data.success) {
            safeToast(data.message, 'error');
            if (typeof AppDialog !== 'undefined') {
                AppDialog.alert(data.message, 'Błąd lokalizacji');
            }
            document.getElementById('lokalizacjaInput').value = '';
            return;
        }

        lastLocation = rawLoc;
        currentRackPrefix = '';
        localStorage.setItem('lastInventoryLoc', rawLoc);
        localStorage.removeItem('lastInventoryRack');
        
        // BLIND INVENTORY MODE - do not show existing pallets
        document.getElementById('locationSearchCard').style.display = 'none';
        document.getElementById('rackContainer').style.display = 'none';
        document.getElementById('resultsContainer').style.display = 'none';
        
        const blindContainer = document.getElementById('blindScanContainer');
        if (blindContainer) {
            blindContainer.style.display = 'block';
            document.getElementById('blindActiveLocation').textContent = rawLoc;
            
            // Load and display already scanned items for this session and location
            loadCountedBlindItems(rawLoc);
            
            const banner = document.getElementById('floatingFinishBanner');
            if(banner) banner.style.display = 'block';
            
            setTimeout(() => {
                const inp = document.getElementById('blindSsccInput');
                if (inp) {
                    inp.value = '';
                    inp.focus();
                }
            }, 300);
        }
    })
    .catch(err => {
        console.error('Verify error:', err);
        safeToast('Błąd weryfikacji lokalizacji.', 'error');
    });
}


// Globalna zmienna na dane aktualnie skanowanej palety w trybie ślepym
let blindSubrollState = null;

function _checkAutoSubmitBlindSubrolls() {
    if (!blindSubrollState || blindSubrollState.autoSubmitted) return false;
    const { subrolls, scannedCodes, initialLooseSzt, motherScanned } = blindSubrollState;
    const allRollsScanned = subrolls.length > 0 && subrolls.every(
        (r) => scannedCodes.has(String(r.kod_rolki || '').toUpperCase())
    );
    const looseReady = initialLooseSzt <= 0 || motherScanned;
    if (allRollsScanned && looseReady) {
        blindSubrollState.autoSubmitted = true;
        setTimeout(() => {
            if (blindSubrollState && blindSubrollState.autoSubmitted) {
                submitBlindWeight();
            }
        }, 350);
        return true;
    }
    return false;
}

function _renderBlindSubrollChecklist() {
    const slot = document.getElementById('blindSubrollVerifySlot');
    const weightInp = document.getElementById('blindWeightInput');
    if (!slot || !blindSubrollState) return;

    const { subrolls, scannedCodes, looseSzt, initialLooseSzt, motherScanned, motherSscc } = blindSubrollState;
    const totalCount = subrolls.length;
    let scannedCount = 0;
    let scannedSzt = 0;
    const totalSubrollsSzt = subrolls.reduce((acc, r) => acc + Number(r.ilosc_szt || 0), 0);
    const missingLabels = [];

    const rowsHtml = subrolls.map((r) => {
        const code = String(r.kod_rolki || '').toUpperCase();
        const isScanned = scannedCodes.has(code);
        if (isScanned) {
            scannedCount += 1;
            scannedSzt += Number(r.ilosc_szt || 0);
        } else {
            missingLabels.push(`R${r.nr_rolki}`);
        }
        const bg = isScanned ? '#ecfdf5' : '#f8fafc';
        const border = isScanned ? '#10b981' : '#cbd5e1';
        const icon = isScanned ? '✅' : '⬜';
        const kgTxt = r.waga_kg != null ? ` (${Number(r.waga_kg).toLocaleString('pl-PL', { maximumFractionDigits: 2 })} kg)` : '';
        return `
            <div style="flex-shrink:0; display:flex; align-items:center; justify-content:space-between; gap:8px; padding:8px 10px; border-radius:10px; border:1.5px solid ${border}; background:${bg};">
                <div style="min-width:0;">
                    <div style="font-size:13px; font-weight:800; color:#0f172a;">${icon} Rolka R${Number(r.nr_rolki)}</div>
                    <div style="font-size:11px; color:#64748b; font-family:monospace; word-break:break-all;">${code}</div>
                </div>
                <div style="text-align:right; font-size:13px; font-weight:800; color:${isScanned ? '#047857' : '#334155'}; white-space:nowrap;">
                    ${Number(r.ilosc_szt).toLocaleString('pl-PL')} szt${kgTxt}
                </div>
            </div>
        `;
    }).join('');

    const looseVal = Math.max(0, Math.round(Number(looseSzt || 0)));
    const combinedSzt = scannedSzt + looseVal;
    if (weightInp) weightInp.value = String(combinedSzt);

    const allRollsScanned = scannedCount === totalCount;
    const allComplete = allRollsScanned && (initialLooseSzt <= 0 || motherScanned);
    const statusBg = allComplete ? '#dcfce7' : '#fef3c7';
    const statusColor = allComplete ? '#166534' : '#92400e';
    const statusBorder = allComplete ? '#86efac' : '#fcd34d';
    let statusText = '';
    if (allComplete) {
        statusText = `✅ Komplet zeskanowany (${scannedCount}/${totalCount} rolek · ${combinedSzt.toLocaleString('pl-PL')} szt) — automatyczne zatwierdzanie...`;
    } else if (allRollsScanned && initialLooseSzt > 0 && !motherScanned) {
        statusText = `✅ Wszystkie rolki (${scannedCount}/${totalCount}) zeskanowane! Zeskanuj etykietę palety matki (<strong>${motherSscc}</strong>), aby automatycznie zatwierdzić resztę luzem (${looseVal.toLocaleString('pl-PL')} szt), lub zmień ilość luzem i kliknij ZAPISZ.`;
    } else {
        statusText = `⏳ Zeskanowano ${scannedCount}/${totalCount} rolek (${scannedSzt.toLocaleString('pl-PL')} / ${totalSubrollsSzt.toLocaleString('pl-PL')} szt) — brakuje: <strong>${missingLabels.join(', ')}</strong>`;
    }

    const motherBg = motherScanned ? '#ecfdf5' : '#fffbeb';
    const motherBorder = motherScanned ? '#10b981' : '#f59e0b';
    const motherIcon = motherScanned ? '✅' : '📦';
    const looseHtml = initialLooseSzt > 0 ? `
        <div style="margin-top:10px; padding:9px 10px; background:${motherBg}; border:1.5px solid ${motherBorder}; border-radius:10px;">
            <div style="display:flex; align-items:center; justify-content:space-between; gap:8px;">
                <label for="blindLooseSubrollInput" style="font-size:12px; font-weight:800; color:#0f172a;">${motherIcon} Reszta na palecie matce (szt):</label>
                <input type="number" id="blindLooseSubrollInput" min="0" step="1" value="${looseVal}" style="width:92px; padding:6px 8px; border:1.5px solid #cbd5e1; border-radius:8px; font-weight:800; text-align:center; background:#fff;">
            </div>
            <div style="font-size:11px; color:#64748b; margin-top:4px;">
                ${motherScanned ? 'Potwierdzono skanem palety matki.' : `Zeskanuj kod matki (${motherSscc}) lub skoryguj ilość ręcznie.`}
            </div>
        </div>
    ` : '';

    slot.innerHTML = `
        <div style="margin-bottom:10px;">
            <label for="blindSubrollScanInput" style="display:block; font-size:11px; font-weight:800; color:#475569; text-transform:uppercase; margin-bottom:5px;">${initialLooseSzt > 0 ? 'Zeskanuj etykietę rolki (ROL...) lub palety matki (OPK...):' : 'Zeskanuj etykietę rolki (ROL...):'}</label>
            <div style="display:flex; gap:6px;">
                <input type="text" id="blindSubrollScanInput" autocomplete="off" placeholder="${initialLooseSzt > 0 ? 'Skanuj ROL... lub OPK...' : 'Skanuj ROL...'}" style="flex:1; padding:10px 12px; border:2px solid #2563eb; border-radius:10px; font-size:15px; font-weight:800; text-transform:uppercase; outline:none;">
                <button type="button" id="blindSubrollScanBtn" style="padding:0 14px; border:none; border-radius:10px; background:#2563eb; color:#fff; font-weight:800; cursor:pointer;">OK</button>
            </div>
        </div>
        <div style="padding:9px 11px; border-radius:10px; background:${statusBg}; color:${statusColor}; border:1px solid ${statusBorder}; font-size:12px; font-weight:700; margin-bottom:10px;">
            ${statusText}
        </div>
        <div id="blindSubrollListScroll" style="display:flex; flex-direction:column; gap:6px; max-height:240px; overflow-y:auto; -webkit-overflow-scrolling:touch; overscroll-behavior:contain; padding:4px 6px 4px 2px; border:1px solid #e2e8f0; border-radius:12px; background:#f8fafc;">
            ${rowsHtml}
        </div>
        ${looseHtml}
    `;

    const scanInp = document.getElementById('blindSubrollScanInput');
    const scanBtn = document.getElementById('blindSubrollScanBtn');
    const processScan = () => {
        if (!scanInp || !blindSubrollState) return;
        const raw = String(scanInp.value || '').trim().toUpperCase().replace('(00)', '').replace(']C1', '');
        scanInp.value = '';
        if (!raw) return;

        // Skan etykiety palety matki potwierdza resztę luzem
        if (raw === String(blindSubrollState.motherSscc || '').toUpperCase()) {
            blindSubrollState.motherScanned = true;
            safeToast('✅ Potwierdzono paletę matkę (reszta luzem).', 'success');
            _renderBlindSubrollChecklist();
            _checkAutoSubmitBlindSubrolls();
            return;
        }

        const match = blindSubrollState.subrolls.find((r) => String(r.kod_rolki || '').toUpperCase() === raw);
        if (!match) {
            safeToast(`⛔ Kod ${raw} NIE należy do tej palety matki (${blindSubrollState.motherSscc})!`, 'error');
            scanInp.focus();
            return;
        }
        if (blindSubrollState.scannedCodes.has(raw)) {
            safeToast(`ℹ️ Rolka R${match.nr_rolki} została już zeskanowana.`, 'info');
            scanInp.focus();
            return;
        }
        blindSubrollState.scannedCodes.add(raw);
        safeToast(`✅ Zeskanowano rolkę R${match.nr_rolki} (${match.ilosc_szt} szt)`, 'success');
        _renderBlindSubrollChecklist();
        _checkAutoSubmitBlindSubrolls();
    };
    if (scanInp) {
        scanInp.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                processScan();
            }
        });
        setTimeout(() => scanInp.focus(), 40);
    }
    if (scanBtn) scanBtn.addEventListener('click', processScan);

    const looseInp = document.getElementById('blindLooseSubrollInput');
    if (looseInp) {
        looseInp.addEventListener('input', () => {
            if (!blindSubrollState) return;
            blindSubrollState.looseSzt = Math.max(0, Math.round(Number(looseInp.value || 0)));
            const sumScanned = blindSubrollState.subrolls.reduce(
                (acc, r) => acc + (blindSubrollState.scannedCodes.has(String(r.kod_rolki || '').toUpperCase()) ? Number(r.ilosc_szt || 0) : 0),
                0
            );
            if (weightInp) weightInp.value = String(sumScanned + blindSubrollState.looseSzt);
        });
    }
}

function handleBlindSSCCScan(sscc) {
    if(!sscc) return;
    sscc = sscc.trim().toUpperCase();
    
    safeToast('Szukanie palety w systemie...', 'info');
    fetch(window.INVENTORY_CONFIG.url_szukaj_globalnie, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            sscc: sscc,
            sesja_id: window.INVENTORY_CONFIG.sesjaId
        })
    })
    .then(r => r.json())
    .then(data => {
        if(data.success && data.paleta) {
            const pal = data.paleta;
            const motherSscc = pal.nr_palety || sscc;

            function openBlindWeight(prefillWeight) {
                currentBlindPallet = pal;
                document.getElementById('blindModalSscc').textContent = motherSscc;
                document.getElementById('blindModalNazwa').textContent = pal.nazwa || 'Brak nazwy';
                
                const wSysEl = document.getElementById('blindModalWagaSys');
                if (wSysEl) wSysEl.style.display = 'none'; // Ukryj wagę systemową w trybie ślepym
                
                const weightInp = document.getElementById('blindWeightInput');
                const weightWrap = document.getElementById('blindWeightInputWrap');
                const weightLbl = document.getElementById('blindWeightLabel');
                const modalTitle = document.getElementById('blindModalTitle');
                const tapeSlot = document.getElementById('blindTapeConverterSlot');
                const subrollSlot = document.getElementById('blindSubrollVerifySlot');
                const hasSubrolls = Array.isArray(pal.subrolls) && pal.subrolls.length > 0;
                const isTape = !hasSubrolls && typeof isTapePallet === 'function' && isTapePallet(pal);

                blindSubrollState = null;
                if (subrollSlot) {
                    subrollSlot.innerHTML = '';
                    subrollSlot.style.display = 'none';
                }
                if (tapeSlot) tapeSlot.innerHTML = '';

                if (hasSubrolls) {
                    const initialSet = new Set();
                    if (pal.scanned_subroll && pal.scanned_subroll.kod_rolki) {
                        initialSet.add(String(pal.scanned_subroll.kod_rolki).toUpperCase());
                    }
                    const initLoose = Math.max(0, Math.round(Number(pal.unassigned_szt || 0)));
                    const openedByMother = !pal.scanned_subroll && (sscc === String(motherSscc || '').toUpperCase());
                    blindSubrollState = {
                        motherSscc: motherSscc,
                        subrolls: pal.subrolls,
                        scannedCodes: initialSet,
                        initialLooseSzt: initLoose,
                        looseSzt: initLoose,
                        motherScanned: openedByMother,
                        autoSubmitted: false
                    };
                    if (modalTitle) {
                        modalTitle.innerHTML = '<span class="material-icons">qr_code_scanner</span> Weryfikacja Rolek Palety Matki';
                    }
                    if (subrollSlot) subrollSlot.style.display = 'block';
                    if (weightWrap) weightWrap.style.display = 'none';
                    _renderBlindSubrollChecklist();
                    document.getElementById('blindWeightModal').style.display = 'flex';
                    _checkAutoSubmitBlindSubrolls();
                    return;
                }

                if (modalTitle) {
                    modalTitle.innerHTML = '<span class="material-icons">scale</span> Podaj Wagę Faktyczną';
                }
                if (weightWrap) weightWrap.style.display = 'block';
                weightInp.value = prefillWeight !== undefined && prefillWeight !== null ? prefillWeight : '';
                weightInp.placeholder = isTape ? 'Ilość (szt)...' : 'Wpisz wagę...';
                if (weightLbl) {
                    const unitLbl = isTape ? 'szt' : (pal.jednostka || 'kg');
                    weightLbl.textContent = isTape ? 'Ilość po przeliczeniu (szt):' : `Zważono (${unitLbl}):`;
                }
                let tapeWidget = null;
                if (tapeSlot && isTape) {
                    tapeWidget = mountTapeConverterWidget(tapeSlot, pal, weightInp, null, {
                        onEnter: submitBlindWeight
                    });
                }
                
                if (!weightInp.dataset.enterBound) {
                    weightInp.dataset.enterBound = 'true';
                    weightInp.addEventListener('keydown', (e) => {
                        if (e.key === 'Enter') {
                            e.preventDefault();
                            submitBlindWeight();
                        }
                    });
                }
                
                document.getElementById('blindWeightModal').style.display = 'flex';
                setTimeout(() => {
                    if (tapeWidget && tapeWidget.rollInput) {
                        tapeWidget.rollInput.focus();
                    } else {
                        weightInp.focus();
                        if (weightInp.value) weightInp.select();
                    }
                }, 100);
            }

            if (pal.already_counted) {
                AppDialog.confirm(
                    `⚠️ Ta paleta została już <b>wcześniej zważona</b> w tej sesji!<br><br>` +
                    `📦 <b>${pal.nazwa}</b><br>` +
                    `🏷️ SSCC: <b>${motherSscc}</b><br>` +
                    `⚖️ Poprzednia wartość: <b style="color: #10b981;">${pal.previous_weight} ${pal.jednostka || 'kg'}</b><br><br>` +
                    `Czy chcesz <b>skorygować / zmienić wynik</b> tej palety?`,
                    'Paleta już zeskanowana'
                ).then(confirmed => {
                    if (confirmed) {
                        openBlindWeight(pal.previous_weight);
                    } else {
                        const inp = document.getElementById('blindSsccInput');
                        if (inp) {
                            inp.value = '';
                            inp.focus();
                        }
                    }
                });
            } else {
                openBlindWeight('');
            }
        } else {
            AppDialog.alert(`Paleta z kodem <b>${sscc}</b> NIE ZNAJDUJE SIĘ w bazie systemu.<br><br>Dodaj ją ręcznie klikając "DODAJ PALETĘ".`, 'Brak palety').then(() => {
                document.getElementById('blindSsccInput').focus();
            });
        }
    }).catch(e => {
        AppDialog.alert('Błąd połączenia podczas szukania palety.', 'Błąd');
        document.getElementById('blindSsccInput').focus();
    });
}



let isSubmittingBlind = false;

async function submitBlindWeight() {
    if (isSubmittingBlind) return;

    if (blindSubrollState && Array.isArray(blindSubrollState.subrolls) && blindSubrollState.subrolls.length > 0) {
        const missing = blindSubrollState.subrolls.filter(
            (r) => !blindSubrollState.scannedCodes.has(String(r.kod_rolki || '').toUpperCase())
        );
        const scannedCount = blindSubrollState.subrolls.length - missing.length;
        const scannedSzt = blindSubrollState.subrolls.reduce(
            (acc, r) => acc + (blindSubrollState.scannedCodes.has(String(r.kod_rolki || '').toUpperCase()) ? Number(r.ilosc_szt || 0) : 0),
            0
        );
        const totalSzt = scannedSzt + Math.max(0, Math.round(Number(blindSubrollState.looseSzt || 0)));
        if (missing.length > 0) {
            const missingTxt = missing.map((r) => `R${r.nr_rolki}`).join(', ');
            const okMissing = await AppDialog.confirm(
                `⚠️ Nie zeskanowano wszystkich rolek do palety matki <b>${blindSubrollState.motherSscc}</b>!<br><br>` +
                `Brakujące rolki: <b style="color:#dc2626;">${missingTxt}</b><br>` +
                `Zeskanowano: <b>${scannedCount} / ${blindSubrollState.subrolls.length}</b> (${totalSzt.toLocaleString('pl-PL')} szt)<br><br>` +
                `Czy na pewno zapisać paletę matkę ze stanem <b>${totalSzt.toLocaleString('pl-PL')} szt</b>?`,
                'Niekompletne rolki palety matki'
            );
            if (!okMissing) {
                const scanInp = document.getElementById('blindSubrollScanInput');
                if (scanInp) scanInp.focus();
                return;
            }
        }
        const weightInp = document.getElementById('blindWeightInput');
        if (weightInp) weightInp.value = String(totalSzt);
    }

    const tapeSlotEl = document.getElementById('blindTapeConverterSlot');
    let splitRollsSzt = null;
    if (!blindSubrollState && tapeSlotEl && tapeSlotEl._tapeWidget && typeof tapeSlotEl._tapeWidget.getSplitRollsSzt === 'function') {
        const splitRes = tapeSlotEl._tapeWidget.getSplitRollsSzt();
        if (splitRes && splitRes.error) {
            safeToast(splitRes.error, 'error');
            return;
        }
        if (Array.isArray(splitRes) && splitRes.length >= 2) {
            splitRollsSzt = splitRes;
        }
    }

    const weightVal = document.getElementById('blindWeightInput').value;
    if (!splitRollsSzt && weightVal === '') {
        safeToast('Podaj wagę!', 'error');
        return;
    }
    
    if (!currentBlindPallet) return;
    
    isSubmittingBlind = true;
    const waga_faktyczna = splitRollsSzt ? splitRollsSzt[0] : parseFloat(weightVal);
    const targetLoc = lastLocation;
    const paleta = currentBlindPallet;
    const wasSubrollVerify = Boolean(blindSubrollState);
    
    let mapTyp = 'surowiec';
    const t = (paleta.typ_palety || paleta.typ || '').toLowerCase();
    if(t.includes('opakowanie')) mapTyp = 'opakowanie';
    else if(t.includes('dodatek')) mapTyp = 'dodatek';
    else if(t.includes('got') || t.includes('wyróbgotowy') || t.includes('pal')) mapTyp = 'wyrób gotowy';
    else if(t.includes('surowiec')) mapTyp = 'surowiec';

    safeToast(splitRollsSzt ? 'Zapisywanie rolek...' : 'Zapisywanie...', 'info');
    document.getElementById('blindWeightModal').style.display = 'none';

    const blindPayload = {
        sesja_id: window.INVENTORY_CONFIG.sesjaId,
        paleta_id: paleta.id,
        nr_palety: paleta.nr_palety,
        typ_palety: mapTyp,
        nazwa: paleta.nazwa,
        lokalizacja: targetLoc,
        lokalizacja_systemowa: paleta.lokalizacja || '',
        nr_partii: paleta.nr_partii || 'BRAK',
        waga_systemowa: paleta.waga || 0,
        waga_faktyczna: waga_faktyczna,
        data_produkcji: paleta.data_produkcji || '',
        data_przydatnosci: paleta.data_przydatnosci || '',
        linia: paleta.linia || 'PSD',
        typ_opakowania: paleta.typ_opakowania || '',
        jednostka: (wasSubrollVerify || splitRollsSzt || (typeof isTapePallet === 'function' && isTapePallet(paleta))) ? 'szt' : (paleta.jednostka || 'kg')
    };
    if (splitRollsSzt) blindPayload.rolls_szt = splitRollsSzt;

    fetch(window.INVENTORY_CONFIG.url_zapisz_wpis, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(blindPayload)
    }).then(r => r.json()).then(saveData => {
        isSubmittingBlind = false;
        if (saveData.success) {
            safeToast(wasSubrollVerify ? '✅ Zapisano zweryfikowaną paletę matkę!' : (splitRollsSzt ? ('✅ ' + (saveData.message || 'Zapisano rolki!')) : '✅ Zapisano pomyślnie!'), 'success');
            loadCountedBlindItems(targetLoc);
            currentBlindPallet = null;
            blindSubrollState = null;
            setTimeout(() => {
                const inp = document.getElementById('blindSsccInput');
                if (inp) {
                    inp.value = '';
                    inp.focus();
                }
            }, 100);
        } else {
            AppDialog.alert(saveData.message || 'Błąd podczas zapisu.', 'Błąd').then(() => {
                const inp = document.getElementById('blindSsccInput');
                if (inp) {
                    inp.value = '';
                    inp.focus();
                }
            });
        }
    }).catch(e => {
        isSubmittingBlind = false;
        console.error('Save error:', e);
        AppDialog.alert('Błąd sieci podczas zapisu.', 'Błąd').then(() => {
            const inp = document.getElementById('blindSsccInput');
            if (inp) {
                inp.value = '';
                inp.focus();
            }
        });
    });
}




