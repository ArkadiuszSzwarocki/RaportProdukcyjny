function updateBlockButtonDisplay(isBlocked, reasonText) {
    const blockBtn = document.getElementById('toggleBlockBtn');
    const blockedNotice = document.getElementById('modalBlockedNotice');
    const reasonEl = document.getElementById('modalBlockedReasonText');

    if (blockedNotice) {
        if (isBlocked) {
            blockedNotice.style.display = 'flex';
            if (reasonEl) {
                const reason = reasonText || (typeof getItemBlockReason === 'function' ? getItemBlockReason(currentPallet) : null) || 'Blokada manualna / jakościowa';
                reasonEl.innerHTML = `Powód: <strong>${reason}</strong>`;
            }
        } else {
            blockedNotice.style.display = 'none';
            if (reasonEl) reasonEl.innerHTML = '';
        }
    }

    if (blockBtn) {
        if (isBlocked) {
            blockBtn.innerHTML = '<span class="material-icons">lock_open</span> ODBLOKUJ PALETĘ';
            blockBtn.className = 'btn-modal-action';
            blockBtn.style.background = '#10b981';
            blockBtn.style.color = '#fff';
        } else {
            blockBtn.innerHTML = '<span class="material-icons">block</span> ZABLOKUJ PALETĘ';
            blockBtn.className = 'btn-modal-action btn-modal-block';
            blockBtn.style.background = '';
            blockBtn.style.color = '';
        }
    }
}

function applyPendingPalletRestrictions(isPending) {
    const btnMove = document.getElementById('btnMoveLocation');
    const btnWeight = document.getElementById('btnUpdateWeight');
    const btnPkg = document.getElementById('btnChangePackaging');
    const btnRename = document.getElementById('btnRename');
    const btnBlock = document.getElementById('toggleBlockBtn');
    const pkgChangeLink = document.getElementById('modalPackagingChangeLink');
    const printBox = document.getElementById('modalPrintBox');
    const btnDispatch = document.getElementById('btnDispatch');
    const returnToRaw = document.getElementById('returnToRawBtn');
    const adminDelete = document.getElementById('adminDeleteContainer');
    const notice = document.getElementById('pendingPalletNotice');
    const materialContainer = document.getElementById('materialTypeBtnContainer');

    const isMasterAdmin = document.getElementById('palletModal')?.dataset.masteradmin === 'true';
    if (isPending && !isMasterAdmin) {
        if (btnMove) btnMove.style.display = 'none';
        if (btnWeight) btnWeight.style.display = '';
        if (btnPkg) btnPkg.style.display = 'none';
        if (btnRename) btnRename.style.display = 'none';
        if (btnBlock) btnBlock.style.display = '';
        if (pkgChangeLink) pkgChangeLink.style.display = 'none';
        if (printBox) printBox.style.display = '';
        if (btnDispatch) btnDispatch.style.display = 'none';
        if (returnToRaw) returnToRaw.style.display = 'none';
        if (adminDelete) adminDelete.style.display = '';
        if (materialContainer) materialContainer.style.display = 'none';
        if (notice) notice.style.display = 'flex';
    } else {
        if (btnMove) btnMove.style.display = '';
        if (btnWeight) btnWeight.style.display = '';
        if (btnPkg) btnPkg.style.display = '';
        if (btnRename) btnRename.style.display = '';
        if (btnBlock) btnBlock.style.display = '';
        if (pkgChangeLink) pkgChangeLink.style.display = '';
        if (printBox) printBox.style.display = '';
        if (btnDispatch) btnDispatch.style.display = '';
        if (returnToRaw) returnToRaw.style.display = (currentPallet && currentPallet.type === 'Wyrób Gotowy') ? 'flex' : 'none';
        if (adminDelete) adminDelete.style.display = '';
        if (materialContainer) materialContainer.style.display = currentPallet?.type === 'Opakowanie' ? 'block' : 'none';
        if (notice) {
            notice.style.display = isPending ? 'flex' : 'none';
            if (isPending && isMasterAdmin) {
                notice.querySelector('span:last-child').textContent = 'Paleta oczekuje na przyjęcie. MasterAdmin ma dostęp do wszystkich operacji właściwych dla typu palety; wykonanie nadal wymaga poprawnego stanu i zakończenia aktywnych procesów.';
            }
        }
    }
}

