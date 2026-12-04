/* ─── Scanner LP01, Print & Restore Operations ─── */
let activeSubrollForLP01 = null;
let activeLP01MountContext = null;

function resetLP01MountConfirmBox() {
  activeLP01MountContext = null;
  const box = document.getElementById('lp01MountConfirmBox');
  if (box) box.hidden = true;
  const adjust = document.getElementById('lp01MountAdjustInputs');
  if (adjust) adjust.hidden = true;
  const matchRadio = document.querySelector('input[name="lp01MountConfirmMode"][value="match"]');
  if (matchRadio) matchRadio.checked = true;
  ['lp01ConfirmKg', 'lp01ConfirmSzt', 'lp01ConfirmNote'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
}

function toggleLP01MountAdjust(show) {
  const adjust = document.getElementById('lp01MountAdjustInputs');
  if (adjust) adjust.hidden = !show;
  if (show && activeLP01MountContext) {
    const sztEl = document.getElementById('lp01ConfirmSzt');
    const kgEl = document.getElementById('lp01ConfirmKg');
    if (sztEl && !sztEl.value && activeLP01MountContext.system_szt != null) {
      sztEl.value = activeLP01MountContext.system_szt;
    }
    if (kgEl && !kgEl.value && activeLP01MountContext.system_kg != null) {
      kgEl.value = activeLP01MountContext.system_kg;
    }
  }
}

function syncLP01ConfirmFromKg() {
  const factor = activeLP01MountContext ? Number(activeLP01MountContext.waga_worka_kg || 0) : 0;
  const kgEl = document.getElementById('lp01ConfirmKg');
  const sztEl = document.getElementById('lp01ConfirmSzt');
  if (!factor || !kgEl || !sztEl) return;
  const kg = parseFloat(kgEl.value);
  if (!isNaN(kg) && kg >= 0) {
    sztEl.value = Math.round(kg / factor);
  }
}

function syncLP01ConfirmFromSzt() {
  const factor = activeLP01MountContext ? Number(activeLP01MountContext.waga_worka_kg || 0) : 0;
  const kgEl = document.getElementById('lp01ConfirmKg');
  const sztEl = document.getElementById('lp01ConfirmSzt');
  if (!factor || !kgEl || !sztEl) return;
  const szt = parseFloat(sztEl.value);
  if (!isNaN(szt) && szt >= 0) {
    kgEl.value = (szt * factor).toFixed(2);
  }
}

function loadLP01MountConfirmContext(sourceId) {
  resetLP01MountConfirmBox();
  if (!sourceId) return;
  fetch(`/api/lp01/film-roll-context?source_id=${encodeURIComponent(sourceId)}`, { credentials: 'same-origin' })
    .then(r => r.json())
    .then(res => {
      const ctx = res && res.success ? res.data : null;
      if (!ctx || !ctx.found || !ctx.is_reused_partial) return;
      activeLP01MountContext = ctx;
      const box = document.getElementById('lp01MountConfirmBox');
      const summary = document.getElementById('lp01ConfirmSysSummary');
      if (summary) {
        const kgPart = ctx.system_kg != null ? ` (${Number(ctx.system_kg).toFixed(2)} kg)` : '';
        summary.textContent = `${ctx.system_szt} szt.${kgPart} — użycie #${(ctx.previous_uses || 0) + 1}`;
      }
      if (box) box.hidden = false;
    })
    .catch(() => {});
}

function isLP01Packaging(pallet) {
  return Boolean(pallet && (pallet.inventory_type === 'Opakowanie' || pallet.is_pkg ||
    ['szt', 'szt.'].includes(String(pallet.jednostka || pallet.unit || '').trim().toLowerCase())));
}

function openLP01Modal(loc, subrollOverride) {
  if (!currentPallet) return;
  activeSubrollForLP01 = subrollOverride || null;
  const isPkg = isLP01Packaging(currentPallet);
  const subrollsCount = Number(currentPallet.subrolls_count || 0);
  const looseQty = currentPallet.unassigned_szt !== undefined && currentPallet.unassigned_szt !== null
    ? Math.max(0, Math.round(Number(currentPallet.unassigned_szt)))
    : Math.max(0, Math.round(parseFloat(currentPallet.stan_magazynowy || 0) - Number(currentPallet.subrolls_total_szt || 0)));

  if (!activeSubrollForLP01 && isPkg && subrollsCount > 0 && looseQty <= 0) {
    const scanInput = document.getElementById('scanInput');
    if (scanInput) {
      scanInput.value = '';
      scanInput.focus();
    }
    showToast('⛔ Cała paleta jest rozpisana na podrolki ROL (0 szt. luzem). Zeskanuj konkretną rolkę ROL zamiast palety-matki!', 'danger');
    return;
  }

  const filmEnabled = String(LINIA).toUpperCase() === 'AGRO' && isPkg;
  if (filmEnabled && !window.Lp01Film) {
    showToast('Moduł wydania folii jeszcze się ładuje. Spróbuj ponownie za chwilę.', 'warn');
    return;
  }
  const scanInput = document.getElementById('scanInput');
  if (scanInput) scanInput.value = '';
  pendingLP01Loc = loc || 'LP01';
  const overlay = document.getElementById('lp01ModalOverlay');
  if (!overlay) return;
  // Keep the dialog above the application header and outside content stacking contexts.
  if (overlay.parentElement !== document.body) document.body.appendChild(overlay);

  const matNameEl = document.getElementById('lp01ModalMatName');
  const sourceLocEl = document.getElementById('lp01ModalSourceLoc');
  const maxQtyEl = document.getElementById('lp01ModalMaxQty');
  const qtyInput = document.getElementById('lp01ModalQty');
  const unitEl = document.getElementById('lp01ModalUnit');

  const hasReservedSubrolls = !activeSubrollForLP01 && isPkg && subrollsCount > 0;
  const maxQty = activeSubrollForLP01
    ? Number(activeSubrollForLP01.ilosc_szt || 0)
    : (hasReservedSubrolls ? looseQty : parseFloat(currentPallet.stan_magazynowy || 0));
  const unit = currentPallet.jednostka || currentPallet.unit || 'szt.';
  const baseName = currentPallet.nazwa || currentPallet.produkt || 'Materiał';

  if (matNameEl) {
    matNameEl.textContent = activeSubrollForLP01
      ? `${baseName} — Podrolka #${activeSubrollForLP01.nr_rolki} (${activeSubrollForLP01.kod_rolki})`
      : baseName;
  }
  if (sourceLocEl) sourceLocEl.textContent = currentPallet.lokalizacja || 'Magazyn';
  if (maxQtyEl) maxQtyEl.textContent = hasReservedSubrolls ? `${maxQty} ${unit} (luzem)` : `${maxQty} ${unit}`;
  if (unitEl) unitEl.textContent = unit;
  if (qtyInput) {
    qtyInput.readOnly = Boolean(activeSubrollForLP01);
    const defaultQty = (currentPallet.inventory_type === 'Opakowanie' && maxQty >= 1) ? 1 : maxQty;
    qtyInput.value = activeSubrollForLP01 ? maxQty : defaultQty;
    qtyInput.max = maxQty;
  }

  if (window.Lp01Film) window.Lp01Film.load('lp01', baseName, filmEnabled, currentPallet.id);
  if (filmEnabled) {
    loadLP01MountConfirmContext(currentPallet.id);
  } else {
    resetLP01MountConfirmBox();
  }
  if (qtyInput && isLP01Packaging(currentPallet) && !activeSubrollForLP01) qtyInput.value = '';
  overlay.style.display = 'flex';
  setTimeout(() => {
    if (qtyInput && !activeSubrollForLP01) {
      qtyInput.focus();
      qtyInput.select();
    }
  }, 100);
}

function closeLP01Modal() {
  activeSubrollForLP01 = null;
  resetLP01MountConfirmBox();
  const qtyInput = document.getElementById('lp01ModalQty');
  if (qtyInput) qtyInput.readOnly = false;
  const overlay = document.getElementById('lp01ModalOverlay');
  if (overlay) overlay.style.display = 'none';
  const scanInput = document.getElementById('scanInput');
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
}

function submitLP01Modal() {
  if (!currentPallet) return;
  const submitButton = document.getElementById('btnConfirmLP01');
  if (submitButton && submitButton.disabled) return;
  if (String(LINIA).toUpperCase() === 'AGRO' && isLP01Packaging(currentPallet) && (!window.Lp01Film || !window.Lp01Film.ready('lp01'))) {
    showToast('Lista zleceń folii nie jest jeszcze gotowa. Zaczekaj albo otwórz ponownie wydanie.', 'warn');
    return;
  }
  const qtyInput = document.getElementById('lp01ModalQty');
  const subrollsCount = Number(currentPallet.subrolls_count || 0);
  const looseQty = currentPallet.unassigned_szt !== undefined && currentPallet.unassigned_szt !== null
    ? Math.max(0, Math.round(Number(currentPallet.unassigned_szt)))
    : Math.max(0, Math.round(parseFloat(currentPallet.stan_magazynowy || 0) - Number(currentPallet.subrolls_total_szt || 0)));
  const maxQty = activeSubrollForLP01
    ? Number(activeSubrollForLP01.ilosc_szt || 0)
    : (isLP01Packaging(currentPallet) && subrollsCount > 0 ? looseQty : parseFloat(currentPallet.stan_magazynowy || 0));
  const parsedQty = parseFloat(qtyInput ? qtyInput.value : 0);

  if (isNaN(parsedQty) || parsedQty <= 0 || (maxQty > 0 && parsedQty > maxQty)) {
    showToast(`Nieprawidłowa ilość (dozwolone od 0.01 do ${maxQty})`, 'danger');
    if (qtyInput) qtyInput.focus();
    return;
  }

  const btn = document.getElementById('btnConfirmLP01');
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="material-icons" style="animation:spin 1s linear infinite;">refresh</span> Trwa wydanie...';
  }

    const isPackaging = Boolean(
      currentPallet && (
        currentPallet.inventory_type === 'Opakowanie' ||
        currentPallet.is_pkg ||
        currentPallet.unit === 'szt.' ||
        currentPallet.unit === 'szt' ||
        currentPallet.jednostka === 'szt.' ||
        currentPallet.jednostka === 'szt'
      )
    );

    const film = window.Lp01Film ? window.Lp01Film.selection('lp01') : null;
    const subId = activeSubrollForLP01 ? activeSubrollForLP01.id : null;
    const confirmBox = document.getElementById('lp01MountConfirmBox');
    let confirmPayload = {};
    if (film && confirmBox && !confirmBox.hidden && activeLP01MountContext) {
      const modeEl = document.querySelector('input[name="lp01MountConfirmMode"]:checked');
      const mode = modeEl ? modeEl.value : 'match';
      if (mode === 'adjust') {
        const cSztVal = document.getElementById('lp01ConfirmSzt')?.value;
        const cKgVal = document.getElementById('lp01ConfirmKg')?.value;
        const cNoteVal = document.getElementById('lp01ConfirmNote')?.value || '';
        confirmPayload = {
          confirmed_szt: cSztVal !== '' && cSztVal != null ? parseInt(cSztVal, 10) : null,
          confirmed_kg: cKgVal !== '' && cKgVal != null ? parseFloat(cKgVal) : null,
          confirm_note: cNoteVal
        };
      } else {
        confirmPayload = {
          confirmed_szt: activeLP01MountContext.system_szt,
          confirmed_kg: activeLP01MountContext.system_kg,
          confirm_note: 'Potwierdzono stan zgodny z systemem przy założeniu'
        };
      }
    }
    const endpointUrl = film
      ? '/api/lp01/film-roll'
      : (subId ? '/agro/scanner/subroll/dispatch-lp01' : '/agro/scanner/move');
    return fetch(endpointUrl, {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        ...(film || {}),
        ...confirmPayload,
        id: currentPallet.id,
        subroll_id: subId,
        amount: parsedQty,
        surowiec_id: currentPallet.id,
        nr_palety: currentPallet.nr_palety || currentPallet.sscc,
        type: isPackaging ? 'Opakowanie' : currentPallet.inventory_type,
        lokalizacja: pendingLP01Loc || 'LP01',
        linia: LINIA,
        amount_to_move: parsedQty
      })
    })
    .then(r => r.json())
    .then(d => {
      showToast(scannerResponseMessage(d), d.success ? 'success' : 'danger');
      if (d.success) {
        closeLP01Modal();
        if (d.split_info && d.split_info.is_split && d.split_info.new_sscc &&
            !isPackaging && !['LP01', 'MASZYNA'].includes(pendingLP01Loc || 'LP01')) {
          if (typeof window.printSplitPalletLabel === 'function') {
            window.printSplitPalletLabel(d.split_info.new_sscc, typeof LINIA !== 'undefined' ? LINIA : 'AGRO');
          }
        }
        resetScanner({ silent: true });
        refreshSidebarBadgesSilently();
      }
    })
  .catch(e => {
    showToast('Błąd połączenia: ' + e, 'danger');
  })
  .finally(() => {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<span class="material-icons" style="font-size:18px;">check</span> Wydaj na LP01';
    }
  });
}

