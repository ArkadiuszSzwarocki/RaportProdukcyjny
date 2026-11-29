/* ─── Scanner Flow Controller, Dispatch & Main Input Listener ─── */

let currentPallet = null;
let bagCount = 0;
let pendingProductionLoc = null;
let pendingLP01Loc = 'LP01';
let scanTimeout = null;
let isProcessingScan = false;
let processingSafetyTimer = null;
let lastScannedCode = '';
let lastScannedTime = 0;

function getScanInput() {
  return document.getElementById('scanInput');
}

// Global accessor so any module referencing scanInput always gets the live DOM element
try {
  Object.defineProperty(window, 'scanInput', {
    get: function() {
      return document.getElementById('scanInput');
    },
    configurable: true
  });
} catch (_) {}

function refreshSidebarBadgesSilently() {
  if (typeof window.refreshSidebarBadges === 'function') {
    try {
      window.refreshSidebarBadges();
    } catch (_) {}
  }
}

function resetLocationInputDetection() {
  clearTimeout(scanTimeout);
  scanTimeout = null;
}

function resetScanner(options = {}) {
  clearTimeout(scanTimeout);
  scanTimeout = null;
  isProcessingScan = false;
  if (processingSafetyTimer) {
    clearTimeout(processingSafetyTimer);
    processingSafetyTimer = null;
  }
  lastScannedCode = '';
  lastScannedTime = 0;

  hidePallet();
  hideStation();
  if (typeof clearPalletSuggestions === 'function') clearPalletSuggestions();
  resetLocationInputDetection();

  const scanInput = getScanInput();
  if (scanInput) {
    scanInput.value = '';
    scanInput.style.borderColor = '';
    scanInput.style.borderWidth = '';
    scanInput.placeholder = 'Zeskanuj kod lub wpisz ostatnie 6 cyfr numeru palety';
    scanInput.disabled = false;
    scanInput.focus();
  }
  
  const mainTitle = document.getElementById('scanTitleText');
  if (mainTitle) mainTitle.textContent = 'Skanuj kod regału lub palety';
  const titleIcon = document.getElementById('scanTitleIcon');
  if (titleIcon) {
    titleIcon.textContent = 'barcode_reader';
    titleIcon.style.color = 'var(--primary-color, #3b82f6)';
  }
  const iconEl = document.querySelector('.input-icon');
  if (iconEl) iconEl.style.color = '';
  
  if (!options.silent) showToast('🔄 Skaner gotowy do nowego skanu', 'info');
}

function setProcessingState(processing) {
  isProcessingScan = processing;
  if (processingSafetyTimer) {
    clearTimeout(processingSafetyTimer);
    processingSafetyTimer = null;
  }
  if (processing) {
    // Safety fallback: never allow scanner to stay locked longer than 7 seconds
    processingSafetyTimer = setTimeout(() => {
      if (isProcessingScan) {
        console.warn('Scanner processing safety timeout reached - unlocking.');
        isProcessingScan = false;
        const scanInput = getScanInput();
        if (scanInput) {
          scanInput.focus();
        }
      }
    }, 7000);
  }
}

