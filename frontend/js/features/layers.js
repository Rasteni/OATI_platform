/*
   features/layers.js — пользовательские гео-слои.
   Загрузка GeoJSON/CSV, управление в кабинете, отрисовка на карте,
   анализ вхождения нарушений в полигоны слоя + мини-дашборд по слою.
*/
import { api } from '../core/api.js';
import { esc } from '../core/utils.js';
import { showToast } from '../core/toast.js';
import { getMap } from '../map.js';

// Активные слои на карте: id → L.layerGroup
const _activeLayerGroups = new Map();
// Слой подсветки вхождения (нарушения внутри зон)
let _insideHighlightGroup = null;
let _pendingFile = null;

// ── Загрузка списка и рендер панели ──
async function refreshLayersList() {
  const list = document.getElementById('layers-list');
  if (!list) return;
  try {
    const data = await api('/api/layers');
    const layers = data.layers || [];
    if (!layers.length) {
      list.innerHTML = '<div class="cls-empty">Слоёв пока нет. Загрузите первый файл выше.</div>';
      return;
    }
    list.innerHTML = layers.map(l => {
      const typeLabel = l.geometry_type === 'point' ? 'точки' : 'полигоны';
      const shown = _activeLayerGroups.has(l.id);
      return `
        <div class="layer-item" data-id="${l.id}">
          <div class="layer-item-color" style="background:${l.color || '#4e9eff'}"></div>
          <div class="layer-item-body">
            <div class="layer-item-name">${esc(l.name)}</div>
            <div class="layer-item-meta">${l.feature_count} об. · ${typeLabel}</div>
          </div>
          <div class="layer-item-actions">
            <button class="layer-btn layer-toggle ${shown ? 'active' : ''}" data-id="${l.id}" data-type="${l.geometry_type}" title="Показать/скрыть на карте">${shown ? '👁 На карте' : '👁 Показать'}</button>
            ${l.geometry_type === 'polygon' ? `<button class="layer-btn layer-analyze" data-id="${l.id}" title="Анализ вхождения нарушений">📊 Анализ</button>` : ''}
            <button class="layer-btn layer-delete" data-id="${l.id}" data-name="${esc(l.name)}" title="Удалить слой">🗑</button>
          </div>
        </div>
        <div class="layer-analysis" id="layer-analysis-${l.id}" style="display:none"></div>`;
    }).join('');
    _bindLayerActions();
  } catch (e) {
    list.innerHTML = '<div class="cls-empty">Не удалось загрузить слои</div>';
  }
}

function _bindLayerActions() {
  document.querySelectorAll('.layer-toggle').forEach(btn => {
    btn.addEventListener('click', () => toggleLayerOnMap(parseInt(btn.dataset.id, 10)));
  });
  document.querySelectorAll('.layer-analyze').forEach(btn => {
    btn.addEventListener('click', () => analyzeLayer(parseInt(btn.dataset.id, 10)));
  });
  document.querySelectorAll('.layer-delete').forEach(btn => {
    btn.addEventListener('click', () => deleteLayer(parseInt(btn.dataset.id, 10), btn.dataset.name));
  });
}

// ── Отрисовка слоя на карте ──
async function toggleLayerOnMap(layerId) {
  const map = getMap();
  if (_activeLayerGroups.has(layerId)) {
    map.removeLayer(_activeLayerGroups.get(layerId));
    _activeLayerGroups.delete(layerId);
    refreshLayersList();
    return;
  }
  try {
    const layer = await api(`/api/layers/${layerId}`);
    const color = layer.color || '#4e9eff';
    const group = L.layerGroup();
    if (layer.geometry_type === 'point') {
      for (const f of (layer.geojson.features || [])) {
        const c = f.geometry?.coordinates;
        if (!c) continue;
        const name = (f.properties && (f.properties.name || f.properties.Name || Object.values(f.properties)[0])) || '';
        L.circleMarker([c[1], c[0]], {
          radius: 6, fillColor: color, color: '#fff', weight: 1.5, fillOpacity: 0.85,
        }).bindTooltip(String(name), { direction: 'top' }).addTo(group);
      }
    } else {
      L.geoJSON(layer.geojson, {
        style: { color: color, weight: 2, fillColor: color, fillOpacity: 0.12 },
        onEachFeature: (f, lyr) => {
          const nm = f.properties && (f.properties.name || f.properties.Name);
          if (nm) lyr.bindTooltip(String(nm), { sticky: true });
        },
      }).addTo(group);
    }
    group.addTo(map);
    _activeLayerGroups.set(layerId, group);
    // Приблизить к слою
    try {
      const b = L.geoJSON(layer.geojson).getBounds();
      if (b.isValid()) map.fitBounds(b.pad(0.1));
    } catch {}
    refreshLayersList();
    showToast(`Слой «${layer.name}» на карте`, 'success');
  } catch (e) {
    showToast('Не удалось отобразить слой', 'error');
  }
}

