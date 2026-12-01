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

    function updateNotesBoxEmptyClass(box) {
        var notesBox = box.querySelector('[data-foil-loss-notes-box]');
        var list = box.querySelector('[data-foil-loss-notes-list]');
        if (!notesBox || !list) return;
        var hasItems = list.children.length > 0;
        notesBox.classList.toggle('foil-loss-notes-box--empty', !hasItems);
    }

    function buildNoteElement(note, canManage) {
        var li = document.createElement('li');
        li.className = 'foil-loss-note-item';
        li.setAttribute('data-note-id', String(note.id));

        var body = document.createElement('div');
        body.className = 'foil-loss-note-body';

        var textSpan = document.createElement('span');
        textSpan.className = 'foil-loss-note-text';
        textSpan.textContent = note.opis || '';

        var metaSpan = document.createElement('span');
        metaSpan.className = 'foil-loss-note-meta';
        metaSpan.textContent = (note.created_by_name || '') + (note.created_at ? ' · ' + note.created_at : '');

        body.appendChild(textSpan);
        body.appendChild(metaSpan);
        li.appendChild(body);

        if (canManage) {
            var delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'foil-loss-note-del-btn no-print';
            delBtn.setAttribute('data-foil-loss-action', 'delete-note');
            delBtn.setAttribute('data-note-id', String(note.id));
            delBtn.title = 'Usuń wpis';
            delBtn.textContent = '×';
            li.appendChild(delBtn);
        }
        return li;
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
                var origEl = box.querySelector('[data-foil-loss-original]');
                var valEl = box.querySelector('[data-foil-loss-value]');
                var badgeEl = box.querySelector('[data-foil-loss-badge]');
                var auditEl = box.querySelector('[data-foil-loss-audit]');
                var authorEl = box.querySelector('[data-foil-loss-author]');
                var timeEl = box.querySelector('[data-foil-loss-time]');
                var editor = box.querySelector('[data-foil-loss-editor]');
                var input = box.querySelector('[data-foil-loss-input]');

                if (origEl) {
                    origEl.textContent = autoVal + ' szt.';
                    origEl.hidden = !isOverride;
                }
                if (valEl) valEl.textContent = nextVal + ' szt.';
                if (badgeEl) badgeEl.hidden = !isOverride;
                if (auditEl) auditEl.hidden = !isOverride;
                if (authorEl) authorEl.textContent = result.data.updated_by_name || result.data.updated_by || '';
                if (timeEl) timeEl.textContent = result.data.updated_at || '';
                if (input) input.value = String(nextVal);
                if (editor) editor.hidden = true;
                setStatus(box, result.data.message || 'Zapisano.', false);
            })
            .catch(function () {
                setStatus(box, 'Błąd połączenia z serwerem.', true);
            });
    }

    function sendAddNote(box) {
        var linia = box.getAttribute('data-linia') || 'AGRO';
        var planId = parseInt(box.getAttribute('data-plan-id'), 10);
        var input = box.querySelector('[data-foil-loss-note-input]');
        var list = box.querySelector('[data-foil-loss-notes-list]');
        if (!planId || !input || !list) return;

        var opis = String(input.value || '').trim();
        if (!opis) {
            setStatus(box, 'Wpisz treść opisu.', true);
            input.focus();
            return;
        }

        setStatus(box, 'Dodawanie opisu...', false);
        fetch('/api/pallet-report/foil-loss/notes', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin',
            body: JSON.stringify({
                linia: linia,
                plan_id: planId,
                opis: opis
            })
        })
            .then(function (resp) {
                return resp.json().then(function (data) {
                    return { ok: resp.ok, data: data || {} };
                });
            })
            .then(function (result) {
                if (!result.ok || !result.data.success || !result.data.note) {
                    setStatus(box, result.data.message || 'Błąd dodawania opisu.', true);
                    return;
                }
                var canManage = box.getAttribute('data-can-manage') === '1';
                list.appendChild(buildNoteElement(result.data.note, canManage));
                input.value = '';
                updateNotesBoxEmptyClass(box);
                setStatus(box, result.data.message || 'Dodano opis.', false);
                input.focus();
            })
            .catch(function () {
                setStatus(box, 'Błąd połączenia z serwerem.', true);
            });
    }

    function sendDeleteNote(box, noteId) {
        if (!noteId) return;
        setStatus(box, 'Usuwanie opisu...', false);
        fetch('/api/pallet-report/foil-loss/notes/' + encodeURIComponent(String(noteId)), {
            method: 'DELETE',
            headers: {
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin'
        })
            .then(function (resp) {
                return resp.json().then(function (data) {
                    return { ok: resp.ok, data: data || {} };
                });
            })
            .then(function (result) {
                if (!result.ok || !result.data.success) {
                    setStatus(box, result.data.message || 'Błąd usuwania opisu.', true);
                    return;
                }
                var item = box.querySelector('[data-foil-loss-notes-list] [data-note-id="' + noteId + '"]');
                if (item) item.remove();
                updateNotesBoxEmptyClass(box);
                setStatus(box, result.data.message || 'Usunięto opis.', false);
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
            return;
        }
        if (action === 'add-note') {
            sendAddNote(box);
            return;
        }
        if (action === 'delete-note') {
            var noteId = parseInt(btn.getAttribute('data-note-id'), 10);
            sendDeleteNote(box, noteId);
        }
    });

    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Enter') return;
        var noteInput = event.target.closest('[data-foil-loss-note-input]');
        if (!noteInput) return;
        event.preventDefault();
        var box = noteInput.closest('[data-foil-loss-box]');
        if (box) sendAddNote(box);
    });
})();
