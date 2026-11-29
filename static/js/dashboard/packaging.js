/**
 * Dashboard Packaging Management Logic
 * Handles linking and returning packaging materials on Zebra terminals.
 */

function linkPackaging(opakId, planId) {
    window.location.assign('/agro/folio?plan_id=' + encodeURIComponent(planId) + '#pobranie-folii');
}

function updateReturnModalUI() {
    const radios = document.getElementsByName('returnType');
    let type = 'partial';
    for(let i=0; i<radios.length; i++){
        if(radios[i].checked) type = radios[i].value;
    }
    
    const label = document.getElementById('returnOpakQtyLabel');
    const qtyInput = document.getElementById('returnOpakQty');
    
    if (type === 'partial') {
        label.innerText = 'Ile sztuk odkładasz na magazyn?';
        qtyInput.value = '';
    } else {
        label.innerText = 'Ile sztuk zostało na całej odkładanej rolce?';
        if (qtyInput.dataset.stan) {
            qtyInput.value = qtyInput.dataset.stan;
        }
    }
}

function openReturnPackagingModal(id, nazwa, stan, suggestedLoc) {
    const modal = document.getElementById('returnPackagingModal');
    if (!modal) return;
    document.getElementById('returnOpakId').value = id;
    document.getElementById('returnOpakName').innerText = nazwa;
    
    // Store stan globally or in a data attribute
    const qtyInput = document.getElementById('returnOpakQty');
    qtyInput.dataset.stan = stan;
    
    // Default to partial return
    const radios = document.getElementsByName('returnType');
    for (let i = 0; i < radios.length; i++) {
        if (radios[i].value === 'partial') {
            radios[i].checked = true;
        }
    }
    updateReturnModalUI();
    
    const locInput = document.getElementById('returnOpakLoc');
    locInput.value = suggestedLoc || '';
    if (suggestedLoc) {
        locInput.placeholder = "Sugerowana: " + suggestedLoc;
    } else {
        locInput.placeholder = "Wpisz kod, np. MOP01";
    }

    const printCheckbox = document.getElementById('returnOpakPrintLabel');
    if (printCheckbox) {
        printCheckbox.checked = true;
    }
    
    if (typeof modal.showModal === 'function') {
        modal.showModal();
    } else {
        modal.style.display = 'block';
    }
}

function closeReturnModal() {
    const modal = document.getElementById('returnPackagingModal');
    if (!modal) return;
    
    if (typeof modal.close === 'function') {
        modal.close();
    } else {
        modal.style.display = 'none';
    }
}

function submitReturnPackaging() {
    const id = document.getElementById('returnOpakId').value;
    let qty = document.getElementById('returnOpakQty').value;
    const loc = document.getElementById('returnOpakLoc').value.trim();
    const printCheckbox = document.getElementById('returnOpakPrintLabel');
    const shouldPrintLabel = !printCheckbox || !!printCheckbox.checked;
    
    const typeNode = document.querySelector('input[name="returnType"]:checked');
    const isPartial = typeNode && typeNode.value === 'partial';
    
    if(!qty || qty.trim() === '') qty = "0";
    if(parseFloat(qty) > 0 && !loc) return (typeof AppDialog !== 'undefined' ? AppDialog.alert('Podaj lokalizację zwrotu!') : alert('Podaj lokalizację zwrotu!'));
    
    fetch('/agro/api/opakowania/return', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            opakowanie_id: id,
            stan_po: qty,
            lokalizacja: loc,
            is_partial: isPartial,
            print_label: shouldPrintLabel,
        })
    }).then(r => r.json()).then(res => {
        if (!res.success) {
            if (typeof AppDialog !== 'undefined') AppDialog.alert('Błąd: ' + (res.error || 'Nieznany')); else alert('Błąd: ' + (res.error || 'Nieznany'));
            return;
        }

        const printResult = res.print_result || null;
        if (printResult && printResult.requested) {
            if (printResult.success) {
                if (typeof showToast === 'function') {
                    showToast('Zwrot zapisany. Etykieta informacyjna wydrukowana.', 'success');
                }
            } else {
                const warnMsg = 'Zwrot zapisany, ale wydruk etykiety nie powiódł się: ' + (printResult.message || 'Nieznany błąd');
                if (typeof showToast === 'function') {
                    showToast(warnMsg, 'warning');
                } else if (typeof AppDialog !== 'undefined') {
                    AppDialog.alert(warnMsg);
                } else {
                    alert(warnMsg);
                }
            }
        } else if (typeof showToast === 'function') {
            showToast('Zwrot zapisany.', 'success');
        }

        closeReturnModal();
        setTimeout(() => refreshPackagingView(), 300);
    }).catch(err => alert('Błąd połączenia: ' + err));
}

function reprintLastReturnPackagingLabel(btn) {
    const triggerBtn = btn && btn.tagName ? btn : null;
    const originalText = triggerBtn ? triggerBtn.innerText : '';

    if (triggerBtn) {
        triggerBtn.disabled = true;
        triggerBtn.innerText = 'DRUKOWANIE...';
    }

    fetch('/agro/api/opakowania/reprint_last_return_label', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
    }).then(r => r.json()).then(res => {
        if (res.success) {
            if (typeof showToast === 'function') {
                showToast('Ponowiono wydruk etykiety ostatniego zwrotu.', 'success');
            }
            return;
        }

        const msg = res.error || res.message || 'Nie udało się ponowić wydruku.';
        if (typeof showToast === 'function') {
            showToast(msg, 'warning');
        } else {
            alert(msg);
        }
    }).catch(err => {
        alert('Błąd połączenia: ' + err);
    }).finally(() => {
        if (triggerBtn) {
            triggerBtn.disabled = false;
            triggerBtn.innerText = originalText;
        }
    });
}

function undoPackagingLink(linkId) {
    if(!confirm('Czy na pewno chcesz cofnąć podpięcie tego opakowania? Opcja ta usunie to powiązanie.')) return;
    fetch('/agro/api/opakowania/undo_link', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ link_id: linkId })
    }).then(r => r.json()).then(res => {
        if(res.success) refreshPackagingView();
        else alert('Błąd: ' + (res.error || 'Nieznany'));
    }).catch(err => alert('Błąd połączenia: ' + err));
}

function undoPackagingReturn(linkId) {
    if(!confirm('Czy na pewno chcesz cofnąć zwrot tego opakowania? Opcja ta przywróci je na maszynę oraz cofnie stan magazynowy.')) return;
    fetch('/agro/api/opakowania/undo_return', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ link_id: linkId })
    }).then(r => r.json()).then(res => {
        if(res.success) refreshPackagingView();
        else alert('Błąd: ' + (res.error || 'Nieznany'));
    }).catch(err => alert('Błąd połączenia: ' + err));
}