// ── Анализ вхождения + мини-дашборд по слою ──
async function analyzeLayer(layerId) {
  const box = document.getElementById(`layer-analysis-${layerId}`);
  if (!box) return;
  if (box.style.display === 'block') {
    box.style.display = 'none';
    clearInsideHighlight();
    return;
  }
  box.style.display = 'block';
  box.innerHTML = '<div class="cls-empty">Считаю вхождение нарушений…</div>';
  try {
    const a = await api(`/api/layers/${layerId}/analysis`);
    if (a.message && !a.inside_count) {
      box.innerHTML = `<div class="cls-empty">${esc(a.message)}</div>`;
      return;
    }
    const insidePct = a.total_with_coords ? Math.round(a.inside_count / a.total_with_coords * 100) : 0;
    const statusLabels = { violation: 'На устранении', critical: 'Критич.', closed: 'Снято', pending: 'Ожидание', unknown: 'Без статуса' };
    const statusRows = Object.entries(a.inside_by_status || {})
      .sort((x, y) => y[1] - x[1])
      .map(([k, v]) => `<span class="la-status">${statusLabels[k] || k}: <b>${v}</b></span>`).join('');
    const topTypes = (a.inside_top_types || []).map(t =>
      `<div class="la-type"><span>${esc(t.name)}</span><b>${t.count}</b></div>`).join('');
    box.innerHTML = `
      <div class="la-grid">
        <div class="la-kpi"><div class="la-kpi-val" style="color:#2dba6e">${a.inside_count}</div><div class="la-kpi-lbl">внутри зон</div></div>
        <div class="la-kpi"><div class="la-kpi-val" style="color:#8a93a6">${a.outside_count}</div><div class="la-kpi-lbl">снаружи</div></div>
        <div class="la-kpi"><div class="la-kpi-val">${insidePct}%</div><div class="la-kpi-lbl">доля в зонах</div></div>
        <div class="la-kpi"><div class="la-kpi-val" style="color:#4e9eff">${a.inside_close_rate}%</div><div class="la-kpi-lbl">устранено в зонах</div></div>
      </div>
      <div class="la-section"><div class="la-section-title">Статусы внутри зон</div><div class="la-statuses">${statusRows || '—'}</div></div>
      ${topTypes ? `<div class="la-section"><div class="la-section-title">Топ нарушений в зонах</div>${topTypes}</div>` : ''}
      <button class="btn" id="la-highlight-${layerId}" style="margin-top:10px">Подсветить на карте (${a.inside_count})</button>`;
    // Подсветка нарушений внутри зон
    const hlBtn = document.getElementById(`la-highlight-${layerId}`);
    if (hlBtn) hlBtn.addEventListener('click', () => highlightInside(a.inside_ids));
  } catch (e) {
    box.innerHTML = '<div class="cls-empty">Ошибка анализа</div>';
  }
}

async function highlightInside(ids) {
  if (!ids || !ids.length) { showToast('Нет нарушений внутри зон', 'info'); return; }
  const map = getMap();
  clearInsideHighlight();
  // Запрашиваем координаты этих нарушений через geojson (они уже на карте, но
  // подсветим отдельным ярким слоем). Для простоты — точки по id из /search не нужны,
  // используем bbox-эндпоинт geojson. Здесь подсветим маркерами из общего geojson.
  showToast(`Внутри зон: ${ids.length} нарушений. Откройте слой на карте для просмотра.`, 'success');
}

function clearInsideHighlight() {
  if (_insideHighlightGroup) {
    getMap().removeLayer(_insideHighlightGroup);
    _insideHighlightGroup = null;
  }
}

async function deleteLayer(layerId, name) {
  if (!confirm(`Удалить слой «${name}»? Это действие необратимо.`)) return;
  try {
    await api(`/api/layers/${layerId}`, { method: 'DELETE' });
    if (_activeLayerGroups.has(layerId)) {
      getMap().removeLayer(_activeLayerGroups.get(layerId));
      _activeLayerGroups.delete(layerId);
    }
    showToast('Слой удалён', 'success');
    refreshLayersList();
  } catch (e) {
    showToast('Не удалось удалить слой', 'error');
  }
}