function printSubrollZpl(kodRolki) {
  if (!kodRolki) return;
  fetch('/agro/scanner/subroll/print-label', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({ kod_rolki: kodRolki, copies: 2 })
  })
    .then((r) => r.json())
    .then((d) => {
      showToast(d.success ? `🖨️ Wysłano etykietę podrolki ${kodRolki}` : (d.error || d.message || 'Błąd druku'), d.success ? 'success' : 'danger');
    })
    .catch((e) => showToast('Błąd połączenia z drukarką: ' + e, 'danger'));
}

function returnRollToMotherPallet(motherCode) {
  if (!currentPallet || !motherCode) return;
  fetch('/agro/scanner/subroll/return-to-pallet', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({
      lp01_item_id: currentPallet.id,
      mother_code: motherCode
    })
  })
    .then((r) => r.json())
    .then((d) => {
      showToast(d.message || d.error || 'Zwrot na paletę-matkę', d.success ? 'success' : 'danger');
      if (d.success) {
        lookupPallet(motherCode);
        refreshSidebarBadgesSilently();
      }
    })
    .catch((e) => showToast('Błąd zwrotu na paletę: ' + e, 'danger'));
}

/* ─── Scanner Close Active LP01 Roll (kg / szt) ───────────── */
let _scannerCloseRollMode = 'szt';