function openPalletModal(displayId, productName, amount, location, type, dateProd, realId, linia, isBlocked, dateAdded, batch, dateExp, unit, packagingType) {
    currentPallet = { displayId, productName, amount, location, type, date: dateProd, id: realId, linia: linia, is_blocked: isBlocked, date_added: dateAdded, batch, date_exp: dateExp, unit, packaging_type: packagingType || 'Worek (25kg)' };
    
    const setEl = (id, val) => { const el = document.getElementById(id); if(el) el.textContent = val || '-'; };
    setEl('modalDisplayId', displayId);
    setEl('modalProductName', productName);
    setEl('modalAmount', amount);
    setEl('modalUnit', unit || 'kg');
    setEl('modalLocation', location || 'Brak lokalizacji');
    setEl('modalType', type);
    setEl('modalBatch', batch || '-');
    setEl('modalDateProd', dateProd || '-');
    setEl('modalDateExp', dateExp || '-');
    setEl('modalDateAdded', dateAdded || '-');
    const subrollsBox = document.getElementById('modalSubrollsSection');
    if (subrollsBox) {
        subrollsBox.innerHTML = '';
        subrollsBox.classList.add('is-hidden');
    }

    const pkgBadge = document.getElementById('modalPackagingBadge');
    if (pkgBadge) {
        if (typeof formatPackagingBadge === 'function') {
            pkgBadge.innerHTML = formatPackagingBadge(currentPallet.packaging_type);
        } else {
            pkgBadge.innerHTML = `<span class="badge" style="background: #e0f2fe; color: #0284c7; border: 1px solid #bae6fd; font-size: 11px; font-weight: 800; padding: 3px 8px; border-radius: 6px;">${currentPallet.packaging_type}</span>`;
        }
    }

    // Apply restrictions for pending buffer pallets (only Zmień Ilość and Blokada allowed)
    const initialLoc = location || '';
    const isPendingInit = String(initialLoc).trim().toUpperCase().startsWith('OCZEK') || String(initialLoc).trim().toUpperCase() === 'BUFOR_WORKOWANIE';
    applyPendingPalletRestrictions(isPendingInit);

    // Pobierz pełne, aktualne dane palety bezpośrednio z bazy danych
    if (realId && type) {
        const curLinia = linia || (typeof LINIA !== 'undefined' ? LINIA : 'PSD');
        const ssccParam = displayId ? `&sscc=${encodeURIComponent(displayId)}` : '';
        const locParam = initialLoc ? `&location=${encodeURIComponent(initialLoc)}` : '';
        fetch(`/warehouse-v2/api/pallet/details?id=${encodeURIComponent(realId)}&type=${encodeURIComponent(type)}&linia=${encodeURIComponent(curLinia)}${ssccParam}${locParam}`)
            .then(r => r.json())
            .then(res => {
                if (res.success && res.pallet) {
                    const p = res.pallet;
                    currentPallet.batch = p.batch;
                    currentPallet.date_exp = p.date_exp;
                    currentPallet.date_prod = p.date_prod;
                    currentPallet.date_added = p.date_added;
                    currentPallet.unit = p.unit;
                    currentPallet.amount = p.amount;
                    currentPallet.location = p.location;
                    currentPallet.productName = p.productName;
                    if (p.is_blocked !== undefined) {
                        currentPallet.is_blocked = p.is_blocked;
                        updateBlockButtonDisplay(p.is_blocked);
                    }
                    if (p.packaging_type) currentPallet.packaging_type = p.packaging_type;
                    if (p.raw_packaging_type) currentPallet.raw_packaging_type = p.raw_packaging_type;

                    setEl('modalBatch', p.batch);
                    setEl('modalDateProd', p.date_prod);
                    setEl('modalDateExp', p.date_exp);
                    setEl('modalDateAdded', p.date_added);
                    setEl('modalAmount', p.amount);
                    setEl('modalUnit', (p.unit || 'kg') + (p.weight_kg != null ? ' · ' + Number(p.weight_kg).toLocaleString('pl-PL',{maximumFractionDigits:3}) + ' kg' : ''));
                    setEl('modalUnit', p.unit || 'kg');
                    setEl('modalLocation', p.location);
                    setEl('modalProductName', p.productName);

                    const finalLoc = p.location || currentPallet.location || '';
                    const isPendingFinal = String(finalLoc).trim().toUpperCase().startsWith('OCZEK') || String(finalLoc).trim().toUpperCase() === 'BUFOR_WORKOWANIE';
                    applyPendingPalletRestrictions(isPendingFinal);

                    if (pkgBadge && typeof formatPackagingBadge === 'function') {
                        pkgBadge.innerHTML = formatPackagingBadge(currentPallet.packaging_type);
                    }
                    if (subrollsBox && Array.isArray(p.subrolls) && p.subrolls.length > 0) {
                        const unassigned = Number(p.unassigned_szt || 0);
                        const rows = p.subrolls.map((sr) => (
                            `<div class="wh-modal-subrolls-row">
                                <span><strong>Rolka #${Number(sr.nr_rolki)}</strong> · <code>${sr.kod_rolki}</code></span>
                                <strong>${Number(sr.ilosc_szt).toLocaleString('pl-PL')} szt${sr.weight_kg != null ? ` · ${Number(sr.weight_kg).toLocaleString('pl-PL',{maximumFractionDigits:3})} kg` : ''}</strong>
                             </div>`
                        )).join('');
                        subrollsBox.classList.remove('is-hidden');
                        subrollsBox.innerHTML = `
                            <div class="wh-modal-subrolls-header">
                                <span>📦 Podrolki na palecie (${p.subrolls.length})</span>
                                <span>Luzem: ${unassigned.toLocaleString('pl-PL')} szt</span>
                            </div>
                            <div class="wh-modal-subrolls-list">${rows}</div>
                        `;
                    }
                }
            })
            .catch(err => console.warn('Błąd pobierania szczegółów palety:', err));
    }

    // Blocking status indicator in modal
    updateBlockButtonDisplay(currentPallet.is_blocked);
    
    const returnBtn = document.getElementById('returnToRawBtn');
    if (returnBtn) {
        returnBtn.style.display = (type === 'Wyrób Gotowy') ? 'flex' : 'none';
    }
    
    const materialBtn = document.getElementById('changeMaterialTypeBtn');
    const materialBtnContainer = document.getElementById('materialTypeBtnContainer');
    
    if (materialBtn && materialBtnContainer) {
        // Show material type button only for Opakowanie type
        const isOpakowanie = type && String(type).trim().toLowerCase() === 'opakowanie';
        materialBtnContainer.style.display = isOpakowanie ? 'block' : 'none';
        console.log('[Material Button] Type:', type, 'Is Opakowanie:', isOpakowanie, 'Display:', materialBtnContainer.style.display);
    }
    
    const histContainer = document.getElementById('modalHistoryContainer');
    const histList = document.getElementById('modalHistoryList');
    if (histContainer) histContainer.style.display = 'none';
    if (histList) histList.innerHTML = '';
    
    const modal = document.getElementById('palletModal');
    const content = document.getElementById('palletModalContent');
    
    if (!modal || !content) {
        console.error('Modal elements not found! Check _modals.html is included.');
        return;
    }
    
    modal.style.display = 'flex';
    setTimeout(() => {
        content.style.transform = 'scale(1)';
    }, 10);
}