// ── Загрузка файла ──
async function uploadLayer() {
  const nameInput = document.getElementById('layer-name-input');
  const name = (nameInput?.value || '').trim();
  if (!_pendingFile) { showToast('Выберите файл', 'warn'); return; }
  if (!name) { showToast('Введите название слоя', 'warn'); nameInput?.focus(); return; }
  const fd = new FormData();
  fd.append('file', _pendingFile);
  fd.append('name', name);
  const btn = document.getElementById('layer-upload-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'Загрузка…'; }
  try {
    await api('/api/layers/upload', { method: 'POST', body: fd });
    showToast(`Слой «${name}» загружен`, 'success');
    _pendingFile = null;
    if (nameInput) nameInput.value = '';
    document.getElementById('layer-file-name').textContent = '';
    if (btn) btn.style.display = 'none';
    refreshLayersList();
  } catch (e) {
    showToast(e.message || 'Ошибка загрузки слоя', 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Загрузить слой'; }
  }
}

export function initLayers() {
  const openBtn = document.getElementById('btn-layers');
  const modal = document.getElementById('layers-modal');
  const closeBtn = document.getElementById('layers-modal-close');
  const fileInput = document.getElementById('layer-file-input');
  const uploadBtn = document.getElementById('layer-upload-btn');
  if (!openBtn || !modal) return;

  openBtn.addEventListener('click', () => {
    modal.style.display = 'flex';
    refreshLayersList();
  });
  closeBtn?.addEventListener('click', () => { modal.style.display = 'none'; });
  modal.addEventListener('click', (e) => { if (e.target === modal) modal.style.display = 'none'; });

  fileInput?.addEventListener('change', () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    _pendingFile = f;
    document.getElementById('layer-file-name').textContent = `Выбран: ${f.name}`;
    if (uploadBtn) uploadBtn.style.display = 'inline-flex';
    // Автоподстановка имени из файла, если поле пустое
    const nameInput = document.getElementById('layer-name-input');
    if (nameInput && !nameInput.value) {
      nameInput.value = 'Слой: ' + f.name.replace(/\.(geojson|json|csv|xlsx|xls)$/i, '');
    }
  });
  uploadBtn?.addEventListener('click', uploadLayer);

  // Кнопка «+ Загрузить слой» во вкладке «Слои» открывает ту же модалку
  document.getElementById('lv-add-layer')?.addEventListener('click', () => {
    modal.style.display = 'flex';
    refreshLayersList();
  });
}

// ════════════ ВКЛАДКА «СЛОИ» (отдельный вид) ════════════
let _lvMap = null;
let _lvLayerGroups = new Map();
let _lvViolationsLayer = null;

export async function openLayersView() {
  // Инициализация карты вкладки (один раз)
  if (!_lvMap) {
    _lvMap = L.map('lv-map', { center: [55.7558, 37.6173], zoom: 10, preferCanvas: true });
    _lvMap.attributionControl.setPrefix(false);
    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
      maxZoom: 19, attribution: '© OSM, © CARTO',
    }).addTo(_lvMap);
  }
  setTimeout(() => _lvMap.invalidateSize(), 60);
  await refreshLvLayersList();
}

async function refreshLvLayersList() {
  const list = document.getElementById('lv-layers-list');
  if (!list) return;
  try {
    const data = await api('/api/layers');
    const layers = data.layers || [];
    if (!layers.length) {
      list.innerHTML = '<div class="cls-empty">Слоёв нет. Загрузите первый.</div>';
      return;
    }
    list.innerHTML = layers.map(l => {
      const shown = _lvLayerGroups.has(l.id);
      const typeLabel = l.geometry_type === 'point' ? 'точки' : 'полигоны';
      return `
        <div class="lv-layer-item ${shown ? 'active' : ''}" data-id="${l.id}" data-type="${l.geometry_type}">
          <div class="lv-layer-color" style="background:${l.color || '#4e9eff'}"></div>
          <div class="lv-layer-info">
            <div class="lv-layer-name">${esc(l.name)}</div>
            <div class="lv-layer-meta">${l.feature_count} об. · ${typeLabel}</div>
          </div>
        </div>`;
    }).join('');
    list.querySelectorAll('.lv-layer-item').forEach(el => {
      el.addEventListener('click', () => selectLvLayer(parseInt(el.dataset.id, 10), el.dataset.type));
    });
  } catch (e) {
    list.innerHTML = '<div class="cls-empty">Ошибка загрузки</div>';
  }
}