function triggerScan() {
  clearTimeout(scanTimeout);
  scanTimeout = null;
  const scanInput = getScanInput();
  if (!scanInput) return;

  if (isProcessingScan) {
    console.warn('Skaner jest w trakcie przetwarzania, pomijam duplikat.');
    return;
  }

  const rawCode = scanInput.value.trim();
  const code = extractSSCCFromScan(rawCode);
  if (code !== rawCode) {
    scanInput.value = code;
  }

  if (typeof isPalletSuffixSearch === 'function' && isPalletSuffixSearch(code)) {
    requestPalletSuggestions(code);
    return;
  }

  if (!code) {
    const started = requestHardwareScanTrigger();
    if (started) {
      showToast('Aktywuję laser skanera...', 'success');
    } else {
      showToast('Wpisz lub zeskanuj kod (użyj spustu skanera).', 'warn');
    }
    return;
  }

  const now = Date.now();
  // Prevent duplicate execution within 200ms for identical code
  if (code === lastScannedCode && (now - lastScannedTime) < 200) {
    return;
  }
  lastScannedCode = code;
  lastScannedTime = now;

  if (!navigator.onLine) {
    void saveOfflineLookup(code);
    return;
  }

  const isRack = /^R[0-9]{6}$/i.test(code);
  if (currentPallet) {
    const curLocUpper = String(currentPallet.lokalizacja || '').trim().toUpperCase();
    const curSsccUpper = String(currentPallet.nr_palety || currentPallet.sscc || '').trim().toUpperCase();
    const scanUpper = code.toUpperCase();
    const isLp01PkgReturn = ['LP01', 'MASZYNA'].includes(curLocUpper)
      && typeof isLP01Packaging === 'function'
      && isLP01Packaging(currentPallet)
      && scanUpper.startsWith('OPK')
      && scanUpper !== curSsccUpper;
    if (isLp01PkgReturn && typeof returnRollToMotherPallet === 'function') {
      const scanInput = getScanInput();
      if (scanInput) scanInput.value = '';
      returnRollToMotherPallet(scanUpper);
      return;
    }
    if (!isRack && isPalletCode(code)) {
      lookupPallet(code);
    } else {
      doMoveFromMainInput(code);
    }
  } else {
    const upper = code.toUpperCase();
    if (upper === 'LP01' || upper === 'MASZYNA') {
      showToast('ℹ️ Wyświetlono stację LP01. Aby wydać materiał, najpierw zeskanuj paletę.', 'info');
    }
    lookupPallet(code);
  }
}