function openScannerCloseRollModal() {
  if (!currentPallet || !currentPallet.film_assignment) {
    showToast('Brak aktywnego podpięcia rolki na LP01.', 'warn');
    return;
  }
  const overlay = document.getElementById('scannerCloseRollOverlay');
  if (!overlay) return;
  if (overlay.parentElement !== document.body) document.body.appendChild(overlay);

  const fa = currentPallet.film_assignment;
  const initQty = Math.round(Number(fa.stan_poczatkowy || currentPallet.stan_magazynowy || 0));
  const factor = Number(currentPallet.piece_weight_kg || 0);
  const rollCode = currentPallet.scanned_roll_code || currentPallet.nr_palety || ('OPK-' + currentPallet.id);

  const tagEl = document.getElementById('closeRollOrderTag');
  const nameEl = document.getElementById('closeRollMatName');
  const codeEl = document.getElementById('closeRollCode');
  const initEl = document.getElementById('closeRollInitial');
  const kgBtn = document.getElementById('closeRollModeKgBtn');
  const kgInp = document.getElementById('closeRollKgInput');
  const sztInp = document.getElementById('closeRollSztInput');
  const hintEl = document.getElementById('closeRollConvHint');

  if (tagEl) tagEl.textContent = `Zlecenie #${Number(fa.plan_id || 0)}`;
  if (nameEl) nameEl.textContent = currentPallet.nazwa || 'Folia';
  if (codeEl) codeEl.textContent = rollCode;
  if (initEl) initEl.textContent = `${initQty} szt.${factor > 0 ? ` (${(initQty * factor).toFixed(2)} kg)` : ''}`;
  if (kgBtn) {
    kgBtn.disabled = !(factor > 0);
    kgBtn.title = factor > 0 ? `Przelicznik: ${factor.toFixed(3)} kg/szt.` : 'Brak przelicznika dla tej taśmy';
  }
  if (kgInp) kgInp.value = '';
  if (sztInp) {
    sztInp.value = '';
    sztInp.max = initQty;
  }
  if (hintEl) hintEl.textContent = '';

  setScannerCloseRollUnit(factor > 0 ? 'kg' : 'szt');
  overlay.style.display = 'flex';
}

