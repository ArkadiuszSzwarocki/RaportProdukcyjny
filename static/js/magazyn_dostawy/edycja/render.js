// render.js


function notifyReadOnly() {
        if (typeof showToast === 'function') {
            showToast('Status OCZEKUJE: formularz wydania działa w trybie podglądu.', 'warning');
        } else if (typeof AppDialog !== 'undefined') {
            AppDialog.alert('Status OCZEKUJE: formularz wydania działa w trybie podglądu.');
        }
    }

function handleProductNameBlur(index, inputEl) {
    if (!inputEl) return;
    const rawVal = (inputEl.value || '').trim();
    if (!rawVal) {
        updateItem(index, 'productName', '');
        return;
    }
    const canonical = typeof findCanonicalProductName === 'function' ? findCanonicalProductName(rawVal) : null;
    if (canonical) {
        inputEl.value = canonical;
        updateItem(index, 'productName', canonical);
    } else {
        inputEl.value = '';
        updateItem(index, 'productName', '');
        if (typeof AppDialog !== 'undefined' && AppDialog.toast) {
            AppDialog.toast(`Produkt "${rawVal}" nie istnieje w słowniku! Wybierz produkt z listy.`, 'danger');
        } else if (typeof showToast === 'function') {
            showToast(`Produkt "${rawVal}" nie istnieje w słowniku! Wybierz produkt z listy.`, 'warning');
        } else {
            alert(`Produkt "${rawVal}" nie istnieje w słowniku! Wybierz produkt z listy.`);
        }
    }
}

function toggleFlowHelp() {
        const panel = document.getElementById('flowHelpPanel');
        if (!panel) {
            return;
        }
        panel.style.display = panel.style.display === 'none' || !panel.style.display ? 'block' : 'none';
    }

function hideDraftDecisionBanner() {
        const banner = document.getElementById('draftDecisionBanner');
        if (banner) {
            banner.style.display = 'none';
        }
    }

function showDraftDecisionBanner(draft) {
        const banner = document.getElementById('draftDecisionBanner');
        if (!banner) {
            return;
        }

        const meta = document.getElementById('draftDecisionMeta');
        const savedAt = draft && draft.saved_at ? new Date(draft.saved_at) : null;
        const savedAtText = savedAt && !Number.isNaN(savedAt.getTime())
            ? savedAt.toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' })
            : 'niedawno';
        const itemsCount = draft && Array.isArray(draft.items) ? draft.items.length : 0;

        if (meta) {
            meta.textContent = `Przywrócono roboczą wersję (${itemsCount} palet, godz. ${savedAtText}). Zeskanowane pozycje są zachowane w tabeli.`;
        }

        banner.style.display = 'block';
    }

function continueDraftEntry() {
        if (!pendingDraftToDecide) {
            hideDraftDecisionBanner();
            return;
        }
        restoreDraftState(pendingDraftToDecide, { silentToast: false });
        pendingDraftToDecide = null;
        hideDraftDecisionBanner();
        renderItems();
        updateSaveButtonState();
        if (typeof syncDraftPallets === 'function') {
            syncDraftPallets();
        }
    }

function startFreshEntry() {
        if (window.EdycjaConfig.dostawaId) {
            cancelTransferForm();
            return;
        }
        const hasActiveData = items && items.length > 0 && items.some(i => i.nr_palety || i.productName || parseFloat(i.quantity) > 0);
        if (hasActiveData) {
            if (!confirm('Czy na pewno chcesz wyczyścić formularz i usunąć wszystkie wprowadzone palety?')) {
                return;
            }
        }
        if (typeof unlockDraftPallets === 'function' && items && items.length > 0) {
            unlockDraftPallets(items);
        }
        clearDraftState();
        pendingDraftToDecide = null;
        hideDraftDecisionBanner();

        items = [];
        copiedRowsInfoByItem = {};
        palletPickerState = null;

        const countInput = document.getElementById('pallet_count');
        const scannerInput = document.getElementById('scanner_input');
        const bypassInput = document.getElementById('skip_warehouse_lookup');
        if (countInput) countInput.value = '0';
        if (scannerInput) scannerInput.value = '';
        if (bypassInput) bypassInput.checked = false;

        addEmptyRow();
        renderItems();
        updateSaveButtonState();
        if (typeof showToast === 'function') {
            showToast('Formularz został wyczyszczony i odblokowano palety.', 'info');
        }
    }