async function doMoveFromMainInput(loc) {
  loc = String(loc || '').trim().toUpperCase();
  if (!loc) return;

  if (isProcessingScan) {
    // Allow queueing / unlocking if previous finished
    return;
  }
  setProcessingState(true);

  const scanInput = getScanInput();
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
  resetLocationInputDetection();

  const isDeliveryTransfer = Boolean(
    currentPallet
    && currentPallet.is_transfer
    && currentPallet.transfer
    && currentPallet.transfer.is_magazyn_dostawy
  );

  if (currentPallet && currentPallet.receiving_required) {
    setProcessingState(false);
    showToast(currentPallet.status_info || 'Najpierw kliknij Odbierz / Przyjmij na stronie transferów.', 'warning');
    return;
  }

  if (isDeliveryTransfer) {
    const dostawaId = currentPallet.dostawa_id || (currentPallet.transfer && currentPallet.transfer.id);
    const itemId = currentPallet.item_id || (currentPallet.transfer && currentPallet.transfer.item_details && currentPallet.transfer.item_details.id) || currentPallet.id;
    if (!dostawaId || !itemId) {
      setProcessingState(false);
      showToast('❌ Nie udało się ustalić pozycji dostawy do przyjęcia.', 'danger');
      if (scanInput) scanInput.focus();
      return;
    }

    const trStatus = String((currentPallet.transfer && currentPallet.transfer.status) || '').toUpperCase();
    const itDetails = (currentPallet.transfer && currentPallet.transfer.item_details) || {};
    const palletStatus = String(itDetails.pallet_status || '').toUpperCase();
    const isPutawayFlow = trStatus === 'PUTAWAY_IN_PROGRESS' || palletStatus === 'PUTAWAY_PENDING';

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 8000);

      let res;
      if (isPutawayFlow) {
        res = await fetch(`/magazyn-dostawy/api/dostawy/${encodeURIComponent(dostawaId)}/confirm-putaway`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            item_id: itemId,
            lokalizacja: loc,
            strict_mode: false
          }),
          signal: controller.signal
        });
      } else {
        res = await fetch(`/magazyn-dostawy/api/przyjmij-pozycje/${encodeURIComponent(dostawaId)}`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            item_id: itemId,
            lokalizacja: loc,
            nr_partii: currentPallet.nr_partii || null,
            data_produkcji: currentPallet.data_produkcji || null,
            data_przydatnosci: currentPallet.data_przydatnosci || null,
            printer_id: null
          }),
          signal: controller.signal
        });
      }
      clearTimeout(timeoutId);

      const d = await res.json();
      showToast(scannerResponseMessage(d), d.success ? 'success' : 'danger');
      if (d.success) {
        hidePallet();
        refreshSidebarBadgesSilently();
      }
    } catch (e) {
      showToast('Błąd komunikacji: ' + (e.name === 'AbortError' ? 'Przekroczono limit czasu' : e), 'danger');
    } finally {
      setProcessingState(false);
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
    }
    return;
  }

  if (currentPallet && !currentPallet.is_transfer && (currentPallet.is_used_up || parseFloat(currentPallet.stan_magazynowy || 0) <= 0)) {
    setProcessingState(false);
    showToast(currentPallet.is_bucket
      ? 'To wiadro zostało już zużyte. Zeskanuj etykietę kolejnego napełnienia.'
      : '❌ Ta paleta została już zużyta do 0 kg i zarchiwizowana. Nie można jej przenieść.', 'danger');
    if (scanInput) {
      scanInput.value = '';
      scanInput.focus();
    }
    return;
  }

  if (currentPallet && currentPallet.is_bucket) {
    const cleanLoc = (loc || '').trim().toUpperCase().replace(/[\s\-_]/g, '');
    if (cleanLoc !== 'MI01' && cleanLoc !== 'MI1') {
      setProcessingState(false);
      showToast(`❌ Nieprawidłowy kod '${loc}'! Wiadro można wrzucić wyłącznie do mieszalnika MI01.`, 'danger');
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
      return;
    }

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 8000);
      const res = await fetch('/maluchy/api/dump-to-mixer', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
        body: JSON.stringify({
          kod_wiadra: currentPallet.bucket_label || currentPallet.kod_wiadra,
          plan_id: currentPallet.plan_id,
          mieszalnik_kod: 'MI01',
          linia: currentPallet.linia || (typeof LINIA !== 'undefined' ? LINIA : 'AGRO')
        }),
        signal: controller.signal
      });
      clearTimeout(timeoutId);
      const d = await res.json();
      showToast(scannerResponseMessage(d), d.success ? 'success' : 'danger');
      if (d.success) {
        hidePallet();
        refreshSidebarBadgesSilently();
      }
    } catch (e) {
      showToast('Błąd: ' + e, 'danger');
    } finally {
      setProcessingState(false);
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
    }
    return;
  }

  const isTransfer = Boolean(currentPallet && (currentPallet.is_transfer || currentPallet.is_magazyn_dostawy || currentPallet.transfer));
  if (currentPallet && currentPallet.is_blocked && !isTransfer) {
    setProcessingState(false);
    showToast('⛔ Ta paleta jest zablokowana ręcznie (blokada magazynowa) i nie może być przesuwana!', 'danger');
    if (scanInput) {
      scanInput.value = '';
      scanInput.focus();
    }
    return;
  }

  if (String(LINIA).toUpperCase() === 'AGRO' && ['LP01', 'MASZYNA'].includes(loc) &&
      currentPallet && currentPallet.scanned_roll_code &&
      ['LP01', 'MASZYNA'].includes(String(currentPallet.lokalizacja || '').toUpperCase())) {
    await swapScannedPreparedRoll(loc);
    return;
  }

  const isProduction = (loc.startsWith('BB') || loc.startsWith('MZ') || loc.startsWith('WZ') || loc.startsWith('LINIA') || loc.startsWith('Z') || loc.startsWith('KO') || (/^K\d+/i.test(loc)) || loc.startsWith('PSD') || loc.startsWith('MIX')) && !loc.startsWith('BF_') && !loc.startsWith('BF');
  
  if (isProduction) {
    if (currentPallet.inventory_type === 'Wyrób Gotowy') {
      setProcessingState(false);
      showToast('❌ Wyrobów gotowych nie można przekazać na produkcję', 'danger');
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
      return;
    }
    if (currentPallet.inventory_type === 'Opakowanie') {
      setProcessingState(false);
      showToast('❌ Opakowań nie można przekazać do stacji produkcyjnej', 'danger');
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
      return;
    }

    try {
      const vRes = await fetch('/agro/scanner/validate-station', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          zbiornik: loc,
          surowiec_nazwa: currentPallet.nazwa || currentPallet.produkt || '',
          surowiec_id: currentPallet.id,
          pallet_type: currentPallet.inventory_type || 'Surowiec',
          linia: (typeof LINIA !== 'undefined' ? LINIA : 'AGRO')
        })
      });
      const vData = await vRes.json();
      if (!vData.success) {
        setProcessingState(false);
        showToast(vData.error || vData.message || `⛔ BŁĄD: Stacja ${loc} jest niezgodna z tym surowcem!`, 'danger');
        if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
        if (scanInput) {
          scanInput.value = '';
          scanInput.focus();
        }
        return;
      }
      if (vData.normalized_station) {
        loc = vData.normalized_station;
      }
    } catch (err) {
      console.error('Błąd walidacji stacji:', err);
      setProcessingState(false);
      showToast('Nie udało się sprawdzić przypisania surowca do stacji. Spróbuj ponownie.', 'danger');
      return;
    }
    
    setProcessingState(false);
    pendingProductionLoc = loc;
    const locEl = document.getElementById('dispatchModalLoc');
    if (locEl) locEl.textContent = loc;
    const qtyEl = document.getElementById('dispatchModalQty');
    if (qtyEl) qtyEl.value = currentPallet.stan_magazynowy;
    const overlay = document.getElementById('dispatchOverlay');
    if (overlay) overlay.style.display = 'flex';
  } else {
    const isLP01 = (loc === 'LP01' || loc === 'MASZYNA');
    if (isLP01) {
      setProcessingState(false);
      openLP01Modal(loc, currentPallet && currentPallet.selected_subroll ? currentPallet.selected_subroll : null);
      return;
    }

    try {
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 8000);
      const res = await fetch('/agro/scanner/move', {
        method: 'POST',
        headers: {'Content-Type':'application/json'},
        body: JSON.stringify({
          surowiec_id: currentPallet.id,
          nr_palety: currentPallet.nr_palety || currentPallet.sscc,
          type: currentPallet.inventory_type,
          lokalizacja: loc,
          linia: currentPallet.linia || (typeof LINIA !== 'undefined' ? LINIA : 'AGRO'),
          amount_to_move: null
        }),
        signal: controller.signal
      });
      clearTimeout(timeoutId);
      const d = await res.json();
      showToast(scannerResponseMessage(d), d.success ? 'success' : 'danger');

      if (d.success) {
        const isPkg = currentPallet && (
          currentPallet.inventory_type === 'Opakowanie' ||
          currentPallet.is_pkg ||
          currentPallet.unit === 'szt.' ||
          currentPallet.unit === 'szt' ||
          currentPallet.jednostka === 'szt.' ||
          currentPallet.jednostka === 'szt'
        );
        if (d.split_info && d.split_info.is_split && d.split_info.new_sscc) {
          if (!isPkg) {
            showToast(`✅ Odcięto ${d.split_info.moved_qty} kg na nową paletę (${d.split_info.new_sscc}). Drukowanie etykiety...`, 'success');
            if (typeof window.printSplitPalletLabel === 'function') {
              window.printSplitPalletLabel(d.split_info.new_sscc, typeof LINIA !== 'undefined' ? LINIA : 'AGRO');
            }
          } else {
            showToast(`✅ Pobrano ${d.split_info.moved_qty || ''} szt. opakowania.`, 'success');
          }
        }
        hidePallet();
        currentPallet = null;
        refreshSidebarBadgesSilently();
      } else if (loc.length >= 6 && !/^R[0-9]{6}$/.test(loc)) {
        setProcessingState(false);
        lookupPallet(loc);
        return;
      }
    } catch (e) {
      showToast('Błąd przesunięcia: ' + (e.name === 'AbortError' ? 'Przekroczono limit czasu' : e), 'danger');
    } finally {
      setProcessingState(false);
      if (scanInput) {
        scanInput.value = '';
        scanInput.focus();
      }
    }
  }
}