function closeScannerCloseRollModal() {
  const overlay = document.getElementById('scannerCloseRollOverlay');
  if (overlay) overlay.style.display = 'none';
  const scanInput = document.getElementById('scanInput');
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
}

function setScannerCloseRollUnit(mode) {
  const factor = Number(currentPallet?.piece_weight_kg || 0);
  _scannerCloseRollMode = (mode === 'kg' && factor > 0) ? 'kg' : 'szt';
  const isKg = _scannerCloseRollMode === 'kg';

  const kgWrap = document.getElementById('closeRollKgWrap');
  const kgBtn = document.getElementById('closeRollModeKgBtn');
  const sztBtn = document.getElementById('closeRollModeSztBtn');
  const kgInp = document.getElementById('closeRollKgInput');
  const sztInp = document.getElementById('closeRollSztInput');

  if (kgWrap) kgWrap.hidden = !isKg;
  if (sztInp) sztInp.readOnly = isKg;
  if (kgBtn) {
    kgBtn.style.background = isKg ? '#0f172a' : '#ffffff';
    kgBtn.style.color = isKg ? '#ffffff' : '#334155';
  }
  if (sztBtn) {
    sztBtn.style.background = !isKg ? '#0f172a' : '#ffffff';
    sztBtn.style.color = !isKg ? '#ffffff' : '#334155';
  }
  if (isKg && kgInp) {
    setTimeout(() => kgInp.focus(), 60);
    syncScannerCloseRollFromKg();
  } else if (sztInp) {
    setTimeout(() => sztInp.focus(), 60);
    syncScannerCloseRollFromSzt();
  }
}