function renderLocationSuggestionOptions(suggestions) {
        const dataList = ensureLocationSuggestionsList();
        dataList.innerHTML = '';

        (suggestions || []).forEach(code => {
            const normalizedCode = normalizeLocation(code);
            if (!normalizedCode) {
                return;
            }
            const option = document.createElement('option');
            option.value = normalizedCode;
            dataList.appendChild(option);
        });
    }

function handleLocationSuggestInput(inputElement) {
        if (!inputElement) {
            return;
        }
        inputElement.value = normalizeLocation(inputElement.value);
        queueLocationSuggestions(inputElement.value);
    }

function renderSaveInfo(saveInfo, variant, messages) {
        if (!saveInfo) {
            return;
        }

        if (!Array.isArray(messages) || messages.length === 0) {
            saveInfo.style.display = 'none';
            saveInfo.innerHTML = '';
            return;
        }

        const isSuccess = variant === 'success';
        saveInfo.style.display = 'block';
        saveInfo.style.background = isSuccess ? '#ecfdf5' : '#fff7ed';
        saveInfo.style.border = `1px solid ${isSuccess ? '#86efac' : '#fed7aa'}`;
        saveInfo.style.color = isSuccess ? '#166534' : '#9a3412';

        const marker = isSuccess ? '✓' : '•';
        saveInfo.innerHTML = messages
            .map(msg => `<div style="line-height: 1.35; margin: 1px 0;">${marker} ${escapeAttr(msg)}</div>`)
            .join('');
    }

function updateSaveButtonState() {
        const saveBtn = document.getElementById('save_transfer_btn');
        const saveInfo = document.getElementById('save_transfer_info');
        const targetInput = document.getElementById('lokalizacja_do');
        if (!saveBtn) {
            return;
        }

        const blockers = getSaveBlockers();
        const enabled = blockers.length === 0;
        saveBtn.disabled = !enabled;
        saveBtn.style.opacity = enabled ? '1' : '0.55';
        saveBtn.style.cursor = enabled ? 'pointer' : 'not-allowed';

        const targetLoc = targetInput ? targetInput.value : '';
        const highlightTarget = !isFilled(targetLoc) && Array.isArray(items) && items.length > 0;
        if (targetInput) {
            targetInput.style.border = highlightTarget ? '2px solid #dc2626' : '1px solid #e2e8f0';
            targetInput.style.boxShadow = highlightTarget ? 'inset 0 0 0 1px rgba(220,38,38,0.08)' : 'none';
        }

        if (enabled) {
            saveBtn.title = '';
            renderSaveInfo(saveInfo, 'success', ['Formularz kompletny. Możesz kliknąć PRZESUŃ.']);
        } else {
            saveBtn.title = blockers[0] || 'Przycisk jest tymczasowo zablokowany.';
            renderSaveInfo(saveInfo, 'warning', blockers);
        }
    }