function doFinalDispatch() {
  const qty = parseFloat(document.getElementById('dispatchModalQty').value);
  if (!qty || qty <= 0) return showToast('Podaj prawidłową ilość', 'warn');

  setProcessingState(true);
  fetch('/agro/scanner/dispatch', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({
      surowiec_id: currentPallet.id,
      nr_palety: currentPallet.nr_palety || currentPallet.sscc,
      type: currentPallet.inventory_type,
      pallet_type: currentPallet.inventory_type,
      ilosc: qty,
      linia: (typeof LINIA !== 'undefined' ? LINIA : 'AGRO'),
      zbiornik: pendingProductionLoc,
      plan_id: document.getElementById('dispatchModalPlanId').value || null
    })
  })
  .then(r => r.json())
  .then(d => {
    showToast(scannerResponseMessage(d), d.success ? 'success' : 'danger');
    if (d.success) {
      closeDispatchModal();
      hidePallet();
      refreshSidebarBadgesSilently();
    }
  })
  .catch(e => showToast('Błąd: ' + e, 'danger'))
  .finally(() => {
    setProcessingState(false);
  });
}

function closeDispatchModal() {
  const overlay = document.getElementById('dispatchOverlay');
  if (overlay) overlay.style.display = 'none';
  pendingProductionLoc = null;
  setProcessingState(false);
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
}