function syncScannerCloseRollFromKg() {
  const factor = Number(currentPallet?.piece_weight_kg || 0);
  const kgInp = document.getElementById('closeRollKgInput');
  const sztInp = document.getElementById('closeRollSztInput');
  const hintEl = document.getElementById('closeRollConvHint');
  const kg = parseFloat(String(kgInp?.value || '').replace(',', '.'));
  if (!isNaN(kg) && kg >= 0 && factor > 0 && sztInp) {
    const pcs = Math.round(kg / factor);
    sztInp.value = pcs;
    if (hintEl) hintEl.textContent = `${kg.toFixed(2)} kg → ${pcs} szt. (przelicznik ${factor.toFixed(3)} kg/szt.)`;
  } else if (hintEl) {
    hintEl.textContent = '';
  }
}

function syncScannerCloseRollFromSzt() {
  const factor = Number(currentPallet?.piece_weight_kg || 0);
  const sztInp = document.getElementById('closeRollSztInput');
  const hintEl = document.getElementById('closeRollConvHint');
  const pcs = parseFloat(String(sztInp?.value || '').replace(',', '.'));
  if (!isNaN(pcs) && pcs >= 0 && factor > 0 && hintEl) {
    hintEl.textContent = `${Math.round(pcs)} szt. ≈ ${(pcs * factor).toFixed(2)} kg`;
  } else if (hintEl) {
    hintEl.textContent = '';
  }
}

