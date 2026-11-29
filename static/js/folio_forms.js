/* Order-scoped withdrawals: registered roll quantities cannot be edited. */
(function () {
  let counterAvailable=false;
  document.querySelectorAll('[data-foil-activation] button[type=submit]').forEach(button => {button.disabled=true;});
  document.addEventListener('folio-counter-availability',function(event) {
    counterAvailable=Boolean(event.detail);
    document.querySelectorAll('[data-foil-activation] button[type=submit]').forEach(button => {
      button.disabled=!counterAvailable;
      button.title=counterAvailable ? '' : 'Założenie rolki wymaga aktualnego licznika.';
    });
    document.querySelectorAll('[data-foil-activation]').forEach(function(form) {
    const mode = form.querySelector('[data-replacement-mode]');
    if (!mode) return;
    const wrap = form.querySelector('[data-replacement-remaining]');
    const remaining = wrap.querySelector('input');
    const preview = form.querySelector('[data-replacement-preview]');
    let current = null;
    function updatePreview() {
      if (mode.value !== 'empty') { preview.textContent='Wpisz fizyczną pozostałość. Zostanie na LP01 do zwrotu; nie jest korektą pustej rolki.'; return; }
      const late = form.querySelector('[name=replacement_at]');
      const stop = late && late.value.trim() ? Number(late.value) : current;
      if (stop === null || !Number.isFinite(stop)) return;
      const used = stop - Number(form.dataset.previousStart);
      const declared = Number(form.dataset.previousInitial);
      const difference = used - declared;
      preview.textContent='Deklarowano: '+declared+' szt. · Zużycie do wymiany: '+used+' szt. · Korekta ilości: '+(difference>0?'+':'')+difference+' szt. (nie strata).';
    }
    function updateMode() {
      const empty = mode.value === 'empty';
      wrap.hidden=empty; remaining.readOnly=empty; remaining.required=!empty;
      remaining.value=empty?'0':'';
      form.dataset.confirm=empty?'Potwierdzasz pustą poprzednią rolkę. Rozliczyć jej ilość z licznika i założyć nową?':'Rozliczyć pozostałość poprzedniej rolki i założyć nową?';
      updatePreview();
    }
    mode.addEventListener('change',updateMode);
    form.addEventListener('input',updatePreview);
    document.addEventListener('folio-counter-reading',function(event) {current=event.detail;updatePreview();});
    updateMode();
  });
  document.querySelectorAll('[data-foil-withdrawal]').forEach(form => form.dispatchEvent(new Event('folio-count-changed')));
  });
  document.querySelectorAll('[data-foil-withdrawal]').forEach(function (form) {
    const source = form.querySelector('[data-foil-source]');
    const amount = form.querySelector('[data-foil-amount]');
    const hint = form.querySelector('[data-foil-amount-hint]');
    const role = form.querySelector('[data-foil-role]');
    const replacement = form.querySelector('[data-foil-replacement]');
    function updateAvailability() {
      const needsCounter=role.value!=='prepared';
      const button=form.querySelector('button[type=submit]');
      button.disabled=form.dataset.submitting==='1' || (needsCounter && !counterAvailable);
      button.title=needsCounter && !counterAvailable ? 'Założenie lub wymiana rolki wymaga aktualnego licznika.' : '';
    }
    function updateSource() {
      const option = source.selectedOptions[0];
      const limit = Number(option && option.dataset.amount);
      const fixed = Boolean(option && option.dataset.fixed === '1');
      amount.readOnly = fixed;
      amount.value = fixed ? String(limit) : '';
      amount.disabled = !source.value;
      amount.max = limit > 0 ? String(limit) : '';
      hint.textContent = fixed ? 'Ilość zapisana na tej rolce ROL.' :
        (limit > 0 ? 'Dostępna wolna pula: ' + limit + ' szt.' : 'Wybierz źródło pobrania.');
    }
    function updateRole() {
      const replacing = role.value === 'replace';
      const recovery = form.querySelector('[data-foil-recovery]');
      if (recovery) {
        const recovering = role.value === 'recover_first';
        recovery.hidden = !recovering;
        const reason = recovery.querySelector('input');
        reason.disabled = !recovering;
        reason.required = recovering;
      }
      replacement.hidden = !replacing;
      const input = replacement.querySelector('input');
      input.disabled = !replacing;
      input.required = replacing;
      updateAvailability();
      const late = form.querySelector('[data-foil-late-replacement]');
      if (late) {
        late.hidden = !replacing;
        late.querySelectorAll('input').forEach(field => { field.disabled = !replacing; });
      }
    }
    source.addEventListener('change', updateSource);
    role.addEventListener('change', updateRole);
    form.addEventListener('folio-count-changed',updateAvailability);
    form.addEventListener('submit', function (event) {
      if ((role.value!=='prepared' && !counterAvailable) || !form.reportValidity() || form.dataset.submitting === '1') {
        event.preventDefault(); return;
      }
      form.dataset.submitting = '1';
      form.querySelector('button[type=submit]').disabled = true;
    });
    window.addEventListener('pageshow', function () {
      delete form.dataset.submitting;
      updateAvailability();
    });
    updateSource(); updateRole();
  });
})();