async function saveOfflineLookup(code) {
  setProcessingState(true);
  hidePallet();
  hideStation();
  try {
    const store = window.RPOfflineStore;
    const buffer = window.offlineScanBuffer;
    if (!store || !store.ownerUserId || !buffer) {
      throw new Error('Brak bezpiecznego magazynu lokalnego');
    }
    const event = buffer.enqueueScan(code, 'LOOKUP');
    await buffer.persistQueue();
    const saved = await store.getQueue('rp_offline_scan_buffer');
    if (!saved.some(item => item.client_uuid === event.client_uuid)) {
      throw new Error('Nie potwierdzono zapisu lokalnego');
    }
    showToast('Brak sieci. Kod zapisany do synchronizacji. Przyjęcie lub przesunięcie wymaga ponownego skanu online.', 'warn');
    const input = getScanInput();
    if (input) input.value = '';
  } catch (error) {
    showToast('Nie udało się zapisać kodu offline. Zachowaj kod i spróbuj po odzyskaniu połączenia.', 'danger');
  } finally {
    setProcessingState(false);
    const input = getScanInput();
    if (input) input.focus();
  }
}

async function lookupPallet(code) {
  if (!code) return;
  code = String(code).trim();
  if (!code) return;

  if (!navigator.onLine) {
    await saveOfflineLookup(code);
    return;
  }

  setProcessingState(true);
  let lookupTimeout;

  try {
    const controller = new AbortController();
    lookupTimeout = setTimeout(() => controller.abort(), 20000);

    const res = await fetch('/agro/scanner/lookup', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        code: code,
        linia: (typeof LINIA !== 'undefined' ? LINIA : 'AGRO')
      }),
      signal: controller.signal
    });
    clearTimeout(lookupTimeout);

    const d = await res.json();
    if (d.success && d.pallet) {
      if (d.pallet.is_station) {
        showStation(d.pallet);
        const assigned = d.pallet.warehouse_stock?.assigned_material;
        const occupied = Boolean(d.pallet.items?.length || Number(assigned?.stan_stacji) > 0);
        showToast(occupied ? `✅ Znaleziono stację: ${d.pallet.station_code}` :
          `Lokalizacja ${d.pallet.station_code} jest pusta.`, occupied ? 'success' : 'info');
      } else {
        showPallet(d.pallet);
        if (d.pallet.receiving_required) {
          showToast(d.pallet.status_info, 'warn');
        }
        if (!d.pallet.receiving_required && !(d.pallet.is_bucket && (d.pallet.is_free || d.pallet.is_used_up || d.pallet.status === 'wrzucone_do_mieszalnika'))) {
          showToast('✅ Znaleziono: ' + (d.pallet.nazwa || d.pallet.nr_palety || code), 'success');
        }
      }
    } else {
      hidePallet();
      hideStation();
      showToast('❌ ' + (d.error || 'Nie znaleziono pozycji'), 'danger');
      const input = getScanInput();
      if (input) {
        input.focus();
        input.select();
      }
    }
  } catch (e) {
    showToast('Błąd połączenia: ' + (e.name === 'AbortError' ? 'Przekroczono limit czasu' : e), 'danger');
    const input = getScanInput();
    if (input) {
      input.focus();
      input.select();
    }
  } finally {
    clearTimeout(lookupTimeout);
    setProcessingState(false);
  }
}