function submitScannerCloseRoll() {
  if (!currentPallet || !currentPallet.film_assignment) return;
  const fa = currentPallet.film_assignment;
  const btn = document.getElementById('btnConfirmScannerCloseRoll');
  const kgVal = document.getElementById('closeRollKgInput')?.value;
  const sztVal = document.getElementById('closeRollSztInput')?.value;

  if (_scannerCloseRollMode === 'kg' && (kgVal === '' || kgVal == null)) {
    showToast('Podaj pozostałą wagę w kg (również 0).', 'warn');
    return;
  }
  if (_scannerCloseRollMode === 'szt' && (sztVal === '' || sztVal == null)) {
    showToast('Podaj pozostałą ilość w szt. (również 0).', 'warn');
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="material-icons scn-icon-18">hourglass_top</span> Zdejmowanie...';
  }
  const targetCode = currentPallet.scanned_roll_code || currentPallet.nr_palety || ('OPK-' + currentPallet.id);
  fetch('/agro/scanner/close-lp01-roll', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({
      link_id: fa.id,
      input_mode: _scannerCloseRollMode,
      pozostalo_kg: _scannerCloseRollMode === 'kg' ? kgVal : null,
      pozostalo_szt: sztVal
    })
  })
    .then((r) => r.json())
    .then((d) => {
      showToast(d.message || d.error || 'Zdjęcie rolki z LP01', d.success ? 'success' : 'danger');
      if (d.success) {
        closeScannerCloseRollModal();
        if (d.pozostalo_szt > 0 && targetCode) {
          lookupPallet(targetCode);
        } else {
          resetScanner({ silent: true });
        }
        refreshSidebarBadgesSilently();
      }
    })
    .catch((e) => showToast('Błąd połączenia: ' + e, 'danger'))
    .finally(() => {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = '<span class="material-icons scn-icon-18">check</span> Zdejmij z LP01';
      }
    });
}

function releaseScannerPreparedRoll() {
  if (!currentPallet || !currentPallet.film_assignment) return;
  const fa = currentPallet.film_assignment;
  const initQty = Math.round(Number(fa.stan_poczatkowy || currentPallet.stan_magazynowy || 0));
  const targetCode = currentPallet.scanned_roll_code || currentPallet.nr_palety || ('OPK-' + currentPallet.id);
  fetch('/agro/scanner/close-lp01-roll', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({
      link_id: fa.id,
      input_mode: 'szt',
      pozostalo_szt: initQty
    })
  })
    .then((r) => r.json())
    .then((d) => {
      showToast(d.message || d.error || 'Zwolnienie rolki z LP01', d.success ? 'success' : 'danger');
      if (d.success && targetCode) {
        lookupPallet(targetCode);
        refreshSidebarBadgesSilently();
      }
    })
    .catch((e) => showToast('Błąd połączenia: ' + e, 'danger'));
}

/* ─── Printing operations ─────────────────────────────────── */
let currentPrintType = 'pallet';

function printLabel(type) {
  if (!currentPallet) return showToast('Brak palety — zeskanuj najpierw', 'warn');
  
  if (type === 'location') {
    const loc = currentPallet.lokalizacja || '';
    if (!loc) return showToast('Brak lokalizacji', 'warn');
    const url = `/agro/scanner/label_location?loc=${loc}&linia=${LINIA}`;
    window.openInApp ? openInApp(url, 'Etykieta regału') : window.open(url, '_blank');
    return;
  }

  currentPrintType = type;
  
  fetch('/agro/scanner/printers')
    .then(r => r.json())
    .then(printers => {
      if (!printers || printers.length === 0) {
        return sendPrintRequest();
      }
      if (printers.length === 1) {
        return sendPrintRequest(printers[0].ip, printers[0].nazwa);
      }
      
      const list = document.getElementById('printerList');
      list.innerHTML = '';
      printers.forEach(p => {
        const div = document.createElement('div');
        div.className = 'printer-option';
        div.onclick = () => {
          closePrinterModal();
          sendPrintRequest(p.ip, p.nazwa);
        };
        div.innerHTML = `
          <span class="material-icons">print</span>
          <div>
            <div class="printer-option-title">${scannerEscapeHtml(p.nazwa)}</div>
            <div class="printer-option-ip">${scannerEscapeHtml(p.ip)} ${p.lokalizacja ? ' | ' + scannerEscapeHtml(p.lokalizacja) : ''}</div>
          </div>
        `;
        list.appendChild(div);
      });
      document.getElementById('printerOverlay').style.display = 'flex';
    })
    .catch(() => {
      sendPrintRequest();
    });
}

function closePrinterModal() {
  document.getElementById('printerOverlay').style.display = 'none';
}

