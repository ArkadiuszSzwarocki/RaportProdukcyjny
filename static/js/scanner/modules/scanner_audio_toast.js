/* ─── Scanner Sound and Audio Feedback ────────────────────── */
const AudioContextClass = window.AudioContext || window.webkitAudioContext;
let scannerAudioCtx = null;

function getScannerAudioContext() {
  if (!scannerAudioCtx && AudioContextClass) {
    scannerAudioCtx = new AudioContextClass();
  }
  return scannerAudioCtx;
}

function playBeep(type) {
  const ctx = getScannerAudioContext();
  if (!ctx) return;
  try {
    if (ctx.state === 'suspended') ctx.resume();
    const osc = ctx.createOscillator();
    const gainNode = ctx.createGain();
    osc.connect(gainNode);
    gainNode.connect(ctx.destination);

    if (type === 'success') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(800, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(1200, ctx.currentTime + 0.1);
      gainNode.gain.setValueAtTime(0.3, ctx.currentTime);
      gainNode.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.1);
      osc.start(ctx.currentTime);
      osc.stop(ctx.currentTime + 0.1);
    } else {
      osc.type = 'sawtooth';
      osc.frequency.setValueAtTime(300, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(150, ctx.currentTime + 0.3);
      gainNode.gain.setValueAtTime(0.3, ctx.currentTime);
      gainNode.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.3);
      osc.start(ctx.currentTime);
      osc.stop(ctx.currentTime + 0.3);
    }
  } catch (e) {
    console.warn("Audio play failed", e);
  }
}

let lastToastMsg = '';
let lastToastType = '';
let lastToastTime = 0;

function scannerResponseMessage(data) {
  const response = data || {};
  const message = typeof response.message === 'string' ? response.message.trim() : '';
  const error = typeof response.error === 'string' ? response.error.trim() : '';
  const text = message || error;
  const errors = {
    unauthenticated: 'Sesja wygasła. Zaloguj się ponownie.',
    forbidden: 'Brak uprawnień do wykonania tej operacji na wskazanej palecie.',
    hall_mismatch: 'Wybrana hala nie odpowiada hali operacji. Sprawdź wybór hali.',
    invalid_payload: 'Nieprawidłowe dane operacji. Zeskanuj ponownie paletę i lokalizację.',
    document_not_found: 'Nie znaleziono zlecenia. Odśwież listę zleceń.',
    authorization_unavailable: 'Nie udało się sprawdzić uprawnień. Spróbuj ponownie.',
  };
  return Object.hasOwn(errors, text) ? errors[text] : (text || (response.success ? 'Operacja wykonana.' : 'Nie udało się wykonać operacji. Spróbuj ponownie.'));
}

function showToast(msg, type) {
  msg = typeof msg === 'string' ? msg.trim() : '';
  if (!msg) msg = type === 'success' ? 'Operacja wykonana.' : 'Nie udało się wykonać operacji. Spróbuj ponownie.';
  const now = Date.now();
  if (msg === lastToastMsg && type === lastToastType && (now - lastToastTime) < 1800) {
    return;
  }
  lastToastMsg = msg;
  lastToastType = type;
  lastToastTime = now;

  playBeep(type);
  const container = document.getElementById('toast-container');
  if (!container) return;
  if (container.parentElement !== document.body) document.body.appendChild(container);

  const el = document.createElement('div');
  el.className = 'toast-msg';

  const colors = {success:'#166534', warn:'#92400e', danger:'#991b1b', info:'#0284c7'};
  el.style.background = colors[type] || '#0f172a';

  const textEl = document.createElement('span');
  textEl.className = 'toast-msg-text';
  textEl.textContent = msg;

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'toast-close-btn';
  closeBtn.setAttribute('aria-label', 'Zamknij powiadomienie');
  closeBtn.textContent = '✕';

  el.appendChild(textEl);
  el.appendChild(closeBtn);
  container.appendChild(el);

  let closed = false;
  let fadeTimer = null;
  const dismissToast = (immediate) => {
    if (closed) return;
    closed = true;
    clearTimeout(autoHideTimer);
    if (fadeTimer) clearTimeout(fadeTimer);
    if (immediate) {
      if (el.parentNode) el.parentNode.removeChild(el);
      return;
    }
    el.style.opacity = '0';
    el.style.transform = 'translateY(-8px)';
    fadeTimer = setTimeout(() => {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 350);
  };

  closeBtn.addEventListener('click', () => dismissToast(true));

  const autoHideTimer = setTimeout(() => {
    dismissToast(false);
  }, 10000);
}