function renderItems() {
        const countInput = document.getElementById('pallet_count');
        if (countInput) countInput.value = String(items.length);
        const tbody = document.querySelector('#itemsTable tbody');
        const noItems = document.getElementById('noItemsMsg');
        const disabledAttr = READ_ONLY_MODE ? 'disabled' : '';
        const targetLoc = getCurrentTargetLocation();
        tbody.innerHTML = '';
        
        if (items.length === 0) {
            noItems.style.display = 'block';
            copiedRowsInfoByItem = {};
            
            document.getElementById('th_paleta').style.display = 'none';
            document.getElementById('th_partia').style.display = 'none';
            document.getElementById('th_prod').style.display = 'none';
            document.getElementById('th_przyd').style.display = 'none';
            
            updateSaveButtonState();
            return;
        }
        noItems.style.display = 'none';

        const hasManual = items.some(it => it.is_manual);
        const anyHasPaleta = hasManual || items.some(it => isFilled(it.nr_palety));
        const anyHasPartia = hasManual || items.some(it => isFilled(it.nr_partii));
        const anyHasProd = hasManual || items.some(it => isFilled(it.data_produkcji));
        const anyHasPrzyd = hasManual || items.some(it => isFilled(it.data_przydatnosci));

        document.getElementById('th_paleta').style.display = anyHasPaleta ? 'table-cell' : 'none';
        document.getElementById('th_partia').style.display = anyHasPartia ? 'table-cell' : 'none';
        document.getElementById('th_prod').style.display = anyHasProd ? 'table-cell' : 'none';
        document.getElementById('th_przyd').style.display = anyHasPrzyd ? 'table-cell' : 'none';

        items.forEach((item, index) => {
            const row = document.createElement('tr');
            const isAccepted = Boolean(item && (item.accepted || item.lokalizacja_przyjecia));
            const isRejected = Boolean(item && item.rejected);
            const itemDisabledAttr = (READ_ONLY_MODE || isAccepted || isRejected) ? 'disabled' : '';

            row.style.background = isRejected ? '#fef2f2' : (isAccepted ? '#f0fdf4' : (item.is_manual ? '#f8fafc' : (index % 2 === 0 ? '#fff' : '#fcfcfc')));
            row.style.borderBottom = '2px solid #e2e8f0';

            const quantityValue = getItemQuantity(item);
            const unitValue = getItemUnit(item);
            const validation = getItemValidationMap(item, targetLoc);
            const productBorderStyle = isAccepted ? 'border: 1px solid #86efac;' : getValidationBorderStyle(validation.productName);
            const sourceBorderStyle = isAccepted ? 'border: 1px solid #86efac;' : getValidationBorderStyle(validation.sourceSpot);
            const quantityBorderStyle = isAccepted ? 'border: 1px solid #86efac;' : getValidationBorderStyle(validation.quantity);
            const unitBorderStyle = isAccepted ? 'border: 1px solid #86efac;' : getValidationBorderStyle(validation.unit);
            const batchBorderStyle = getValidationBorderStyle(validation.nr_partii);
            const prodDateBorderStyle = getValidationBorderStyle(validation.data_produkcji);
            const expiryDateBorderStyle = getValidationBorderStyle(validation.data_przydatnosci);
            const copiedFromNumber = getCopiedFromNumber(item, index);
            const copyButtonHtml = (index > 0 && !isAccepted)
                ? `<button ${itemDisabledAttr} onclick="copyItem(${index})" title="Kopiuj dane z palety nr ${index}" style="background:none; border:none; color:#0ea5e9; cursor:pointer;">
                        <span class="material-icons" style="font-size:20px;">content_copy</span>
                   </button>`
                : '';
            const printButtonHtml = `<button type="button" onclick="previewItemLabel(${index})" title="Drukuj / podgląd etykiety" style="background:none; border:none; color:#10b981; cursor:pointer;">
                    <span class="material-icons" style="font-size:20px;">print</span>
                </button>`;
            const showWarning = (hasErr) => (!isAccepted && hasErr && formSubmitAttempted) ? `<span class="material-icons" style="color: #dc2626; font-size: 16px; position: absolute; right: 18px; top: 17px; pointer-events: none;">warning</span>` : '';

            row.innerHTML = `
                <td style="padding: 10px 20px; font-size: 13px; color: #64748b; vertical-align: middle; font-weight: 800; white-space: nowrap;">
                    ${index + 1}
                    ${isRejected ? '<div style="color:#b91c1c;font-weight:800;font-size:10px;">ODRZUCONA</div>' : ''}
                    ${isAccepted ? `<div style="margin-top: 4px;"><span style="display:inline-flex; align-items:center; gap:2px; font-size: 9px; font-weight: 800; color: #15803d; background: #dcfce7; border: 1px solid #bbf7d0; border-radius: 4px; padding: 2px 5px;"><span class="material-icons" style="font-size:10px;">check_circle</span> PRZYJĘTA (${escapeAttr(item.lokalizacja_przyjecia || item.sourceSpot || '')})</span></div>` : ''}
                </td>
                <td style="padding: 8px 10px; border: none; position: relative;">
                    ${copiedFromNumber ? `<div style="font-size: 10px; font-weight: 700; color: #b91c1c; margin-bottom: 4px;">Skopiowano z palety nr ${copiedFromNumber}</div>` : ''}
                    <input type="text" ${itemDisabledAttr} value="${escapeAttr(item.productName || '')}" 
                           oninput="updateItem(${index}, 'productName', this.value)" 
                           onchange="handleProductNameBlur(${index}, this)"
                           onblur="handleProductNameBlur(${index}, this)"
                           list="productsList" placeholder="Wybierz produkt z listy"
                           style="width: 100%; height: 34px; ${productBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 13px; font-weight: 700; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 8px 10px; border: none; position: relative;">
                    ${showWarning(validation.sourceSpot)}
                      <input type="text" ${itemDisabledAttr} value="${escapeAttr(item.sourceSpot || '')}" oninput="updateItem(${index}, 'sourceSpot', this.value.toUpperCase())" onchange="updateItem(${index}, 'sourceSpot', this.value.toUpperCase())"
                          oninput="handleLocationSuggestInput(this)" onfocus="queueLocationSuggestions(this.value)" list="locationSuggestionsList" autocomplete="off"
                            placeholder="np. BF_MS01"
                            style="width: 100%; height: 34px; ${sourceBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 12px; font-weight: 700; text-transform: uppercase; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 8px 10px; border: none; position: relative;">
                    ${showWarning(validation.quantity)}
                    <input type="number" ${itemDisabledAttr} value="${escapeAttr(quantityValue)}"
                           oninput="updateItem(${index}, 'quantity', this.value)" onchange="updateItem(${index}, 'quantity', this.value)" placeholder=""
                           style="width: 100%; height: 34px; ${quantityBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 13px; text-align: right; font-weight: 700; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 8px 10px; border: none; position: relative;">
                    ${unitValue === 'kg' && item.is_manual ? `<button type="button" ${itemDisabledAttr} onclick="convertDeliveryFilmKg(${index})" style="margin:4px 0;padding:6px;border:1px solid #93c5fd;border-radius:6px;background:#eff6ff;color:#1d4ed8;white-space:normal;">Folia: przelicz kg → szt.</button>` : ''}
                    ${item.filmWeightKg != null ? `<small style="display:block;">${escapeAttr(String(item.filmWeightKg))} kg → ${escapeAttr(String(quantityValue))} szt.</small>` : ''}
                    ${showWarning(validation.unit)}
                    <select ${itemDisabledAttr} onchange="updateItem(${index}, 'unit', this.value)"
                            style="width: 100%; height: 34px; ${unitBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 13px; font-weight: 700; box-sizing: border-box; min-width: 0; background: white;">
                        <option value="" ${unitValue === '' ? 'selected' : ''}>--</option>
                        <option value="kg" ${unitValue === 'kg' ? 'selected' : ''}>kg</option>
                        <option value="szt" ${unitValue === 'szt' ? 'selected' : ''}>szt</option>
                    </select>
                </td>
                <td style="padding: 8px 10px; border: none; ${anyHasPaleta ? '' : 'display:none;'}">
                    <input type="text" ${itemDisabledAttr} value="${escapeAttr(item.nr_palety || '')}" oninput="updateItem(${index}, 'nr_palety', this.value.toUpperCase())" onchange="updateItem(${index}, 'nr_palety', this.value.toUpperCase())"
                           placeholder="Nr SSCC"
                           style="width: 100%; height: 34px; border: 1px solid #e2e8f0; border-radius: 4px; padding: 0 8px; font-size: 12px; font-weight: 600; box-sizing: border-box; min-width: 0; text-transform: uppercase;">
                </td>
                <td style="padding: 8px 10px; border: none; ${anyHasPartia ? '' : 'display:none;'}">
                    <input type="text" ${itemDisabledAttr} value="${escapeAttr(item.nr_partii || '')}" oninput="updateItem(${index}, 'nr_partii', this.value)" onchange="updateItem(${index}, 'nr_partii', this.value)"
                           placeholder="Nr partii"
                           style="width: 100%; height: 34px; ${batchBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 12px; font-weight: 600; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 8px 10px; border: none; ${anyHasProd ? '' : 'display:none;'}">
                    <input type="date" ${itemDisabledAttr} value="${escapeAttr(item.data_produkcji || '')}" oninput="updateItem(${index}, 'data_produkcji', this.value)" onchange="updateItem(${index}, 'data_produkcji', this.value)"
                           title="Data produkcji"
                           style="width: 100%; height: 34px; ${prodDateBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 12px; font-weight: 600; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 8px 10px; border: none; ${anyHasPrzyd ? '' : 'display:none;'}">
                    <input type="date" ${itemDisabledAttr} value="${escapeAttr(item.data_przydatnosci || '')}" oninput="updateItem(${index}, 'data_przydatnosci', this.value)" onchange="updateItem(${index}, 'data_przydatnosci', this.value)"
                           title="Data przydatności"
                           style="width: 100%; height: 34px; ${expiryDateBorderStyle} border-radius: 4px; padding: 0 8px; font-size: 12px; font-weight: 600; box-sizing: border-box; min-width: 0;">
                </td>
                <td style="padding: 10px 20px; text-align: center; vertical-align: middle;">
                    <div style="display: inline-flex; align-items: center; gap: 6px;">
                        ${copyButtonHtml}
                        ${printButtonHtml}
                        ${isAccepted 
                            ? `<span class="material-icons" style="font-size:20px; color:#16a34a;" title="Paleta przyjęta">check_circle</span>` 
                            : `<button ${itemDisabledAttr} onclick="removeItem(${index})" title="Usuń paletę nr ${index + 1}" style="background:none; border:none; color:#ef4444; cursor:pointer;">
                                <span class="material-icons" style="font-size:20px;">delete</span>
                               </button>`}
                    </div>
                </td>
            `;
            tbody.appendChild(row);
        });

        updateSaveButtonState();
        updateActiveOrderBadges();
    }

