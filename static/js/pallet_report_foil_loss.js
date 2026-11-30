(function () {
    'use strict';

    function setStatus(box, text, isError) {
        var el = box.querySelector('[data-foil-loss-status]');
        if (!el) return;
        el.textContent = text || '';
        el.classList.remove('foil-loss-status--err', 'foil-loss-status--ok');
        if (text) {
            el.classList.add(isError ? 'foil-loss-status--err' : 'foil-loss-status--ok');
        }
    }

    function sendOverride(box, valueOrNull) {
        var linia = box.getAttribute('data-linia') || 'AGRO';
        var planId = parseInt(box.getAttribute('data-plan-id'), 10);
        var autoVal = parseInt(box.getAttribute('data-auto-value'), 10) || 0;
        if (!planId) return;

        setStatus(box, 'Zapisywanie...', false);
        fetch('/api/pallet-report/foil-loss', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin',
            body: JSON.stringify({
                linia: linia,
                plan_id: planId,
                strata_szt: valueOrNull
            })
        })
            .then(function (resp) {
                return resp.json().then(function (data) {
                    return { ok: resp.ok, data: data || {} };
                });
            })
            .then(function (result) {
                if (!result.ok || !result.data.success) {
                    setStatus(box, result.data.message || 'Błąd zapisu korekty.', true);
                    return;
                }
                var isOverride = Boolean(result.data.is_override);
                var nextVal = isOverride ? result.data.strata_szt : autoVal;
                var valEl = box.querySelector('[data-foil-loss-value]');
                var badgeEl = box.querySelector('[data-foil-loss-badge]');
                var editor = box.querySelector('[data-foil-loss-editor]');
                var input = box.querySelector('[data-foil-loss-input]');
                if (valEl) valEl.textContent = nextVal + ' szt.';
                if (badgeEl) badgeEl.hidden = !isOverride;
                if (input) input.value = String(nextVal);
                if (editor) editor.hidden = true;
                setStatus(box, result.data.message || 'Zapisano.', false);
            })
            .catch(function () {
                setStatus(box, 'Błąd połączenia z serwerem.', true);
            });
    }

    document.addEventListener('click', function (event) {
        var btn = event.target.closest('[data-foil-loss-action]');
        if (!btn) return;
        var box = btn.closest('[data-foil-loss-box]');
        if (!box) return;
        var action = btn.getAttribute('data-foil-loss-action');
        var editor = box.querySelector('[data-foil-loss-editor]');
        var input = box.querySelector('[data-foil-loss-input]');

        if (action === 'open') {
            if (editor) editor.hidden = !editor.hidden;
            if (editor && !editor.hidden && input) {
                input.focus();
                input.select();
            }
            setStatus(box, '', false);
            return;
        }
        if (action === 'cancel') {
            if (editor) editor.hidden = true;
            setStatus(box, '', false);
            return;
        }
        if (action === 'reset') {
            sendOverride(box, null);
            return;
        }
        if (action === 'save') {
            var raw = input ? String(input.value).trim() : '';
            if (raw === '' || !/^-?\d+$/.test(raw)) {
                setStatus(box, 'Wpisz liczbę całkowitą (szt.).', true);
                return;
            }
            sendOverride(box, parseInt(raw, 10));
        }
    });
})();
