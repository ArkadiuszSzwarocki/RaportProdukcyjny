// cspell:words naważanie
function renderScannedSubrollCard(p) {
  const card = document.getElementById('scannedSubrollCard');
  if (!card) return;
  const sr = p && p.selected_subroll ? p.selected_subroll : null;
  if (!sr) {
    card.innerHTML = '';
    card.classList.add('is-hidden');
    return;
  }
  const qtyText = `${Number(sr.ilosc_szt || 0).toLocaleString('pl-PL')} szt.`;
  const kgText = sr.weight_kg != null
    ? `${Number(sr.weight_kg).toLocaleString('pl-PL', { maximumFractionDigits: 3 })} kg`
    : '';
  const retBadge = sr.zrodlo === 'ZWROT_LP01'
    ? '<span class="subroll-return-tag">Zwrot LP01</span>'
    : '';
  card.innerHTML = `
    <div class="scanned-subroll-header">
      <div class="scanned-subroll-title-row">
        <span class="material-icons scanned-subroll-icon">qr_code_2</span>
        <span>Zeskanowana rolka</span>
        <span class="scanned-subroll-nr">Rolka #${Number(sr.nr_rolki || 0)}</span>
        ${retBadge}
      </div>
      <button type="button" class="subroll-btn-print" title="Drukuj etykietę rolki" onclick="printSubrollZpl('${scannerEscapeHtml(sr.kod_rolki)}')">🖨️ Etykieta</button>
    </div>
    <div class="scanned-subroll-body">
      <div class="scanned-subroll-main">
        <div class="scanned-subroll-name">${scannerEscapeHtml(p.nazwa || 'Folia')}</div>
        <div class="scanned-subroll-code">${scannerEscapeHtml(sr.kod_rolki)}</div>
      </div>
      <div class="scanned-subroll-metrics">
        <div class="scanned-subroll-qty">${qtyText}</div>
        ${kgText ? `<div class="scanned-subroll-kg">${kgText}</div>` : ''}
      </div>
    </div>
    <div class="scanned-subroll-hint">
      Zeskanuj <strong>LP01</strong>, aby wydać tę rolkę na maszynę (paleta-matka poniżej zostanie na magazynie).
    </div>
  `;
  card.classList.remove('is-hidden');
}