function updateActiveOrderBadges() {
        const badgeElements = document.querySelectorAll('.order-item-badge');
        if (!badgeElements || badgeElements.length === 0) return;

        const addedTotals = {};
        if (typeof items !== 'undefined' && Array.isArray(items)) {
            items.forEach(function(item) {
                const pName = String(item.productName || item.nazwa || '').trim().toLowerCase();
                if (!pName) return;
                const weight = parseFloat(item.netWeight || item.unitsPerPallet || 0) || 0;
                addedTotals[pName] = (addedTotals[pName] || 0) + weight;
            });
        }

        function normStr(s) {
            if (!s) return '';
            s = String(s).trim().toLowerCase();
            const repl = {'ą':'a','ć':'c','ę':'e','ł':'l','ń':'n','ó':'o','ś':'s','ź':'z','ż':'z'};
            for (let k in repl) {
                s = s.split(k).join(repl[k]);
            }
            return s.replace(/[^a-z0-9]/g, '');
        }

        badgeElements.forEach(function(badge) {
            const rawProd = badge.getAttribute('data-prod') || '';
            const targetQty = parseFloat(badge.getAttribute('data-target-qty')) || 0;
            const normProd = normStr(rawProd);

            let currentAddedKg = 0;
            for (let pKey in addedTotals) {
                const normKey = normStr(pKey);
                if (normKey === normProd || (normProd.length > 3 && (normKey.includes(normProd) || normProd.includes(normKey)))) {
                    currentAddedKg += addedTotals[pKey];
                }
            }

            const textSpan = badge.querySelector('.badge-text');
            const iconSpan = badge.querySelector('.badge-icon');

            if (currentAddedKg >= targetQty) {
                badge.style.background = '#dcfce7';
                badge.style.borderColor = '#86efac';
                badge.style.color = '#14532d';
                if (textSpan) textSpan.innerHTML = `<strong>${rawProd}</strong>: ${currentAddedKg.toFixed(1)} / ${targetQty.toFixed(1)} kg`;
                if (iconSpan) {
                    iconSpan.textContent = 'check_circle';
                    iconSpan.style.color = '#16a34a';
                }
            } else {
                badge.style.background = '#fee2e2';
                badge.style.borderColor = '#fca5a5';
                badge.style.color = '#7f1d1d';
                if (textSpan) textSpan.innerHTML = `<strong>${rawProd}</strong>: ${currentAddedKg.toFixed(1)} / ${targetQty.toFixed(1)} kg`;
                if (iconSpan) {
                    iconSpan.textContent = 'warning';
                    iconSpan.style.color = '#dc2626';
                }
            }
        });
    }

