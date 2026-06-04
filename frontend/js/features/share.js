/* ═══════════════════════════════════════════════════════════════
   features/share.js — поделиться снепшотом или live-ссылкой.
   ═══════════════════════════════════════════════════════════════ */
import { api } from '../core/api.js';
import { showToast } from '../core/toast.js';
import { state, buildQuery } from '../state.js';
import { getCurrentUser, showLoginModal, hideLoginModal } from './auth.js';

function openShareModal() {
  const modal = document.getElementById('share-modal');
  if (!modal) return;
  document.getElementById('share-options').style.display = '';
  document.getElementById('share-snapshot-form').style.display = 'none';
  document.getElementById('share-result').style.display = 'none';
  modal.style.display = 'flex';
}

function hideShareModal() {
  const modal = document.getElementById('share-modal');
  if (modal) modal.style.display = 'none';
}

async function collectSnapshotPayload() {
  const q = buildQuery();
  const payload = {};
  try { payload.stats = await api(`/api/objects/stats?${q}`); } catch {}
  try { payload.geojson = await api(`/api/objects/geojson?${q}&limit=5000`); } catch {}
  // Границы округов и районов — чтобы снепшот был полноценным (с гео-слоями)
  try { payload.districts_geojson = await api('/api/districts/geojson'); } catch {}
  try { payload.raions_geojson = await api('/api/districts/raions/geojson'); } catch {}

  payload.widgets = [];
  try {
    const raions = await api(`/api/objects/agg/raions?${q}`);
    if (raions.items?.length) {
      payload.widgets.push({
        title: 'Топ районов по нарушениям',
        type: 'bars', col: 'col-6',
        items: raions.items.slice(0, 10).map(r => ({
          label: `${r.name} (${r.district_code})`, value: r.total,
          color: 'var(--status-violation)',
        })),
      });
    }
  } catch {}
  try {
    const bh = await api(`/api/objects/agg/balance-holders?${q}`);
    if (bh.items?.length) {
      payload.widgets.push({
        title: 'Топ балансодержателей',
        type: 'table', col: 'col-6',
        headers: ['Балансодержатель', 'Всего'],
        rows: bh.items.slice(0, 10).map(b => [b.name, b.total]),
      });
    }
  } catch {}
  // Индекс благополучия — сводный коэффициент + субиндексы
  try { payload.wellbeing = await api(`/api/objects/agg/wellbeing-index?${q}`); } catch {}
  // Разбивка по видам нарушений (из stats)
  try {
    if (payload.stats?.by_violation_name) {
      const items = Object.entries(payload.stats.by_violation_name)
        .sort((a, b) => b[1] - a[1]).slice(0, 12)
        .map(([k, v]) => ({ label: k, value: v, color: 'var(--accent)' }));
      if (items.length) payload.widgets.push({
        title: 'Разбивка по нарушениям', type: 'bars', col: 'col-6', items,
      });
    }
  } catch {}
  // Виды объектов (из stats)
  try {
    if (payload.stats?.by_object_kind) {
      const items = Object.entries(payload.stats.by_object_kind)
        .sort((a, b) => b[1] - a[1]).slice(0, 10)
        .map(([k, v]) => ({ label: k.replace('ВК_', ''), value: v, color: '#3a8aff' }));
      if (items.length) payload.widgets.push({
        title: 'Виды объектов', type: 'bars', col: 'col-6', items,
      });
    }
  } catch {}
  // Структурные подразделения (из stats)
  try {
    if (payload.stats?.by_department) {
      const items = Object.entries(payload.stats.by_department)
        .sort((a, b) => b[1] - a[1]).slice(0, 10)
        .map(([k, v]) => ({ label: k, value: v, color: '#f0843a' }));
      if (items.length) payload.widgets.push({
        title: 'Структурные подразделения', type: 'bars', col: 'col-6', items,
      });
    }
  } catch {}

  return payload;
}

