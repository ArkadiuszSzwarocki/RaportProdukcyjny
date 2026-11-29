async function convertReceptionFilmKg(index) {
    const item = items[index];
    if (!item || item.accepted || item.rejected) return;
    if (item.unit !== 'kg') { showToast('Aby przeliczyć folię, wybierz kg i wpisz wagę netto.', 'warning'); return; }
    const weight = Number(item.quantity || item.netWeight);
    const name = item.productName;
    if (!name || !Number.isFinite(weight) || weight <= 0) { showToast('Wybierz folię i wpisz dodatnią wagę netto w kg.', 'warning'); return; }
    try {
        const response = await fetch('/magazyn/inwentaryzacja/api/tasmy-przelicz', {method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify({nazwa:name,weight_kg:weight})});
        const result = await response.json();
        if (!response.ok || !result.success) throw Error(result.message || 'Nie udało się przeliczyć folii.');
        if (items[index] !== item || item.productName !== name || Number(item.quantity || item.netWeight) !== weight || item.unit !== 'kg') return;
        Object.assign(item,{quantity:result.pieces,unitsPerPallet:result.pieces,netWeight:0,unit:'szt',packageForm:'tasma',type:'opakowanie',scannedType:'opakowanie',filmWeightKg:weight,filmBagWeightKg:result.bag_weight_kg});
        renderItems(); saveDraftToStorage();
        showToast(weight + ' kg → ' + result.pieces + ' szt. (waga 1 szt.: ' + result.bag_weight_kg + ' kg)', 'success');
    } catch(error) { showToast(error.message,'danger'); }
}
