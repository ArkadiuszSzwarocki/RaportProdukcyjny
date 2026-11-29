// state.js
let items = window.EdycjaConfig.items || [];
let formSubmitAttempted = false;
let copiedRowsInfoByItem = {};
let palletPickerState = null;
let pendingDraftToDecide = null;


function getDraftModeFromUrl() {
        try {
            const params = new URLSearchParams(window.location.search || '');
            return String(params.get('draft') || '').trim().toLowerCase();
        } catch (error) {
            return '';
        }
    }

function getStoredDraftState() {
        try {
            const raw = window.localStorage.getItem(FORM_DRAFT_KEY);
            if (!raw) {
                return null;
            }
            const draft = JSON.parse(raw);
            if (!draft || !Array.isArray(draft.items)) {
                return null;
            }
            return draft;
        } catch (error) {
            console.warn('getStoredDraftState error', error);
            return null;
        }
    }

function hasDraftItems(draft) {
        if (!draft || !Array.isArray(draft.items) || draft.items.length === 0) {
            return false;
        }
        return draft.items.some(item => {
            if (!item) return false;
            const nr = String(item.nr_palety || item.sourcePalletNo || '').trim();
            const prod = String(item.productName || item.nazwa || '').trim();
            const qty = parseFloat(item.quantity) || 0;
            return nr !== '' || prod !== '' || qty > 0;
        });
    }

function saveDraftState() {
        if (READ_ONLY_MODE) {
            return;
        }

        try {
            const sourceInput = document.getElementById('lokalizacja_z');
            const countInput = document.getElementById('pallet_count');
            const orderRefInput = document.getElementById('order_ref');
            const bypassInput = document.getElementById('skip_warehouse_lookup');

            const draft = {
                dostawa_id: window.EdycjaConfig.dostawaId || null,
                lokalizacja_z: sourceInput ? sourceInput.value : '',
                pallet_count: countInput ? countInput.value : '0',
                order_ref: orderRefInput ? orderRefInput.value : '',
                skip_warehouse_lookup: !!(bypassInput && bypassInput.checked),
                items: items,
                copyMarkers: copiedRowsInfoByItem,
                saved_at: new Date().toISOString(),
            };

            if (!hasDraftItems(draft)) {
                clearDraftState();
                return;
            }

            // One open document can have an old "new" key and an edit key.
            // Retain the current snapshot, without touching unrelated drafts.
            if (draft.dostawa_id) {
                for (let index = window.localStorage.length - 1; index >= 0; index--) {
                    const key = window.localStorage.key(index);
                    if (key === FORM_DRAFT_KEY || !key || !key.startsWith('magazyn_dostawy_draft_')) continue;
                    try {
                        if (JSON.parse(window.localStorage.getItem(key)).dostawa_id === draft.dostawa_id) window.localStorage.removeItem(key);
                    } catch (_) {}
                }
            }
            window.localStorage.setItem(FORM_DRAFT_KEY, JSON.stringify(draft));
            try {
                window.dispatchEvent(new CustomEvent('draftStateChanged', { detail: { key: FORM_DRAFT_KEY, hasDraft: true } }));
                if (typeof window.updateSidebarDraftBadges === 'function') {
                    window.updateSidebarDraftBadges();
                }
            } catch (evErr) {}
        } catch (error) {
            console.warn('saveDraftState error', error);
        }
    }