function addEmptyRow() {
        if (READ_ONLY_MODE) {
            notifyReadOnly();
            return;
        }
        items.push(buildEmptyItem());
        const countInput = document.getElementById('pallet_count');
        countInput.value = items.length;
        saveDraftState();
        renderItems();
    }

function copyItem(index) {
        if (READ_ONLY_MODE) {
            notifyReadOnly();
            return;
        }
        if (index <= 0) {
            return;
        }

        const source = items[index - 1];
        const target = items[index];
        if (!source || !target) {
            return;
        }

        target.productName = source.productName || '';
        target.nr_partii = source.nr_partii || '';
        target.data_produkcji = source.data_produkcji || '';
        target.data_przydatnosci = source.data_przydatnosci || '';
        const sourceUnit = getItemUnit(source);
        if (sourceUnit === 'szt') {
            target.packageForm = 'packaging';
        } else if (sourceUnit === 'kg') {
            target.packageForm = 'bags';
        } else {
            target.packageForm = '';
        }
        target.sourceSpot = source.sourceSpot || getDefaultSourceSpot();

        const copiedQty = getItemQuantity(source);
        if (!(copiedQty === '' || copiedQty === null || copiedQty === undefined)) {
            if (getItemUnit(source) === 'szt') {
                target.unitsPerPallet = copiedQty;
                target.netWeight = '';
            } else {
                target.netWeight = copiedQty;
                target.unitsPerPallet = '';
            }
        } else {
            target.netWeight = '';
            target.unitsPerPallet = '';
        }

        setCopiedFromNumber(target, index, index);

        saveDraftState();
        renderItems();
    }