function renderPalletSubrollsPanel(p, locUpper, isBlocked, isUsedUp) {
  renderScannedSubrollCard(p);
  const container = document.getElementById('palletSubrollsContainer');
  if (!container) return;
  const subrolls = Array.isArray(p.subrolls) ? p.subrolls : [];
  const isLp01Roll = ['LP01', 'MASZYNA'].includes(locUpper) && (p.inventory_type === 'Opakowanie' || p.is_pkg);

  if (isLp01Roll && !isUsedUp) {
    container.classList.remove('is-hidden');
    if (p.film_assignment) {
      const prepared = p.film_assignment.role === 'prepared';
      const rollCode = p.scanned_roll_code || p.nr_palety || ('OPK-' + p.id);
      const actionBtnHtml = prepared
        ? `<div style="margin-top:10px;"><button type="button" class="subroll-trigger-btn" style="background:#475569;" onclick="releaseScannerPreparedRoll()">↩️ Zwolnij przygotowaną rolkę z LP01</button></div>`
        : `<div style="margin-top:10px;"><button type="button" class="subroll-trigger-btn" style="background:#dc2626;" onclick="openScannerCloseRollModal()">🛑 Zdejmij rolkę z maszyny (kg / szt.)</button></div>`;
      container.innerHTML = `<div class="subrolls-lp01-hint"><strong>${prepared ? '🔄 Rolka przygotowana do wymiany' : '✅ Rolka aktualnie używana'} · zlecenie #${Number(p.film_assignment.plan_id)}</strong><div style="margin:8px 0;font-weight:700;overflow-wrap:anywhere;">${scannerEscapeHtml(rollCode)}</div>${prepared ? 'Po fizycznym założeniu tej rolki <strong>zeskanuj maszynę LP01</strong>. Otworzy się potwierdzenie wymiany i rozliczenie poprzedniej rolki.' : 'Ta rolka aktualnie pracuje na maszynie. Możesz ją zdjąć poniżej albo wymienić skanując nową rolkę ROL i LP01.'}${actionBtnHtml}</div>`;
      return;
    }
    container.innerHTML = '<div class="subrolls-lp01-hint">💡 <strong>Zwrot końcówki:</strong> zeskanuj etykietę palety-matki (<code>OPK...</code>), aby dopiąć tę rolkę jako podrolkę, albo zeskanuj strefę (np. <code>MOP01</code>), aby odłożyć ją luzem.</div>';
    return;
  }

  if (!subrolls.length) {
    container.innerHTML = '';
    container.classList.add('is-hidden');
    return;
  }

  const selectedId = p.selected_subroll ? Number(p.selected_subroll.id) : null;
  const rowsHtml = subrolls.map((r) => {
    const selCls = selectedId === Number(r.id) ? ' subroll-row--selected' : '';
    const retBadge = r.zrodlo === 'ZWROT_LP01' ? '<span class="subroll-return-tag">Zwrot LP01</span>' : '';
    return `
      <div class="subroll-row${selCls}">
        <div class="subroll-info">
          <div class="subroll-label-line">Rolka #${Number(r.nr_rolki)} ${retBadge}</div>
          <div class="subroll-code">${scannerEscapeHtml(r.kod_rolki)}</div>
        </div>
        <div class="subroll-actions">
          <span class="subroll-qty">${Number(r.ilosc_szt).toLocaleString('pl-PL')} szt${r.weight_kg != null ? `<small style="display:block;font-weight:500;">${Number(r.weight_kg).toLocaleString('pl-PL',{maximumFractionDigits:3})} kg</small>` : ''}</span>
          <button type="button" class="subroll-btn-print" title="Drukuj etykietę podrolki" onclick="printSubrollZpl('${scannerEscapeHtml(r.kod_rolki)}')">🖨️</button>
        </div>
      </div>
    `;
  }).join('');

  const unassigned = Number(p.unassigned_szt || 0);
  const assigned = Number(p.subrolls_total_szt || 0);
  container.classList.remove('is-hidden');
  container.innerHTML = `
    <div class="subrolls-header">
      <span class="subrolls-title">Podrolki na palecie (${subrolls.length})</span>
      <span class="subrolls-meta">W rolkach: ${assigned.toLocaleString('pl-PL')} szt · Luzem: ${unassigned.toLocaleString('pl-PL')} szt</span>
    </div>
    <div class="subrolls-list">${rowsHtml}</div>
  `;


}
let currentStationReturnPallet = null;

function scannerEscapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[character]);
}