function sendPrintRequest(overrideIp = null, overrideName = null) {
  const ssccVal = (currentPallet.nr_palety || currentPallet.sscc || '').trim();
  const payload = {
    sscc: ssccVal,
    nr_palety: ssccVal,
    surowiec_id: ssccVal ? null : currentPallet.id,
    pallet_type: currentPallet.inventory_type || currentPallet.typ || '',
    type: currentPrintType,
    linia: currentPallet.linia || LINIA
  };
  if (overrideIp) payload.override_ip = overrideIp;
  if (overrideName) payload.override_name = overrideName;

  fetch('/agro/scanner/print', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(payload)
  })
  .then(r => r.json())
  .then(d => {
    if (d.success) {
      showToast('✅ Zlecono wydruk ' + (overrideName ? 'na ' + overrideName : ''), 'success');
    } else {
      showToast('❌ Błąd druku: ' + (d.error || 'nieznany'), 'danger');
    }
  })
  .catch(() => {
    showToast('❌ Błąd połączenia przy druku', 'danger');
  });
}

/* ─── Pallet Restore (Archived to Active) ─────────────────── */
function openScannerRestoreModal() {
  if (!currentPallet) return;
  const overlay = document.getElementById('scannerRestoreOverlay');
  if (!overlay) return;

  const nameEl = document.getElementById('restoreModalPalletName');
  if (nameEl) nameEl.textContent = currentPallet.nazwa || 'Paleta';

  const ssccEl = document.getElementById('restoreModalSSCC');
  if (ssccEl) ssccEl.textContent = currentPallet.nr_palety || currentPallet.inventory_code || '-';

  const batchEl = document.getElementById('restoreModalBatch');
  if (batchEl) batchEl.textContent = currentPallet.nr_partii || '-';

  const wInput = document.getElementById('restoreModalWeight');
  if (wInput) {
    const w = parseFloat(currentPallet.waga_ostatnia || 0);
    wInput.value = w > 0 ? w : '';
  }

  const lInput = document.getElementById('restoreModalLocation');
  if (lInput) {
    let loc = currentPallet.lokalizacja_ostatnia || currentPallet.lokalizacja || 'MP01';
    loc = loc.replace(/^ZUZYTA\s*\(/i, '').replace(/\)$/, '').trim();
    lInput.value = loc || 'MP01';
  }

  overlay.style.display = 'flex';
  setTimeout(() => {
    if (wInput) wInput.focus();
  }, 100);
}

function closeScannerRestoreModal() {
  const overlay = document.getElementById('scannerRestoreOverlay');
  if (overlay) overlay.style.display = 'none';
  const scanInput = document.getElementById('scanInput');
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
}

async function confirmScannerRestore() {
  if (!currentPallet) return;

  const btn = document.getElementById('btnConfirmScannerRestore');
  const wInput = document.getElementById('restoreModalWeight');
  const lInput = document.getElementById('restoreModalLocation');

  const weightVal = parseFloat(wInput.value);
  if (isNaN(weightVal) || weightVal < 0) {
    showToast('Podaj poprawną wagę palety (większą lub równą 0 kg).', 'warning');
    wInput.focus();
    return;
  }

  const locVal = (lInput.value || '').trim().toUpperCase();
  if (!locVal) {
    showToast('Podaj lokalizację docelową dla przywracanej palety.', 'warning');
    lInput.focus();
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="material-icons" style="animation:spin 1s linear infinite;">refresh</span> Trwa przywracanie...';
  }

  try {
    const res = await fetch('/agro/scanner/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        archive_id: currentPallet.archive_id,
        nr_palety: currentPallet.nr_palety,
        waga: weightVal,
        lokalizacja: locVal
      })
    });

    const data = await res.json();
    if (!data.success) {
      showToast(data.error || 'Błąd przywracania palety', 'danger');
      return;
    }

    showToast(data.message || 'Paleta została pomyślnie przywrócona!', 'success');
    closeScannerRestoreModal();

    const targetCode = currentPallet.nr_palety || locVal;
    setTimeout(() => {
      lookupPallet(targetCode);
    }, 400);

  } catch (err) {
    console.error('Błąd przywracania:', err);
    showToast('Błąd połączenia z serwerem podczas przywracania palety.', 'danger');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<span class="material-icons" style="font-size:18px;">check</span> Przywróć na stan';
    }
  }
}