function closePalletModal() {
    const modal = document.getElementById('palletModal');
    const content = document.getElementById('palletModalContent');
    
    content.style.transform = 'scale(0.95)';
    setTimeout(() => {
        modal.style.display = 'none';
        currentPallet = {};
    }, 200); 
}

// ─────────────────────────────────────────────────────────────
// ZMIANA TYPU MATERIAŁU (KARTON / TAŚMA)
// ─────────────────────────────────────────────────────────────
function openMaterialTypeModal(palletId, type, linia) {
    if (!palletId) {
        console.error('Brak ID palety');
        return;
    }

    currentPallet = currentPallet || {};
    currentPallet.id = palletId;
    currentPallet.type = type || currentPallet.type;
    currentPallet.linia = linia || currentPallet.linia || (typeof LINIA !== 'undefined' ? LINIA : 'PSD');

    const select = document.getElementById('materialTypeSelect');
    if (!select) {
        console.error('materialTypeSelect element not found!');
        return;
    }

    // Set current value from database (raw_packaging_type = typ_opakowania column)
    console.log('[openMaterialTypeModal] Setting select value to:', currentPallet.raw_packaging_type || 'Karton');
    select.value = currentPallet.raw_packaging_type || 'Karton';

    const modal = document.getElementById('changeMaterialTypeModal');
    if (modal) {
        modal.style.display = 'flex';
        const errorEl = document.getElementById('changeMaterialTypeError');
        if (errorEl) errorEl.style.display = 'none';
    }
}

function closeMaterialTypeModal() {
    const modal = document.getElementById('changeMaterialTypeModal');
    if (modal) {
        modal.style.display = 'none';
    }
}