function showStation(station) {
  hidePallet();
  const stationCard = document.getElementById('stationCard');
  const stationCodeEl = document.getElementById('stationCode');
  const itemsListEl = document.getElementById('stationItemsList');
  const noStationMsg = document.getElementById('nostationMsg');
  const scanInput = document.getElementById('scanInput');

  if (stationCodeEl) stationCodeEl.textContent = station.station_code;
  if (itemsListEl) itemsListEl.innerHTML = '';

  const assignedCard = document.getElementById('stationAssignedMaterialCard');
  const assignedNameEl = document.getElementById('stationAssignedName');
  const assignedSSCCEl = document.getElementById('stationAssignedSSCC');
  const assignedDateEl = document.getElementById('stationAssignedDate');
  const assignedQtyEl = document.getElementById('stationAssignedQty');

  const stock = station.warehouse_stock || {};
  const assigned = stock.assigned_material || {};
  const stationReturnButton = document.getElementById('stationReturnBtnContainer');
  currentStationReturnPallet = null;
  if (stationReturnButton) stationReturnButton.style.display = 'none';

  if (station.is_production_station && assigned.has_active_assignment && Number(assigned.stan_stacji) > 0) {
    if (assignedCard) assignedCard.style.display = 'flex';
    if (assignedNameEl) assignedNameEl.textContent = assigned.name;
    if (assignedSSCCEl) assignedSSCCEl.textContent = assigned.sscc || '—';
    if (assignedDateEl) assignedDateEl.textContent = assigned.wstawiono || 'Bieżący zasyp';
    if (assignedQtyEl) assignedQtyEl.textContent = parseFloat(assigned.stan_stacji || 0).toFixed(1);
    if (Number(assigned.surowiec_id) > 0 && Number(assigned.ruch_id) > 0 && Number(assigned.stan_stacji) > 0) {
      currentStationReturnPallet = {
        id: assigned.surowiec_id, ruch_produkcja_id: assigned.ruch_id, plan_id: assigned.plan_id,
        lokalizacja: station.station_code, stan_magazynowy: Number(assigned.stan_stacji),
        nr_palety: assigned.sscc, nazwa: assigned.name
      };
      if (stationReturnButton) stationReturnButton.style.display = 'block';
    }
    if (noStationMsg) noStationMsg.style.display = 'none';
  } else if (station.items && station.items.length > 0) {
    if (assignedCard) assignedCard.style.display = 'none';
    station.items.forEach(item => {
      const itemEl = document.createElement('div');
      itemEl.className = 'station-item';
      itemEl.style.cursor = 'default';
      itemEl.onclick = () => {
        showToast('⚠️ Aby wydać lub przenieść paletę, zeskanuj etykietę bezpośrednio z palety (SSCC).', 'warn');
        if (scanInput) scanInput.focus();
      };
      itemEl.innerHTML = `
        <div class="station-item-name">${scannerEscapeHtml(item.nazwa)}</div>
        <div class="station-item-details">
          <span><strong>Ilość:</strong> ${parseFloat(item.stan_magazynowy).toFixed(1)} kg</span>
          <span><strong>ID:</strong> ${scannerEscapeHtml(item.inventory_code || '')}</span>
          ${item.nr_partii ? `<span><strong>Partia:</strong> ${scannerEscapeHtml(item.nr_partii)}</span>` : ''}
        </div>
      `;
      itemsListEl.appendChild(itemEl);
    });
    if (noStationMsg) noStationMsg.style.display = 'none';
  } else {
    if (assignedCard) assignedCard.style.display = 'none';
    if (noStationMsg) noStationMsg.style.display = 'block';
  }

  if (stationCard) stationCard.style.display = 'block';
  renderStationWarehouseStock(station);
  if (scanInput) {
    scanInput.value = '';
    scanInput.focus();
  }
}

function hideStation() {
  currentStationReturnPallet = null;
  const stationCard = document.getElementById('stationCard');
  if (stationCard) {
    stationCard.style.display = 'none';
  }
  hideStationWarehouseStock();
}

function openStationReturnModal() {
  if (currentStationReturnPallet) openScannerReturnModal(currentStationReturnPallet);
}

function toggleStationWarehouseStock() {
  const btn = document.getElementById('stationWarehouseStockToggleBtn');
  const content = document.getElementById('stationWarehouseStockContent');
  if (!content) return;
  const isHidden = window.getComputedStyle(content).display === 'none';
  content.style.display = isHidden ? 'block' : 'none';
  if (btn) {
    if (isHidden) {
      btn.classList.add('active');
    } else {
      btn.classList.remove('active');
    }
  }
}

function hideStationWarehouseStock() {
  const wrap = document.getElementById('stationWarehouseStockWrap');
  const content = document.getElementById('stationWarehouseStockContent');
  const btn = document.getElementById('stationWarehouseStockToggleBtn');
  const assignedCard = document.getElementById('stationAssignedMaterialCard');
  if (assignedCard) assignedCard.style.display = 'none';
  if (wrap) wrap.style.display = 'none';
  if (content) content.style.display = 'none';
  if (btn) btn.classList.remove('active');
}

function escapeStationHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderStationWarehouseStock(station) {
  const wrap = document.getElementById('stationWarehouseStockWrap');
  const badge = document.getElementById('stationWarehouseStockBadge');
  const targetInfo = document.getElementById('stationWarehouseStockTargetInfo');
  const listEl = document.getElementById('stationWarehouseStockList');
  const emptyEl = document.getElementById('stationWarehouseStockEmpty');
  const content = document.getElementById('stationWarehouseStockContent');
  const btn = document.getElementById('stationWarehouseStockToggleBtn');

  if (!wrap) return;

  // Only show for production stations as requested
  if (!station || !station.is_production_station) {
    wrap.style.display = 'none';
    return;
  }

  wrap.style.display = 'block';
  // Collapsed by default as expandable option
  if (content) content.style.display = 'none';
  if (btn) btn.classList.remove('active');

  const stock = station.warehouse_stock || {};
  const totalPallets = stock.total_pallets || 0;
  const totalWeight = stock.total_weight || 0;
  const targetMaterial = stock.target_material || (stock.assigned_material && stock.assigned_material.name) || '';
  const pallets = stock.pallets || [];

  if (badge) {
    badge.textContent = `${totalPallets} ${totalPallets === 1 ? 'paleta' : (totalPallets >= 2 && totalPallets <= 4 ? 'palety' : 'palet')}`;
    if (totalWeight > 0) {
      badge.textContent += ` (${parseFloat(totalWeight).toFixed(1)} kg)`;
    }
  }

  if (targetInfo) {
    if (targetMaterial) {
      targetInfo.innerHTML = `<span>Dostępne palety tylko dla surowca:</span> <span class="station-wh-target-pill">${escapeStationHtml(targetMaterial)}</span>`;
      targetInfo.style.display = 'block';
    } else {
      targetInfo.style.display = 'none';
    }
  }

  if (listEl) listEl.innerHTML = '';

  if (totalPallets > 0 && pallets.length > 0) {
    if (emptyEl) emptyEl.style.display = 'none';

    pallets.forEach(p => {
      const card = document.createElement('div');
      card.className = 'station-wh-pallet-card';
      card.title = `Kliknij, aby wybrać paletę ${p.nr_palety} w skanerze`;
      card.onclick = () => {
        if (typeof lookupPallet === 'function') {
          lookupPallet(p.nr_palety);
        } else if (typeof showPallet === 'function') {
          showPallet(p);
        }
      };

      const loc = String(p.lokalizacja || '').trim().toUpperCase();
      let locClass = 'loc-default';
      let locIcon = 'place';
      if (loc === 'MP01') {
        locClass = 'loc-mp01';
        locIcon = 'warehouse';
      } else if (loc.startsWith('R')) {
        locClass = 'loc-rack';
        locIcon = 'shelves';
      } else if (loc.startsWith('BF')) {
        locClass = 'loc-buffer';
        locIcon = 'layers';
      }

      const qtyFormatted = parseFloat(p.stan_magazynowy || 0).toFixed(1);

      card.innerHTML = `
        <div class="station-wh-pallet-card-left">
          <div class="station-wh-mat-name">${escapeStationHtml(p.nazwa)}</div>
          <div class="station-wh-pallet-sub">
            <span><strong>SSCC:</strong> ${escapeStationHtml(p.nr_palety)}</span>
            ${p.nr_partii ? `<span><strong>Partia:</strong> ${escapeStationHtml(p.nr_partii)}</span>` : ''}
            ${p.data_przydatnosci ? `<span><strong>Ważność:</strong> ${escapeStationHtml(p.data_przydatnosci)}</span>` : ''}
          </div>
        </div>
        <div class="station-wh-pallet-card-right">
          <div class="station-wh-qty">${qtyFormatted} ${escapeStationHtml(p.jednostka || 'kg')}</div>
          <span class="station-wh-loc-badge ${locClass}">
            <span class="material-icons" style="font-size:14px;">${locIcon}</span>
            <span>${escapeStationHtml(loc)}</span>
          </span>
        </div>
      `;
      listEl.appendChild(card);
    });
  } else {
    if (emptyEl) emptyEl.style.display = 'block';
  }
}