async function swapScannedPreparedRoll(machine) {
  const code = currentPallet && currentPallet.scanned_roll_code;
  setProcessingState(true);
  try {
    const response = await fetch('/api/lp01/film-swap?' + new URLSearchParams({roll_code: code, machine}), {
      credentials: 'same-origin'
    });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(scannerResponseMessage(result));
    const swap = result.data;
    const accepted = await confirmFilmSwapPopup(swap);
    if (!accepted) return;
    const save = await fetch('/api/lp01/film-swap', {
      method: 'POST', credentials: 'same-origin', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({roll_code: code, machine, link_id: swap.link_id, close_link_id: swap.close_link_id, counter: swap.counter, declared: swap.declared, difference: swap.difference,
        confirm_declared: true, confirm_difference: true, confirm_empty: true, confirm_installed: true})
    });
    const saved = await save.json();
    if (!save.ok || !saved.success) throw new Error(scannerResponseMessage(saved));
    showToast(scannerResponseMessage(saved), 'success');
    if (window.AppDialog && typeof window.AppDialog.alert === 'function') await window.AppDialog.alert(saved.message);
    resetScanner({silent:true});
    refreshSidebarBadgesSilently();
  } catch (error) {
    showToast(error.message || 'Nie udało się wymienić rolki.', 'danger');
  } finally {
    setProcessingState(false);
    const input = document.getElementById('scanInput');
    if (input) { input.value = ''; input.focus(); }
  }
}


function confirmFilmSwapPopup(swap) {
  return new Promise(resolve => {
    const overlay = document.getElementById('filmSwapOverlay');
    if (!overlay) throw new Error('Nie udało się otworzyć formularza wymiany. Odśwież skaner.');
    document.body.appendChild(overlay);
    const signed = (swap.difference >= 0 ? '+' : '') + swap.difference;
    document.getElementById('filmSwapOrder').textContent = `Zlecenie #${swap.plan_id} · rolka ${swap.roll_code}`;
    document.getElementById('filmSwapSummary').textContent = `Poprzednia rolka — zapisano: ${swap.declared} szt.\nZużycie od założenia według licznika: ${swap.used} szt.\nRóżnica ilości: ${signed} szt.\nNowa rolka: ${swap.new_quantity} szt. · licznik wymiany: ${swap.counter}`;
    document.getElementById('filmSwapDeclaredText').textContent = `Potwierdzam, że poprzednią rolkę zapisano w systemie jako ${swap.declared} szt.`;
    document.getElementById('filmSwapDifferenceText').textContent = `Potwierdzam zużycie ${swap.used} szt. i różnicę ${signed} szt. wobec zapisanych ${swap.declared} szt. Akceptuję korektę ilości rolki (nie stratę).`;
    const checks = ['filmSwapDeclared','filmSwapDifference','filmSwapEmpty','filmSwapInstalled'].map(id=>document.getElementById(id));
    const confirm = document.getElementById('filmSwapConfirm');
    const status = document.getElementById('filmSwapStatus');
    const update = () => {
      const count = checks.filter(input=>input.checked).length;
      confirm.disabled = count !== checks.length;
      status.textContent = `Potwierdzono ${count} z ${checks.length} wymaganych punktów.`;
    };
    const finish = accepted => {
      overlay.hidden = true;
      checks.forEach(input=>{input.onchange=null;});
      overlay.onkeydown=null;
      resolve(accepted);
    };
    checks.forEach(input=>{input.checked=false;input.onchange=update;});
    confirm.onclick = () => {if (checks.every(input=>input.checked)) finish(true);};
    document.getElementById('filmSwapCancel').onclick=()=>finish(false);
    document.getElementById('filmSwapClose').onclick=()=>finish(false);
    overlay.onkeydown=event=>{
      if(event.key==='Escape') finish(false);
      if(event.key==='Tab') {
        const focusable=Array.from(overlay.querySelectorAll('button,input')).filter(el=>!el.disabled);
        const first=focusable[0],last=focusable[focusable.length-1];
        if(event.shiftKey && document.activeElement===first){event.preventDefault();last.focus();}
        else if(!event.shiftKey && document.activeElement===last){event.preventDefault();first.focus();}
      }
    };
    update();overlay.hidden=false;checks[0].focus();
  });
}