function previewItemLabel(index) {
    const item = items[index];
    if (!item) return;
    const nrPalety = item.nr_palety || '---';
    const productName = item.productName || 'Brak nazwy';
    const batch = item.nr_partii || '---';
    const dateProd = item.data_produkcji || '---';
    const dateExp = item.data_przydatnosci || '---';
    const qty = getItemQuantity(item) || 0;
    const unit = getItemUnit(item) || 'kg';
    const pType = unit === 'szt' ? 'packaging' : 'surowiec';

    const params = new URLSearchParams({
        nr_palety: nrPalety,
        product_name: productName,
        nr_partii: batch,
        data_produkcji: dateProd,
        data_przydatnosci: dateExp,
        qty: qty,
        p_type: pType,
        linia: (window.EdycjaConfig && window.EdycjaConfig.linia) || 'PSD'
    });
    window.open(`/magazyn-dostawy/podglad-etykiety?${params.toString()}`, '_blank', 'noopener');
}

function updateLiveTransferUI(statusInfo) {
    if (!statusInfo) return;
    const banner = document.getElementById('liveTransferBanner');
    const badge = document.getElementById('liveTransferBadge');
    const title = document.getElementById('liveTransferBannerTitle');
    const subtitle = document.getElementById('liveTransferBannerSubtitle');
    const wzBtn = document.getElementById('liveTransferWzBtn');
    const saveBtn = document.getElementById('save_transfer_btn');

    if (banner) {
        banner.style.display = 'flex';
    }

    const acceptedCount = statusInfo.accepted_count || 0;
    const totalItems = statusInfo.total_items || items.length || 0;

    if (badge) {
        badge.textContent = `Przyjęto: ${acceptedCount} / ${totalItems}`;
        badge.style.background = (statusInfo.all_accepted && totalItems > 0) ? '#15803d' : '#2563eb';
    }

    if (statusInfo.all_accepted && totalItems > 0) {
        if (title) {
            title.textContent = `🎉 Wszystkie palety (${totalItems}) zostały przyjęte w locie!`;
            title.style.color = '#15803d';
        }
        if (subtitle) {
            subtitle.textContent = `Zlecenie #${statusInfo.order_ref || statusInfo.dostawa_id} pozostaje otwarte. Możesz dołożyć palety lub zamknąć je na liście przesunięć.`;
            subtitle.style.color = '#166534';
        }
        if (wzBtn) {
            wzBtn.style.display = 'inline-flex';
            wzBtn.href = `/magazyn-dostawy/raport-przesuniecia/${statusInfo.dostawa_id}`;
        }
        if (saveBtn) {
            saveBtn.textContent = 'ZAPISZ OTWARTE PRZESUNIĘCIE';
            saveBtn.onclick = savePrzesuniecie;
        }
    } else {
        if (title) {
            title.textContent = `📦 Przesunięcie w locie aktywne (Zlecenie #${statusInfo.order_ref || statusInfo.dostawa_id})`;
            title.style.color = '#1e3a8a';
        }
        if (subtitle) {
            subtitle.textContent = 'Magazynier docelowy może na bieżąco odstawiać palety na regały skanerem.';
            subtitle.style.color = '#1d4ed8';
        }
        if (wzBtn) {
            wzBtn.style.display = 'none';
        }
    }
}


async function convertDeliveryFilmKg(index) {
    const item = items[index];
    if (READ_ONLY_MODE || !item || item.accepted || item.rejected) return;
    const name = item.productName;
    const weight = Number(String(getItemQuantity(item)).replace(',', '.'));
    if (!name || !Number.isFinite(weight) || weight <= 0) { alert('Wybierz folię i podaj dodatnią wagę netto w kg.'); return; }
    try {
        const response = await fetch('/magazyn/inwentaryzacja/api/tasmy-przelicz', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({nazwa:name,weight_kg:weight})});
        const result = await response.json();
        if (!response.ok || !result.success) throw Error(result.message || 'Nie udało się przeliczyć folii.');
        if (items[index] !== item || item.productName !== name || Number(getItemQuantity(item)) !== weight) return;
        item.packageForm = 'packaging';
        item.unit = 'szt';
        item.type = 'opakowanie';
        item.scannedType = 'opakowanie';
        setItemQuantity(index, result.pieces);
        item.filmWeightKg = weight;
        item.filmBagWeightKg = result.bag_weight_kg;
        saveDraftState(); renderItems();
    } catch (error) { alert(error.message); }
}