function initScanInputListeners() {
  const scanInput = getScanInput();
  if (!scanInput || scanInput.dataset.scannerAttached === 'true') return;
  scanInput.dataset.scannerAttached = 'true';
  let previousInputTime = 0;
  let previousInputLength = 0;
  let fastInputIntervals = 0;
  let manualInput = false;
  // Keydown listener: on Enter immediate trigger
  scanInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' || e.keyCode === 13 || e.which === 13) {
      e.preventDefault();
      clearTimeout(scanTimeout);
      scanTimeout = null;
      triggerScan();
    }
  });

  // Complete SSCC values also submit when the reader sends the code in one input event.
  scanInput.addEventListener('input', function() {
    const raw = this.value;
    const cleaned = extractSSCCFromScan(raw);
    if (cleaned !== raw) {
      this.value = cleaned;
    }
    clearTimeout(scanTimeout);

    const code = (this.value || '').trim();
    if (typeof schedulePalletSuggestions === 'function') schedulePalletSuggestions(code);
    if (!code) {
      previousInputLength = 0;
      fastInputIntervals = 0;
      manualInput = false;
      return;
    }

    const now = performance.now();
    if (!previousInputLength || code.length === 1) {
      fastInputIntervals = 0;
      manualInput = false;
    } else if (code.length <= previousInputLength) {
      fastInputIntervals = 0;
      manualInput = true;
    } else if (now - previousInputTime <= 45) {
      fastInputIntervals += 1;
    } else {
      manualInput = true;
    }
    previousInputTime = now;
    previousInputLength = code.length;

    const completeSSCC = /^(?:(?:SUR|OPK|OPA|AGR|PSD|DOD|WYR|PAL)\d{18}|\d{18}|00\d{18})$/i.test(code);
    if (completeSSCC || (code.length >= 3 && fastInputIntervals >= 2 && !manualInput)) {
      scanTimeout = setTimeout(() => {
        const currInput = getScanInput();
        const currVal = (currInput ? currInput.value : '').trim();
        if (currVal.length >= 3 && !/^[0-9]{6}$/.test(currVal) && !isProcessingScan) {
          triggerScan();
        }
      }, completeSSCC ? 300 : 150);
    }
  });

  // Short pasted values wait for confirmation; a complete SSCC is handled by input.
  scanInput.addEventListener('paste', function() {
    clearTimeout(scanTimeout);
    manualInput = true;
    fastInputIntervals = 0;
  });
}

// Global refocus / barcode capture helper:
// If the user scans with a barcode reader while scanInput is accidentally unfocused
// (e.g. after tapping the screen or clicking outside inputs), redirect focus and typing to scanInput.
window.addEventListener('keydown', function(e) {
  if (document.body.classList.contains('sidebar-open')) return;
  const activeEl = document.activeElement;
  const isInputActive = activeEl && (
    activeEl.tagName === 'INPUT' || 
    activeEl.tagName === 'TEXTAREA' || 
    activeEl.tagName === 'SELECT' || 
    activeEl.isContentEditable
  );

  const scanInput = getScanInput();
  if (!isInputActive && scanInput && !scanInput.disabled) {
    // Only capture printable ASCII characters
    if (e.key && e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey) {
      scanInput.focus();
    }
  }
});

window.addEventListener('click', function(e) {
  const overlay = document.getElementById('scannerHistoryOverlay');
  if (e.target === overlay) {
    closeScannerHistoryModal();
  }
});

// Initial boot
initScanInputListeners();
checkPrinter();
hidePallet();
hideStation();