function showPallet(p) {
  if (p.is_bucket && p.is_free) {
    hidePallet();
    showToast(`Wiadro W${String(p.kod_wiadra || '').padStart(2, '0')} jest wolne. Można rozpocząć nowe naważanie.`, 'info');
    return;
  }
  if (p.is_bucket && (p.is_used_up || p.status === 'wrzucone_do_mieszalnika')) {
    hidePallet();
    showToast(`Wiadro W${String(p.kod_wiadra || '').padStart(2, '0')} zostało już zużyte. Zeskanuj etykietę kolejnego napełnienia.`, 'warning');
    return;
  }
  if (p.is_unconfirmed_wg) {
    openWgAcceptModal(p);
    return;
  }
  currentPallet = p;
  hideStation();
  const palletInfo = document.getElementById('palletInfoCard');
  if (palletInfo) palletInfo.style.display = 'block';
  const palletLocEl = document.getElementById('palletLoc');
  if (palletLocEl) {
    if (p.lokalizacja === 'OCZEKUJĄCE' && p.source_location) {
      palletLocEl.innerHTML = `<span style="color: #d97706; font-weight: bold;">OCZEKUJĄCE</span> <span style="font-size: 11px; font-weight: normal; color: #64748b;">(z: ${scannerEscapeHtml(p.source_location)})</span>`;
    } else {
      palletLocEl.textContent = p.lokalizacja || '—';
    }
  }

  const palletNameEl = document.getElementById('palletName');
  if (palletNameEl) palletNameEl.textContent = p.scanned_roll_code && p.film_assignment ? `${p.nazwa} — ${p.film_assignment.role === 'prepared' ? 'Przygotowana do wymiany' : 'Używana rolka'}` : p.nazwa;

  const idVal = document.getElementById('palletIdVal');
  if (idVal) idVal.textContent = p.id ? `#${p.id}` : '—';

  const histBtn = document.getElementById('palletHistoryBtn');
  if (histBtn) histBtn.style.display = 'inline-flex';

  const qtyContainer = document.querySelector('.pallet-qty');
  if (qtyContainer) {
    if (p.is_bucket) {
      qtyContainer.innerHTML = `<span id="palletQty">${parseInt(p.stan_magazynowy, 10)}</span> ${scannerEscapeHtml(p.jednostka || 'składniki')}`;
    } else if (p.unit === 'szt.' || p.unit === 'szt' || p.inventory_type === 'Opakowanie' || p.is_pkg) {
      const rawVal = parseFloat(p.stan_magazynowy || 0);
      const qtyFormatted = Number.isInteger(rawVal) ? String(parseInt(rawVal, 10)) : rawVal.toFixed(1);
      qtyContainer.innerHTML = `<span id="palletQty">${qtyFormatted}</span> ${scannerEscapeHtml(p.unit || 'szt.')}`;
    } else {
      qtyContainer.innerHTML = `<span id="palletQty">${parseFloat(p.stan_magazynowy || 0).toFixed(1)}</span> ${scannerEscapeHtml(p.unit || 'kg')}`;
    }
  }

  const isTransferOrder = Boolean(p.is_transfer || p.is_magazyn_dostawy || p.transfer);
  if (qtyContainer && p.weight_kg != null) {
    qtyContainer.insertAdjacentHTML('beforeend', `<span style="display:block;font-size:16px;font-weight:600;color:#475569;">${Number(p.weight_kg).toLocaleString('pl-PL',{maximumFractionDigits:3})} kg</span>`);
  }
  const isUsedUp = !isTransferOrder && (p.is_used_up || parseFloat(p.stan_magazynowy || 0) <= 0);
  const isBlocked = Boolean(p.is_blocked) && !isTransferOrder;
  const isPending = isTransferOrder || (p.lokalizacja && (p.lokalizacja.toUpperCase().includes('OCZEK') || p.lokalizacja.toUpperCase().includes('TRANZYT')));
  const typePill = document.getElementById('palletTypePill');
  if (typePill) {
    const invType = p.inventory_type || 'Surowiec';
    if (isTransferOrder) {
      const trfCode = (p.transfer && p.transfer.transfer_code) || 'ZLECENIE';
      typePill.textContent = `📦 W ZLECENIU: ${trfCode} (PRZYJĘCIE W LOCIE)`;
      typePill.className = 'pill';
      typePill.style.background = '#0284c7';
      typePill.style.color = '#fff';
    } else if (isBlocked) {
      typePill.textContent = '⛔ ZABLOKOWANA (BLOKADA MAGAZYNOWA)';
      typePill.className = 'pill';
      typePill.style.background = '#dc2626';
      typePill.style.color = '#fff';
    } else if (isUsedUp) {
      typePill.textContent = p.is_bucket ? 'WIADRO JUŻ ZUŻYTE' : 'Zużyta / Rozchodowana';
      typePill.className = 'pill';
      typePill.style.background = '#ef4444';
      typePill.style.color = '#fff';
    } else if (isPending) {
      typePill.className = 'pill';
      typePill.style.background = '#f59e0b';
      typePill.style.color = '#fff';
      typePill.textContent = p.status_info ? `⏳ ${p.status_pl || 'Oczekuje na przyjęcie'} (${p.status_info})` : `⏳ ${p.status_pl || 'Oczekuje na przyjęcie'}`;
    } else if (p.is_bucket) {
      typePill.className = 'pill';
      typePill.style.background = '#8b5cf6';
      typePill.style.color = '#fff';
      typePill.textContent = p.status_pl || invType;
    } else if (invType === 'Wyrób Gotowy') {
      typePill.className = 'pill';
      typePill.style.background = '#10b981';
      typePill.style.color = '#fff';
      typePill.textContent = invType;
    } else if (invType === 'Surowiec') {
      typePill.className = 'pill';
      typePill.style.background = '#3b82f6';
      typePill.style.color = '#fff';
      typePill.textContent = invType;
    } else if (invType === 'Opakowanie') {
      typePill.className = 'pill';
      typePill.style.background = '#f59e0b';
      typePill.style.color = '#fff';
      typePill.textContent = invType;
    } else {
      typePill.className = 'pill';
      typePill.style.background = '#64748b';
      typePill.style.color = '#fff';
      typePill.textContent = invType;
    }
    typePill.style.display = 'inline-block';
  }

  const ssccEl = document.getElementById('palletSSCC');
  if (ssccEl) ssccEl.textContent = p.nr_palety || p.inventory_code || '—';

  const partiaEl = document.getElementById('palletPartia');
  if (partiaEl) partiaEl.textContent = p.nr_partii || '—';

  const dataProdEl = document.getElementById('palletDataProd');
  if (dataProdEl) dataProdEl.textContent = p.data_produkcji || '—';

  const dataWazEl = document.getElementById('palletDataWaz');
  if (dataWazEl) dataWazEl.textContent = p.data_przydatnosci || '—';

  const locUpper = (p.lokalizacja || '').toUpperCase();
  const isProductionStation = !isUsedUp && (locUpper.startsWith('BB') || locUpper.startsWith('MZ') || locUpper.startsWith('WZ') || locUpper.startsWith('Z') || locUpper.startsWith('KO') || (/^K\d+/i.test(locUpper)) || locUpper.startsWith('PSD') || locUpper.startsWith('MIX')) && !locUpper.startsWith('BF_') && !locUpper.startsWith('BF');

  const returnBtn = document.getElementById('scannerReturnBtnContainer');
  if (returnBtn) {
    returnBtn.style.display = isProductionStation ? 'block' : 'none';
  }

  const restoreBtn = document.getElementById('scannerRestoreBtnContainer');
  if (restoreBtn) {
    const canRestore = Boolean(!p.is_bucket && (typeof CAN_RESTORE_PALLET !== 'undefined' ? CAN_RESTORE_PALLET : window.CAN_RESTORE_PALLET) && isUsedUp);
    restoreBtn.style.display = canRestore ? 'block' : 'none';
  }

  const splitBtn = document.getElementById('scannerSplitBtnContainer');
  if (splitBtn) {
    const canSplit = !isTransferOrder && !isUsedUp && !isBlocked && !p.is_bucket && parseFloat(p.stan_magazynowy || 0) > 0;
    splitBtn.style.display = canSplit && !p.film_assignment ? 'block' : 'none';
  }

  const tapeSplitBtn = document.getElementById('scannerTapeSplitBtnContainer');
  if (tapeSplitBtn) {
    const pkgTypeLower = String(p.typ_opakowania || '').toLowerCase();
    const isTapePkg = pkgTypeLower.includes('taśm') || pkgTypeLower.includes('tasm') || p.inventory_type === 'Opakowanie' || Boolean(p.is_pkg);
    const availUnassigned = p.unassigned_szt !== undefined ? Number(p.unassigned_szt) : parseFloat(p.stan_magazynowy || 0);
    const canTapeSplit = !isTransferOrder && !isUsedUp && !isBlocked && !p.is_bucket && availUnassigned > 0 && isTapePkg && !['LP01', 'MASZYNA'].includes(locUpper);
    tapeSplitBtn.style.display = canTapeSplit ? 'block' : 'none';
  }

  renderPalletSubrollsPanel(p, locUpper, isBlocked, isUsedUp);

  const palletCard = document.getElementById('palletCard');
  if (palletCard) palletCard.classList.add('visible');

  const nopalletMsg = document.getElementById('nopalletMsg');
  if (nopalletMsg) nopalletMsg.style.display = 'none';

  const scanInput = document.getElementById('scanInput');
  const mainTitle = document.getElementById('scanTitleText');
  const titleIcon = document.getElementById('scanTitleIcon');
  const iconEl = document.querySelector('.input-icon');

  if (scanInput) {
    if (window.justConfirmedLoc) {
      const confLoc = window.justConfirmedLoc;
      window.justConfirmedLoc = null;
      currentPallet = null;
      if (mainTitle) mainTitle.textContent = `✅ Paleta zatwierdzona na: ${confLoc}`;
      if (titleIcon) {
        titleIcon.textContent = 'check_circle';
        titleIcon.style.color = '#16a34a';
      }
      scanInput.placeholder = 'Skanuj kod kolejnej palety lub regału...';
      scanInput.style.borderColor = '#16a34a';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#16a34a';
    } else if (p.receiving_required) {
      if (mainTitle) mainTitle.textContent = 'Najpierw kliknij Odbierz / Przyjmij na stronie transferów';
      if (titleIcon) { titleIcon.textContent = 'warning'; titleIcon.style.color = '#d97706'; }
      scanInput.placeholder = 'Po rozpoczęciu odbioru zeskanuj paletę ponownie...';
      scanInput.style.borderColor = '#d97706';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#d97706';
    } else if (isTransferOrder) {
      if (mainTitle) mainTitle.textContent = 'Zeskanuj regał docelowy (przyjęcie w locie)';
      if (titleIcon) {
        titleIcon.textContent = 'move_to_inbox';
        titleIcon.style.color = '#0284c7';
      }
      scanInput.placeholder = 'Zeskanuj regał docelowy (np. R040101 lub MP01)...';
      scanInput.style.borderColor = '#0284c7';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#0284c7';
    } else if (isBlocked) {
      if (mainTitle) mainTitle.textContent = '⛔ Paleta zablokowana — nie można przesunąć!';
      if (titleIcon) {
        titleIcon.textContent = 'block';
        titleIcon.style.color = '#dc2626';
      }
      scanInput.placeholder = 'Paleta zablokowana ręcznie — zeskanuj inną...';
      scanInput.style.borderColor = '#dc2626';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#dc2626';
    } else if (isUsedUp) {
      if (mainTitle) mainTitle.textContent = p.is_bucket ? 'Wiadro już zużyte — zeskanuj kolejne' : 'Paleta zużyta (0 kg) — zeskanuj nową paletę';
      if (titleIcon) {
        titleIcon.textContent = 'block';
        titleIcon.style.color = '#ef4444';
      }
      scanInput.placeholder = p.is_bucket ? 'Zeskanuj etykietę kolejnego napełnienia...' : 'Paleta zużyta (0 kg) — zeskanuj inny kod...';
      scanInput.style.borderColor = '#ef4444';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#ef4444';
    } else {
      if (mainTitle) mainTitle.textContent = 'Zeskanuj lokalizację docelową';
      if (titleIcon) {
        titleIcon.textContent = 'place';
        titleIcon.style.color = '#2563eb';
      }
      scanInput.placeholder = 'np. R040101 lub BB01 (lub zeskanuj inną paletę)';
      scanInput.style.borderColor = '#2563eb';
      scanInput.style.borderWidth = '2px';
      if (iconEl) iconEl.style.color = '#2563eb';
    }

    scanInput.value = '';
    scanInput.focus();
  }

  pendingProductionLoc = null;

  // Clear any legacy timeouts and ensure countdown bar is hidden
  if (window.hidePalletTimeout) {
    clearTimeout(window.hidePalletTimeout);
    window.hidePalletTimeout = null;
  }
  window.hideAfterLoad = false;
  const barContainer = document.getElementById('palletTimeoutBarContainer');
  if (barContainer) {
    barContainer.style.display = 'none';
  }
}