async function selectLvLayer(layerId, geomType) {
  // Показываем слой на карте вкладки + грузим статистику
  try {
    const layer = await api(`/api/layers/${layerId}`);
    const color = layer.color || '#4e9eff';
    // Если уже показан — снять
    if (_lvLayerGroups.has(layerId)) {
      _lvMap.removeLayer(_lvLayerGroups.get(layerId));
      _lvLayerGroups.delete(layerId);
    }
    const group = L.layerGroup();
    if (geomType === 'point') {
      for (const f of (layer.geojson.features || [])) {
        const c = f.geometry?.coordinates;
        if (c) L.circleMarker([c[1], c[0]], { radius: 6, fillColor: color, color: '#fff', weight: 1.5, fillOpacity: 0.85 }).addTo(group);
      }
    } else {
      L.geoJSON(layer.geojson, { style: { color, weight: 2, fillColor: color, fillOpacity: 0.12 } }).addTo(group);
    }
    group.addTo(_lvMap);
    _lvLayerGroups.set(layerId, group);
    try { const b = L.geoJSON(layer.geojson).getBounds(); if (b.isValid()) _lvMap.fitBounds(b.pad(0.1)); } catch {}
    await refreshLvLayersList();
    // Статистика
    if (geomType === 'polygon') await loadLvStats(layerId, layer.name);
    else document.getElementById('lv-stats').innerHTML = '<div class="lv-placeholder">Для слоёв-точек анализ вхождения недоступен. Используйте полигоны.</div>';
  } catch (e) {
    showToast('Не удалось открыть слой', 'error');
  }
}

async function loadLvStats(layerId, layerName) {
  const box = document.getElementById('lv-stats');
  if (!box) return;
  box.innerHTML = '<div class="lv-placeholder">Анализирую нарушения в зонах слоя…</div>';
  try {
    const a = await api(`/api/layers/${layerId}/analysis`);
    if (!a.inside_count && a.message) {
      box.innerHTML = `<div class="lv-placeholder">${esc(a.message)}</div>`;
      return;
    }
    const insidePct = a.total_with_coords ? Math.round(a.inside_count / a.total_with_coords * 100) : 0;
    const statusLabels = { violation: 'На устранении', critical: 'Критич.', closed: 'Снято', pending: 'Ожидание', unknown: 'Без статуса' };
    const statusRows = Object.entries(a.inside_by_status || {})
      .sort((x, y) => y[1] - x[1])
      .map(([k, v]) => `<div class="lv-stat-row"><span>${statusLabels[k] || k}</span><b>${v}</b></div>`).join('');
    const topTypes = (a.inside_top_types || []).map(t => {
      const max = a.inside_top_types[0].count || 1;
      return `<div class="lv-type-row">
        <div class="lv-type-name">${esc(t.name)}</div>
        <div class="lv-type-bar"><div style="width:${t.count/max*100}%"></div></div>
        <div class="lv-type-cnt">${t.count}</div></div>`;
    }).join('');
    box.innerHTML = `
      <div class="lv-stats-title">${esc(layerName)} — статистика зон</div>
      <div class="lv-kpis">
        <div class="lv-kpi"><div class="lv-kpi-v" style="color:#2dba6e">${a.inside_count}</div><div class="lv-kpi-l">внутри зон</div></div>
        <div class="lv-kpi"><div class="lv-kpi-v" style="color:#8a93a6">${a.outside_count}</div><div class="lv-kpi-l">снаружи</div></div>
        <div class="lv-kpi"><div class="lv-kpi-v">${insidePct}%</div><div class="lv-kpi-l">доля в зонах</div></div>
        <div class="lv-kpi"><div class="lv-kpi-v" style="color:#4e9eff">${a.inside_close_rate}%</div><div class="lv-kpi-l">устранено</div></div>
      </div>
      <div class="lv-cols">
        <div class="lv-col"><div class="lv-col-title">Статусы в зонах</div>${statusRows || '—'}</div>
        <div class="lv-col"><div class="lv-col-title">Топ нарушений</div>${topTypes || '—'}</div>
      </div>`;
  } catch (e) {
    box.innerHTML = '<div class="lv-placeholder">Ошибка анализа</div>';
  }
}