function restoreDraftState(draftOverride = null, options = {}) {
        if (READ_ONLY_MODE) {
            return false;
        }

        try {
            const draft = draftOverride || getStoredDraftState();
            if (!draft || !Array.isArray(draft.items)) {
                return false;
            }

            const sourceInput = document.getElementById('lokalizacja_z');
            const countInput = document.getElementById('pallet_count');
            const orderRefInput = document.getElementById('order_ref');
            const bypassInput = document.getElementById('skip_warehouse_lookup');

            if (sourceInput) sourceInput.value = draft.lokalizacja_z || '';
            if (orderRefInput && draft.order_ref) orderRefInput.value = draft.order_ref || '';
            if (bypassInput) bypassInput.checked = !!draft.skip_warehouse_lookup;

            items = draft.items;
            if (countInput) countInput.value = String(items.length);

            copiedRowsInfoByItem = {};
            if (draft.copyMarkers && typeof draft.copyMarkers === 'object') {
                copiedRowsInfoByItem = draft.copyMarkers;
            } else if (draft.rowCopyInfo && typeof draft.rowCopyInfo === 'object') {
                const legacyTargetId = String(draft.rowCopyInfo.targetItemId || '').trim();
                const legacyFromRow = parseInt(draft.rowCopyInfo.fromRowNumber, 10);
                if (legacyTargetId !== '' && !Number.isNaN(legacyFromRow)) {
                    copiedRowsInfoByItem[legacyTargetId] = legacyFromRow;
                }
            }

            if (!options.silentToast && typeof showToast === 'function') {
                showToast('Przywrócono zapisany formularz roboczy.', 'info');
            }

            return true;
        } catch (error) {
            console.warn('restoreDraftState error', error);
            return false;
        }
    }

function clearDraftState(documentId = null) {
        try {
            const activeId = documentId || window.EdycjaConfig.dostawaId;
            if (activeId) {
                for (let index = window.localStorage.length - 1; index >= 0; index--) {
                    const key = window.localStorage.key(index);
                    if (!key || !key.startsWith('magazyn_dostawy_draft_')) continue;
                    try {
                        if (JSON.parse(window.localStorage.getItem(key)).dostawa_id === activeId) window.localStorage.removeItem(key);
                    } catch (_) {}
                }
            }
            window.localStorage.removeItem(FORM_DRAFT_KEY);
            try {
                window.dispatchEvent(new CustomEvent('draftStateChanged', { detail: { key: FORM_DRAFT_KEY, hasDraft: false } }));
                if (typeof window.updateSidebarDraftBadges === 'function') {
                    window.updateSidebarDraftBadges();
                }
            } catch (evErr) {}
        } catch (error) {
            console.warn('clearDraftState error', error);
        }
    }

function updateItem(index, key, value) {
        if (READ_ONLY_MODE) {
            notifyReadOnly();
            return;
        }

        clearCopiedMarker(items[index], index);
        if (['quantity', 'unit', 'productName'].includes(key)) {
            delete items[index].filmWeightKg; delete items[index].filmBagWeightKg;
            delete items[index].unit;
        }

        if (key === 'quantity') {
            setItemQuantity(index, value);
            saveDraftState();
            renderItems();
            return;
        }

        if (key === 'unit') {
            items[index].unit = value;
            const currentQuantity = getItemQuantity(items[index]);
            if (value === 'szt') {
                items[index].packageForm = 'packaging';
                setItemQuantity(index, currentQuantity);
            } else if (value === 'kg') {
                items[index].packageForm = 'bags';
                setItemQuantity(index, currentQuantity);
            } else {
                items[index].packageForm = '';
            }
            saveDraftState();
            renderItems();
            return;
        }

        if (key === 'nr_palety' || key === 'productName' || key === 'sourceSpot') {
            value = typeof extractSSCCFromScan === 'function' ? extractSSCCFromScan(value) : value;
        }

        if (key === 'productName' && value) {
            const canonical = typeof findCanonicalProductName === 'function' ? findCanonicalProductName(value) : null;
            if (canonical) {
                value = canonical;
            }
        }

        items[index][key] = value;
        saveDraftState();
        renderItems();
    }

function removeItem(index) {
        if (READ_ONLY_MODE) {
            notifyReadOnly();
            return;
        }
        const removedItems = items.splice(index, 1);
        const removed = removedItems && removedItems.length ? removedItems[0] : null;
        if (removed) {
            clearCopiedMarker(removed, index);
            if (typeof unlockDraftPallets === 'function') {
                unlockDraftPallets([removed]);
            }
            if (typeof removeLiveTransferItem === 'function') {
                removeLiveTransferItem(removed);
            }
        }
        const countInput = document.getElementById('pallet_count');
        countInput.value = items.length;
        saveDraftState();
        renderItems();
    }