function hidePallet() {
  if (window.hidePalletTimeout) {
    clearTimeout(window.hidePalletTimeout);
    window.hidePalletTimeout = null;
  }
  window.hideAfterLoad = false;
  currentPallet = null;
  const palletInfo = document.getElementById('palletInfoCard');
  if (palletInfo) palletInfo.style.display = 'none';
  const palletCard = document.getElementById('palletCard');
  if (palletCard) palletCard.classList.remove('visible');

  const nopalletMsg = document.getElementById('nopalletMsg');
  if (nopalletMsg) nopalletMsg.style.display = 'block';

  const idVal = document.getElementById('palletIdVal');
  if (idVal) idVal.textContent = '—';

  const histBtn = document.getElementById('palletHistoryBtn');
  if (histBtn) histBtn.style.display = 'none';
  closeScannerHistoryModal();

  const typePill = document.getElementById('palletTypePill');
  if (typePill) typePill.style.display = 'none';

  const restoreBtn = document.getElementById('scannerRestoreBtnContainer');
  if (restoreBtn) restoreBtn.style.display = 'none';

  const subrollsBox = document.getElementById('palletSubrollsContainer');
  if (subrollsBox) {
    subrollsBox.innerHTML = '';
    subrollsBox.classList.add('is-hidden');
  }
  renderScannedSubrollCard(null);

  const barContainer = document.getElementById('palletTimeoutBarContainer');
  if (barContainer) barContainer.style.display = 'none';

  const mainTitle = document.getElementById('scanTitleText');
  if (mainTitle) mainTitle.textContent = 'Skanuj kod regału lub palety';
  const titleIcon = document.getElementById('scanTitleIcon');
  if (titleIcon) {
    titleIcon.textContent = 'barcode_reader';
    titleIcon.style.color = 'var(--primary-color, #3b82f6)';
  }
  const scanInput = document.getElementById('scanInput');
  if (scanInput) {
    scanInput.value = '';
    scanInput.placeholder = 'Wpisz lub zeskanuj kod (np. R030101, SSCC, PAL-15)';
    scanInput.style.borderColor = '';
    scanInput.style.borderWidth = '';
    scanInput.focus();
    scanInput.dispatchEvent(new Event('input', { bubbles: true }));
  }
  const iconEl = document.querySelector('.input-icon');
  if (iconEl) iconEl.style.color = '';
}

function copyScannerPalletSSCC(btnEl) {
  const ssccNode = document.getElementById('palletSSCC');
  const txt = ssccNode ? ssccNode.innerText.trim() : '';
  if (!txt || txt === '—' || !navigator.clipboard) return;
  navigator.clipboard.writeText(txt).then(() => {
    const icon = btnEl && btnEl.querySelector('.material-icons');
    if (!icon) return;
    icon.textContent = 'check';
    btnEl.classList.add('is-copied');
    setTimeout(() => {
      icon.textContent = 'content_copy';
      btnEl.classList.remove('is-copied');
    }, 1500);
  });
}

function clearScannerInputById(inputId) {
  const inp = document.getElementById(inputId);
  if (!inp) return;
  inp.value = '';
  inp.focus();
  inp.dispatchEvent(new Event('input', { bubbles: true }));
}