function submitMaterialTypeChange() {
    if (!currentPallet || !currentPallet.id) {
        console.error('currentPallet or id not set');
        return;
    }

    const select = document.getElementById('materialTypeSelect');
    if (!select) {
        console.error('materialTypeSelect not found');
        return;
    }

    const newMaterialType = select.value;
    const errorEl = document.getElementById('changeMaterialTypeError');

    console.log('[submitMaterialTypeChange] Sending:', {
        id: currentPallet.id,
        type: currentPallet.type || 'Opakowanie',
        material_type: newMaterialType,
        linia: currentPallet.linia || 'PSD'
    });

    fetch('/warehouse-v2/api/pallet/update-material-type', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            id: currentPallet.id,
            type: currentPallet.type || 'Opakowanie',
            material_type: newMaterialType,
            linia: currentPallet.linia || 'PSD'
        })
    })
    .then(r => r.json())
    .then(data => {
        console.log('[submitMaterialTypeChange] Response:', data);
        if (data.success) {
            if (typeof showToast === 'function') {
                showToast(data.message || 'Typ materiału zmieniony!', 'success');
            }
            currentPallet.material_type = newMaterialType;
            closeMaterialTypeModal();
            
            // Refresh modal if open
            if (currentPallet.id && currentPallet.type) {
                console.log('[submitMaterialTypeChange] Refresh modal for ID:', currentPallet.id);
                const detailsBtn = document.querySelector(`[onclick*="${currentPallet.id}"]`);
                if (detailsBtn) {
                    detailsBtn.click();
                }
            }
        } else {
            if (errorEl) {
                errorEl.textContent = data.error || data.message || 'Błąd!';
                errorEl.style.display = 'block';
            }
            if (typeof showToast === 'function') {
                showToast(data.error || data.message || 'Błąd przy zmianie typu', 'error');
            }
        }
    })
    .catch(err => {
        console.error('Błąd:', err);
        if (errorEl) {
            errorEl.textContent = 'Błąd sieci';
            errorEl.style.display = 'block';
        }
        if (typeof showToast === 'function') {
            showToast('Błąd sieci', 'error');
        }
    });
}

// ─────────────────────────────────────────────────────────────
// ZMIANA RODZAJU OPAKOWANIA (PACKAGING TYPE MODAL)
// ─────────────────────────────────────────────────────────────
function openChangePackagingForPallet(palletId, currentPkg, type, linia) {
    // If modal not open or different pallet, populate currentPallet minimal structure
    if (!currentPallet || String(currentPallet.id) !== String(palletId)) {
        const item = (typeof allWarehouseItems !== 'undefined') 
            ? allWarehouseItems.find(it => String(it.id) === String(palletId)) 
            : null;
        
        currentPallet = {
            id: palletId,
            type: type || (item ? item.type : 'Wyrób Gotowy'),
            linia: linia || (item ? item.linia : (typeof LINIA !== 'undefined' ? LINIA : 'PSD')),
            packaging_type: currentPkg || (item ? item.packaging_type : 'Worek (25kg)')
        };
    }
    promptChangePackaging();
}
window.openChangePackagingForPallet = openChangePackagingForPallet;

function promptChangePackaging() {
    if (!currentPallet || !currentPallet.id) {
        if (typeof showToast === 'function') showToast('Nie wybrano palety.', 'error');
        return;
    }

    const modal = document.getElementById('changePackagingModal');
    const select = document.getElementById('packagingTypeSelect');
    const customWrap = document.getElementById('customPackagingWrap');
    const customInput = document.getElementById('customPackagingInput');
    const errorEl = document.getElementById('changePackagingError');

    if (!modal || !select) return;

    if (errorEl) errorEl.style.display = 'none';

    // Dopasuj bieżące opakowanie w selekcie
    const curPkg = (currentPallet.packaging_type || '').trim();
    let found = false;
    for (let i = 0; i < select.options.length; i++) {
        if (select.options[i].value === curPkg) {
            select.selectedIndex = i;
            found = true;
            break;
        }
    }

    if (!found) {
        if (curPkg && curPkg !== '-') {
            select.value = 'Inne';
            if (customWrap) customWrap.style.display = 'block';
            if (customInput) customInput.value = curPkg;
        } else {
            select.selectedIndex = 1; // domyślnie Worek (25kg)
            if (customWrap) customWrap.style.display = 'none';
        }
    } else {
        if (customWrap) customWrap.style.display = 'none';
    }

    modal.style.display = 'flex';
}

function closeChangePackagingModal() {
    const modal = document.getElementById('changePackagingModal');
    if (modal) modal.style.display = 'none';
}