function describeFilters() {
  const parts = [];
  if (state.statusFilter.size) parts.push(`статусы: ${state.statusFilter.size}`);
  if (state.districtFilter.size) parts.push(`округа: ${state.districtFilter.size}`);
  if (state.dateFrom || state.dateTo) {
    parts.push(`период: ${state.dateFrom || '…'}—${state.dateTo || '…'}`);
  }
  if (state.onlyOverdue) parts.push('только просроченные');
  if (state.onlyCritical) parts.push('только критические');
  return parts.length ? parts.join(', ') : 'без фильтров (все данные)';
}

async function createSnapshot() {
  const btn = document.getElementById('snapshot-create');
  const title = document.getElementById('snapshot-title').value.trim();
  const expireDays = parseInt(document.getElementById('snapshot-expire').value, 10);

  if (btn) { btn.disabled = true; btn.textContent = 'Собираю данные…'; }
  try {
    const payload = await collectSnapshotPayload();
    const body = {
      title: title || null,
      filters_summary: describeFilters(),
      payload,
      expires_days: expireDays === 0 ? null : expireDays,
    };
    const res = await api('/api/snapshots', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const fullUrl = window.location.origin + res.url;
    showShareResult(fullUrl, 'snapshot', res.expires_at);
  } catch (e) {
    if (e.status === 401) {
      hideShareModal();
      showLoginModal('Для создания снепшота нужно войти');
    } else {
      showToast(e.message || 'Ошибка создания снепшота', 'err');
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Создать ссылку-снепшот'; }
  }
}

function showShareResult(url, type, expiresAt) {
  document.getElementById('share-options').style.display = 'none';
  document.getElementById('share-snapshot-form').style.display = 'none';
  document.getElementById('share-result').style.display = '';

  document.getElementById('share-link-input').value = url;
  const label = document.getElementById('share-result-label');
  const hint = document.getElementById('share-result-hint');

  if (type === 'snapshot') {
    label.textContent = 'Ссылка-снепшот готова:';
    let h = 'Открывается без входа. Данные застыли на текущий момент.';
    if (expiresAt) {
      const d = new Date(expiresAt).toLocaleDateString('ru-RU');
      h += ` Действует до ${d}.`;
    } else {
      h += ' Действует бессрочно.';
    }
    hint.textContent = h;
  } else {
    label.textContent = 'Ссылка на платформу:';
    hint.textContent = 'Живые данные. Получателю нужен аккаунт и вход в систему.';
  }
}

function shareLiveLink() {
  const url = window.location.origin + '/';
  showShareResult(url, 'live', null);
}

export function initShare() {
  document.getElementById('btn-share')?.addEventListener('click', openShareModal);
  document.getElementById('share-close')?.addEventListener('click', hideShareModal);
  document.getElementById('share-modal')?.addEventListener('click', e => {
    if (e.target.id === 'share-modal') hideShareModal();
  });
  document.getElementById('share-opt-snapshot')?.addEventListener('click', () => {
    if (!getCurrentUser()) {
      hideShareModal();
      showLoginModal('Для создания снепшота нужно войти');
      return;
    }
    document.getElementById('share-options').style.display = 'none';
    document.getElementById('share-snapshot-form').style.display = '';
  });
  document.getElementById('share-opt-live')?.addEventListener('click', shareLiveLink);
  document.getElementById('share-back')?.addEventListener('click', () => {
    document.getElementById('share-options').style.display = '';
    document.getElementById('share-snapshot-form').style.display = 'none';
  });
  document.getElementById('snapshot-create')?.addEventListener('click', createSnapshot);
  document.getElementById('share-done')?.addEventListener('click', hideShareModal);
  document.getElementById('share-copy')?.addEventListener('click', () => {
    const input = document.getElementById('share-link-input');
    input.select();
    navigator.clipboard?.writeText(input.value).then(
      () => showToast('Ссылка скопирована', 'success'),
      () => { document.execCommand('copy'); showToast('Ссылка скопирована', 'success'); }
    );
  });
}
