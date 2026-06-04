/* ═══════════════════════════════════════════════════════════════
   core/toast.js — уведомления и индикатор загрузки.
   ═══════════════════════════════════════════════════════════════ */

let toastTimer = null;

export function showToast(msg, kind) {
  const existing = document.querySelector('.toast');
  if (existing) existing.remove();
  clearTimeout(toastTimer);
  const t = document.createElement('div');
  t.className = 'toast ' + (kind || '');
  t.textContent = msg;
  document.body.appendChild(t);
  toastTimer = setTimeout(() => t.remove(), 4000);
}

let loadingEl = null;

export function showLoading(on) {
  if (on && !loadingEl) {
    loadingEl = document.createElement('div');
    loadingEl.className = 'loading';
    loadingEl.innerHTML = '<div class="spinner"></div><span>Загрузка…</span>';
    const main = document.querySelector('main.active');
    if (main) main.appendChild(loadingEl);
  } else if (!on && loadingEl) {
    loadingEl.remove();
    loadingEl = null;
  }
}