function onPackagingTypeSelectChange(val) {
    const customWrap = document.getElementById('customPackagingWrap');
    const customInput = document.getElementById('customPackagingInput');
    if (customWrap) {
        if (val === 'Inne') {
            customWrap.style.display = 'block';
            if (customInput) customInput.focus();
        } else {
            customWrap.style.display = 'none';
        }
    }
}

async function submitChangePackaging() {
    if (!currentPallet || !currentPallet.id) return;

    const select = document.getElementById('packagingTypeSelect');
    const customInput = document.getElementById('customPackagingInput');
    const errorEl = document.getElementById('changePackagingError');

    let finalPkg = select ? select.value : 'Worek (25kg)';
    if (finalPkg === 'Inne') {
        finalPkg = (customInput && customInput.value.trim()) ? customInput.value.trim() : 'Inne';
    }

    const payload = {
        id: currentPallet.id,
        type: currentPallet.type,
        packaging_type: finalPkg,
        linia: currentPallet.linia || (typeof LINIA !== 'undefined' ? LINIA : 'PSD')
    };

    try {
        const res = await fetch('/warehouse-v2/api/pallet/update-packaging', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();

        if (data.success) {
            currentPallet.packaging_type = finalPkg;

            // Zaktualizuj plakietkę w otwartym modalu szczegółów
            const pkgBadge = document.getElementById('modalPackagingBadge');
            if (pkgBadge) {
                if (typeof formatPackagingBadge === 'function') {
                    pkgBadge.innerHTML = formatPackagingBadge(finalPkg);
                } else {
                    pkgBadge.innerHTML = `<span class="badge" style="background: #e0f2fe; color: #0284c7; border: 1px solid #bae6fd; font-size: 11px; font-weight: 800; padding: 3px 8px; border-radius: 6px;">${finalPkg}</span>`;
                }
            }

            // Zaktualizuj w pamięci globalnej tabeli
            if (typeof allWarehouseItems !== 'undefined') {
                const item = allWarehouseItems.find(it => String(it.id) === String(currentPallet.id));
                if (item) item.packaging_type = finalPkg;
            }
            if (typeof currentFilteredItems !== 'undefined') {
                const item = currentFilteredItems.find(it => String(it.id) === String(currentPallet.id));
                if (item) item.packaging_type = finalPkg;
            }

            // Zaktualizuj komórkę tabeli w DOM
            const row = document.querySelector(`tr[data-id="${currentPallet.id}"]`);
            if (row) {
                row.dataset.packaging = finalPkg;
                const cell = row.querySelector('.packaging-cell');
                if (cell && typeof formatPackagingBadge === 'function') {
                    cell.innerHTML = formatPackagingBadge(finalPkg);
                }
            }

            closeChangePackagingModal();
            if (typeof showToast === 'function') {
                showToast(`Zmieniono rodzaj opakowania na: ${finalPkg}`, 'success');
            }
        } else {
            if (errorEl) {
                errorEl.textContent = data.error || 'Wystąpił błąd podczas zapisywania.';
                errorEl.style.display = 'block';
            }
        }
    } catch (err) {
        console.error('Błąd zapisu opakowania:', err);
        if (errorEl) {
            errorEl.textContent = 'Błąd połączenia z serwerem.';
            errorEl.style.display = 'block';
        }
    }
}

// Usuwa paletę z DOM bez przeładowania strony
function removePalletFromDOM(palletId, message) {
    closePalletModal();
    
    // Usuń z globalnej tablicy danych allWarehouseItems, aby uniknąć ponownego wyrenderowania przez filterTable
    allWarehouseItems = allWarehouseItems.filter(item => String(item.id) !== String(palletId));
    if (typeof currentFilteredItems !== 'undefined') {
        currentFilteredItems = currentFilteredItems.filter(item => String(item.id) !== String(palletId));
    }
    
    // Znajdź i usuń wiersz tabeli oraz kafelek
    const row = document.querySelector(`tr[data-id="${palletId}"]`);
    const card = document.querySelector(`.pallet-card[data-id="${palletId}"]`);
    
    [row, card].forEach(el => {
        if (!el) return;
        el.style.transition = 'opacity 0.3s ease, transform 0.3s ease';
        el.style.opacity = '0';
        el.style.transform = 'scale(0.95)';
        setTimeout(() => el.remove(), 320);
    });
    
    // Pokaż toast zamiast alert
    if (typeof showToast === 'function') {
        showToast(message || 'Operacja wykonana pomyślnie.', 'success');
    }
}



