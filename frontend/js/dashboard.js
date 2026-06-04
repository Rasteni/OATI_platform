/* ═══════════════════════════════════════════════════════════════
   dashboard.js — фильтры (сайдбар, мультиселекты, чекбоксы режимов),
   дашборд-виджеты, графики (donut/hbar/timeline/heatmap), миникарта,
   импорт файлов, и оркестрация перезагрузки данных.

   Перенесено из app.js. Вызывает функции карты через import из map.js.
   ═══════════════════════════════════════════════════════════════ */
import { esc, shortify, formatDate, formatDateTime } from './core/utils.js';
import { api } from './core/api.js';
import { showToast, showLoading } from './core/toast.js';
import { state, districts, raionsCache, buildQuery } from './state.js';
import { NORM_STATUS_ORDER, NORM_STATUS_LABELS, NORM_STATUS_COLORS } from './core/const.js';
import {
  renderMap, applyBaseLayer, loadDistrictsLayer, loadRaionsLayer,
  toggleRaion, toggleRaionsLayer, toggleDistrict, refreshDistrictsStyle,
  showLegend, getViewportBbox, invalidateMapSize, colorScale, heatClass,
} from './map.js';
import { scaleColor, legendGradient } from './palette.js';

/* ════════════════ ФИЛЬТРЫ UI ════════════════ */
function renderStatusFilters(byStatus) {
  const container = document.getElementById('status-filters');
  container.innerHTML = '';
  for (const key of NORM_STATUS_ORDER) {
    const cnt = byStatus[key] || 0;
    if (!cnt && !state.statusFilter.has(key)) continue;
    const pill = document.createElement('div');
    pill.className = 'status-pill' + (state.statusFilter.has(key) ? '' : ' off');
    pill.innerHTML = `<span class="label"><span class="dot" style="background:${NORM_STATUS_COLORS[key]}"></span>${NORM_STATUS_LABELS[key]}</span><span class="num">${cnt}</span>`;
    pill.addEventListener('click', () => {
      if (state.statusFilter.has(key)) state.statusFilter.delete(key);
      else state.statusFilter.add(key);
      scheduleReload();
    });
    container.appendChild(pill);
  }
  document.getElementById('status-count').textContent = state.statusFilter.size;
}

function renderDistrictFilters(byDistrict) {
  const container = document.getElementById('district-filters');
  container.innerHTML = '';
  const cnts = {}; for (const d of (byDistrict || [])) cnts[d.id] = d.count;
  document.getElementById('districts-reset').style.display = state.districtFilter.size > 0 ? '' : 'none';
  for (const d of districts) {
    const pill = document.createElement('div');
    const active = state.districtFilter.has(d.id);
    pill.className = 'district-pill' + (active ? ' solo' : '');
    pill.innerHTML = `<span class="label"><span class="code">${d.code}</span>${d.name}</span><span class="num">${cnts[d.id] || 0}</span>`;
    pill.addEventListener('click', () => toggleDistrict(d.id));
    container.appendChild(pill);
  }
}

/* ════════════════ MULTI-SELECT ════════════════ */
function initMultiSelects() {
  document.querySelectorAll('.multi-select').forEach(ms => {
    const filterKey = ms.dataset.filter;
    const toggle = ms.querySelector('.ms-toggle');
    const dropdown = ms.querySelector('.ms-dropdown');
    const search = ms.querySelector('.ms-search');
    const optionsEl = ms.querySelector('.ms-options');
    const labelEl = ms.querySelector('.ms-label');
    const clearBtn = ms.querySelector('.ms-clear');

    toggle.addEventListener('click', e => {
      e.stopPropagation();
      const isOpen = dropdown.style.display !== 'none';
      // закрываем все остальные
      document.querySelectorAll('.ms-dropdown').forEach(d => d.style.display = 'none');
      if (!isOpen) {
        dropdown.style.display = '';
        search.focus();
        renderOptions(ms, filterKey, '');
      }
    });

    search.addEventListener('input', e => renderOptions(ms, filterKey, e.target.value));

    clearBtn.addEventListener('click', e => {
      e.stopPropagation();
      state.multiFilters[filterKey].clear();
      updateMultiLabel(ms, filterKey);
      renderOptions(ms, filterKey, search.value);
      scheduleReload();
    });
  });

  // Закрытие при клике вне — но НЕ при panning карты или хождению по ней
  document.addEventListener('click', e => {
    // Игнорируем клики которые произошли внутри Leaflet карты или её контролов
    if (e.target.closest('.leaflet-container') ||
        e.target.closest('.leaflet-control') ||
        e.target.closest('.violation-drawer') ||
        e.target.closest('.minimap-svg')) {
      return;
    }
    if (!e.target.closest('.multi-select')) {
      document.querySelectorAll('.ms-dropdown').forEach(d => d.style.display = 'none');
    }
  }, true); // capture phase чтобы поймать раньше Leaflet
}

function renderOptions(ms, filterKey, search) {
  const optionsEl = ms.querySelector('.ms-options');
  optionsEl.innerHTML = '';
  if (!state.filterValues) {
    optionsEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:11px">Загрузка…</div>';
    return;
  }
  const values = state.filterValues[filterKey] || [];
  const q = (search || '').toLowerCase().trim();
  const filtered = q ? values.filter(v => v.value.toLowerCase().includes(q)) : values;
  const selected = state.multiFilters[filterKey];

  if (!filtered.length) {
    optionsEl.innerHTML = '<div style="padding:12px;color:var(--text-muted);font-size:11px">Ничего не найдено</div>';
    return;
  }

  for (const opt of filtered.slice(0, 200)) {
    const row = document.createElement('div');
    const isSel = selected.has(opt.value);
    row.className = 'ms-option' + (isSel ? ' selected' : '');
    row.innerHTML = `<span class="ms-check"></span><span class="ms-text" title="${esc(opt.value)}">${esc(opt.value)}</span><span class="ms-count">${opt.count}</span>`;
    row.addEventListener('click', () => {
      if (selected.has(opt.value)) selected.delete(opt.value);
      else selected.add(opt.value);
      row.classList.toggle('selected');
      updateMultiLabel(ms, filterKey);
      scheduleReload();
    });
    optionsEl.appendChild(row);
  }
  if (filtered.length > 200) {
    const more = document.createElement('div');
    more.style.cssText = 'padding:6px 12px;font-size:10px;color:var(--text-muted);text-align:center';
    more.textContent = `…и ещё ${filtered.length - 200} (уточните поиск)`;
    optionsEl.appendChild(more);
  }
}

function updateMultiLabel(ms, filterKey) {
  const toggle = ms.querySelector('.ms-toggle');
  const label = ms.querySelector('.ms-label');
  const sel = state.multiFilters[filterKey];
  const defaults = {
    violation_names: 'Все виды', object_kinds: 'Все объекты',
    departments: 'Все подразделения', responsibles: 'Все ответственные',
    balance_holders: 'Все балансодержатели', contractors: 'Все подрядчики',
  };
  if (sel.size === 0) {
    label.textContent = defaults[filterKey];
    toggle.classList.remove('has-selection');
  } else if (sel.size === 1) {
    label.textContent = [...sel][0];
    toggle.classList.add('has-selection');
  } else {
    label.textContent = `Выбрано: ${sel.size}`;
    toggle.classList.add('has-selection');
  }
}

/* ════════════════ DATE / OVERDUE / CRITICAL ════════════════ */
document.getElementById('date-from').addEventListener('change', e => {
  state.dateFrom = e.target.value || null; scheduleReload();
});
document.getElementById('date-to').addEventListener('change', e => {
  state.dateTo = e.target.value || null; scheduleReload();
});
document.querySelectorAll('[data-quick]').forEach(btn => {
  btn.addEventListener('click', () => {
    const days = +btn.dataset.quick;
    if (days === 0) {
      state.dateFrom = null; state.dateTo = null;
      document.getElementById('date-from').value = '';
      document.getElementById('date-to').value = '';
    } else {
      const to = new Date(); const from = new Date(Date.now() - days * 86400000);
      state.dateFrom = from.toISOString().slice(0, 10);
      state.dateTo = to.toISOString().slice(0, 10);
      document.getElementById('date-from').value = state.dateFrom;
      document.getElementById('date-to').value = state.dateTo;
    }
    scheduleReload();
  });
});
document.getElementById('only-overdue').addEventListener('change', e => {
  state.onlyOverdue = e.target.checked; scheduleReload();
});
document.getElementById('only-critical').addEventListener('change', e => {
  state.onlyCritical = e.target.checked; scheduleReload();
});
document.getElementById('districts-reset').addEventListener('click', () => {
  state.districtFilter.clear(); refreshDistrictsStyle(); scheduleReload();
});

/* ════════════════ РЕЖИМ КАРТЫ ════════════════ */
function refreshModeChecks() {
  // Синхронизирует UI с state.modes
  document.querySelectorAll('#map-mode .check-row').forEach(row => {
    const mode = row.dataset.mode;
    const cb = row.querySelector('input[type="checkbox"]');
    const active = state.modes.has(mode);
    if (cb) cb.checked = active;
    row.classList.toggle('active', active);
  });
  // Показываем доп. параметры для выбранных режимов
  document.getElementById('choropleth-options').style.display =
    state.modes.has('choropleth') ? '' : 'none';
  document.getElementById('h3-options').style.display =
    (state.modes.has('h3') || state.modes.has('hotspots')) ? '' : 'none';
}

document.querySelectorAll('#map-mode .check-row').forEach(row => {
  row.addEventListener('click', (e) => {
    // Чтобы клик по самому label не вызывал двойной toggle через input
    if (e.target.tagName === 'INPUT') return;
    e.preventDefault();
    const mode = row.dataset.mode;
    if (state.modes.has(mode)) state.modes.delete(mode);
    else state.modes.add(mode);
    refreshModeChecks();
    renderMap();
  });
  // Чекбокс отдельно — слушаем change для согласованности
  const cb = row.querySelector('input[type="checkbox"]');
  if (cb) {
    cb.addEventListener('change', (e) => {
      e.stopPropagation();
      const mode = row.dataset.mode;
      if (cb.checked) state.modes.add(mode);
      else state.modes.delete(mode);
      refreshModeChecks();
      renderMap();
    });
  }
});

document.getElementById('map-modes-reset').addEventListener('click', () => {
  state.modes.clear();
  state.modes.add('points');
  refreshModeChecks();
  renderMap();
});

document.getElementById('choropleth-metric').addEventListener('change', e => {
  state.choroplethMetric = e.target.value;
  if (state.modes.has('choropleth')) renderMap();
});
document.getElementById('h3-level').addEventListener('change', e => {
  state.h3Level = e.target.value;
  if (state.modes.has('h3') || state.modes.has('hotspots')) renderMap();
});
document.getElementById('show-raions').addEventListener('change', e => {
  state.showRaions = e.target.checked;
  toggleRaionsLayer(state.showRaions);
});
document.getElementById('link-dashboard').addEventListener('change', e => {
  state.linkDashboard = e.target.checked;
  scheduleReload();
});

/* ════════════════ ПОДЛОЖКИ ════════════════ */
// Инициализация селектора подложек перенесена в map.js — он имеет доступ
// к приватным BASE_LAYERS и currentLayerKey. Здесь ничего делать не нужно.

/* ════════════════ ИМПОРТ ════════════════ */
const fileInput = document.getElementById('file-input');
const dropzone = document.getElementById('dropzone');
fileInput.addEventListener('change', e => { if (e.target.files[0]) handleFile(e.target.files[0]); });
dropzone.addEventListener('dragover', e => { e.preventDefault(); dropzone.classList.add('drag'); });
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('drag'));
dropzone.addEventListener('drop', e => {
  e.preventDefault(); dropzone.classList.remove('drag');
  if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0]);
});

async function handleFile(file) {
  const fd = new FormData();
  fd.append('file', file);
  const replace = document.getElementById('replace-mode').checked;
  showLoading(true);
  showToast('Импорт может занять до минуты на больших файлах…');
  try {
    const res = await api(`/api/import/file?replace=${replace}`, { method: 'POST', body: fd });
    // Если часть строк без GPS — показать warning а не success
    const toastType = (res.no_gps_count > 0) ? 'warn' : 'success';
    showToast(res.message, toastType);
    if (res.no_gps_count > 0) {
      // Дополнительно подсказка как открыть детали
      setTimeout(() => {
        showToast(`💡 Откройте «Качество данных» — увидите полноту полей`, 'info');
      }, 3500);
    }
    await reloadEverything();
  } catch (e) {
    showToast(e.message, 'err');
  } finally { showLoading(false); }
}

document.getElementById('btn-demo').addEventListener('click', async () => {
  const replace = document.getElementById('replace-mode').checked;
  showLoading(true);
  try {
    const res = await api(`/api/import/demo?count=500&replace=${replace}`, { method: 'POST' });
    showToast(res.message, 'success');
    await reloadEverything();
  } catch (e) { showToast(e.message, 'err'); }
  finally { showLoading(false); }
});

document.getElementById('btn-clear').addEventListener('click', async () => {
  if (!confirm('Удалить все нарушения из БД?')) return;
  try {
    await api('/api/objects/', { method: 'DELETE' });
    state.districtFilter.clear();
    for (const k of Object.keys(state.multiFilters)) state.multiFilters[k].clear();
    document.querySelectorAll('.multi-select').forEach(ms => updateMultiLabel(ms, ms.dataset.filter));
    await reloadEverything();
    showToast('БД очищена', 'success');
  } catch (e) { showToast(e.message, 'err'); }
});

document.getElementById('btn-export').addEventListener('click', () => {
  window.open('/api/objects/export?' + buildQuery(), '_blank');
});
document.getElementById('btn-export-dashboard').addEventListener('click', () => {
  window.open('/api/objects/export-dashboard', '_blank');
});
document.getElementById('btn-export-pdf')?.addEventListener('click', () => {
  window.open('/api/objects/export-pdf', '_blank');
});

// Диагностика — открывает /api/objects/health в новой вкладке
document.getElementById('btn-diagnose')?.addEventListener('click', () => {
  window.open('/api/objects/health', '_blank');
});

// Модалка «Качество данных»
const dqModal = document.getElementById('data-quality-modal');
document.getElementById('btn-data-quality')?.addEventListener('click', async () => {
  if (!dqModal) return;
  dqModal.style.display = 'flex';
  const body = document.getElementById('dq-body');
  const subtitle = document.getElementById('dq-subtitle');
  body.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text-faint)">Загрузка…</div>';
  try {
    const data = await api('/api/objects/agg/data-quality');
    if (!data || !data.total) {
      body.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text-faint)">Нет данных в БД. Загрузите выгрузку.</div>';
      return;
    }
    if (subtitle) subtitle.textContent = `Всего записей: ${data.total.toLocaleString('ru')} · полнота ключевых полей`;
    body.innerHTML = '';
    data.fields.forEach(f => {
      const row = document.createElement('div');
      row.className = 'dq-row';
      const level = f.pct >= 90 ? 'ok' : f.pct >= 70 ? 'warn' : 'err';
      row.innerHTML = `
        <div class="dq-label">${esc(f.field)}</div>
        <div class="dq-bar-wrap">
          <div class="dq-bar dq-bar-${level}" style="width:${f.pct}%"></div>
        </div>
        <div class="dq-pct dq-pct-${level}">${f.pct}%</div>
        <div class="dq-count">${f.filled.toLocaleString('ru')} / ${data.total.toLocaleString('ru')}</div>
      `;
      body.appendChild(row);
    });

    // Хинт внизу
    const hint = document.createElement('div');
    hint.className = 'dq-hint';
    hint.innerHTML = `
      <div class="dq-hint-title">Что значит "%":</div>
      <ul>
        <li><b>≥ 90%</b> — данные надёжные, дашборды показывают точную картину</li>
        <li><b>70–90%</b> — есть пропуски, виджеты по этому полю могут занижать числа</li>
        <li><b>&lt; 70%</b> — критично, виджеты по этому полю показывают только часть реальности</li>
      </ul>
      <div class="dq-hint-note">Если «Координаты» &lt; 100% — часть записей пропущена при импорте: они не появятся на карте и не учтены ни в одном дашборде.</div>
    `;
    body.appendChild(hint);
  } catch (e) {
    body.innerHTML = `<div style="padding:40px;text-align:center;color:var(--status-violation)">Ошибка: ${esc(e.message)}</div>`;
  }
});
document.getElementById('dq-close')?.addEventListener('click', () => {
  if (dqModal) dqModal.style.display = 'none';
});
dqModal?.addEventListener('click', e => {
  if (e.target === dqModal) dqModal.style.display = 'none';
});

// Пересчёт геопривязки нарушений к округам/районам
document.getElementById('btn-recompute-geo')?.addEventListener('click', async (e) => {
  const btn = e.target;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = '⏳ пересчитываю...';
  try {
    const res = await fetch('/api/objects/recompute-geo', { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    showToast(
      `✓ Привязано к округам: ${data.districts_assigned || 0}, к районам: ${data.raions_assigned || 0}`,
      'ok'
    );
    // Перезагрузить дашборд
    setTimeout(() => renderDashboard(), 500);
  } catch (e) {
    showToast('Ошибка пересчёта: ' + e.message, 'err');
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
});

/* ════════════════ ИНТЕГРАЦИЯ С DATA.MOS.RU ════════════════ */
(async function initMosDatasets() {
  try {
    const list = await api('/api/import/mos/datasets');
    const sel = document.getElementById('mos-dataset-select');
    const desc = document.getElementById('mos-dataset-desc');
    for (const ds of list) {
      const opt = document.createElement('option');
      opt.value = ds.id;
      opt.textContent = `${ds.name} (id: ${ds.id})`;
      opt.dataset.description = ds.description || '';
      sel.appendChild(opt);
    }
    sel.addEventListener('change', e => {
      const opt = e.target.selectedOptions[0];
      desc.textContent = opt ? (opt.dataset.description || '') : '';
    });
  } catch (e) { /* silent — backend может не иметь mos.ru эндпоинтов */ }
})();

document.getElementById('btn-mos-load').addEventListener('click', async () => {
  const datasetId = document.getElementById('mos-dataset-select').value;
  if (!datasetId) {
    showToast('Выберите датасет', 'err');
    return;
  }
  const limit = +document.getElementById('mos-limit').value || 500;
  const apiKey = document.getElementById('mos-api-key').value.trim();
  const replace = document.getElementById('replace-mode').checked;

  const params = new URLSearchParams({
    dataset_id: datasetId,
    limit: limit,
    replace: replace,
  });
  if (apiKey) params.set('api_key', apiKey);

  showLoading(true);
  showToast(`Загружаю с data.mos.ru, до ${limit} записей (может занять до 60 секунд)…`);
  try {
    const res = await api('/api/import/mos?' + params, { method: 'POST' });
    showToast(res.message, 'success');
    await reloadFilterValues();
    await reloadEverything();
  } catch (e) {
    showToast('Ошибка: ' + e.message, 'err');
  } finally {
    showLoading(false);
  }
});

/* ════════════════ ТАБЫ ════════════════ */
// (Переключение вкладок вынесено в main.js — единый обработчик, чтобы не дублировать)

// Текущий режим timeline (хранится между перерисовками)
let _timelineBucket = 'month';
let _timelineSplit = 'status';  // 'status' (активные/снято) | 'presence' (с нар./без)

async function _redrawTimeline() {
  try {
    const ts = await api(`/api/objects/timeseries?bucket=${_timelineBucket}`);
    const mode = document.querySelector('.wtab.active[data-tl]')?.dataset.tl || 'stacked';

    // Горизонтальный скролл: при дневной гранулярности баров может быть много.
    // Расширяем canvas по ширине (≥34px на бар), контейнер с overflow-x даёт ползунок.
    const canvas = document.getElementById('chart-timeline');
    const scroll = document.getElementById('timeline-scroll');
    if (canvas && scroll) {
      const n = (ts.data || []).length;
      const minPerBar = _timelineBucket === 'day' ? 34 : (_timelineBucket === 'week' ? 26 : 60);
      const needW = n * minPerBar;
      const availW = scroll.clientWidth || 800;
      if (needW > availW) {
        canvas.style.width = needW + 'px';
        scroll.classList.add('timeline-scrollable');
      } else {
        canvas.style.width = '100%';
        scroll.classList.remove('timeline-scrollable');
      }
    }

    drawTimeline('chart-timeline', ts.data, mode, _timelineSplit);

    const title = document.getElementById('timeline-title');
    const sub = document.getElementById('timeline-subtitle');
    if (title) {
      title.textContent = _timelineBucket === 'day'
        ? 'Динамика проверок по дням'
        : _timelineBucket === 'week'
          ? 'Динамика проверок по неделям'
          : 'Динамика проверок по месяцам';
    }
    if (sub) {
      sub.textContent = _timelineSplit === 'presence'
        ? 'Разбивка: с нарушением / без нарушения'
        : 'Разбивка: активные / снято с контроля';
    }
  } catch (e) { /* silent */ }
}

// Timeline режим (Стек / Итого)
document.querySelectorAll('.wtab[data-tl]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.wtab[data-tl]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    _redrawTimeline();
  });
});

// Timeline бакет (Дни / Недели / Месяцы)
document.querySelectorAll('.wtab[data-bucket]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.wtab[data-bucket]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    _timelineBucket = btn.dataset.bucket;
    _redrawTimeline();
  });
});

// Timeline разбивка (статус / наличие нарушения)
document.querySelectorAll('.wtab[data-split]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.wtab[data-split]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    _timelineSplit = btn.dataset.split;
    _redrawTimeline();
  });
});

// Закрытие модалки проблемной точки (п.2): крестик + клик по фону
document.getElementById('cluster-modal-close')?.addEventListener('click', closeClusterModal);
document.getElementById('cluster-modal')?.addEventListener('click', (e) => {
  if (e.target.id === 'cluster-modal') closeClusterModal();
});

// Переключатель типа диаграммы статусов: кольцо ↔ столбцы (Блок 6)
document.querySelectorAll('#status-chart-toggle button[data-chart]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#status-chart-toggle button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    _statusChartType = btn.dataset.chart;
    renderStatusChart();
  });
});

/* ════════════════ DASHBOARD ════════════════ */

// Безопасный вызов: каждый виджет в своём try-catch.
// Один сломанный виджет НЕ должен валить весь дашборд.
function safe(name, fn) {
  try {
    const result = fn();
    if (result && typeof result.catch === 'function') {
      // Promise — асинхронный handler ошибки
      result.catch(err => {
        console.error(`[widget "${name}"] ${err.message}`, err);
      });
    }
    return result;
  } catch (err) {
    console.error(`[widget "${name}"] ${err.message}`, err);
    return null;
  }
}

async function renderDashboard() {
  // Грузим базовый stats — это критично, без него нет данных вообще
  let stats;
  try {
    stats = await api('/api/objects/stats?' + buildQuery());
  } catch (e) {
    console.error('[dashboard] не удалось загрузить stats:', e);
    showToast('Не удалось загрузить статистику. Проверьте /api/objects/health', 'err');
    return;
  }

  const total = stats.total || 0;
  const active = (stats.by_status || {}).violation || 0;
  const critical = (stats.by_status || {}).critical || 0;
  const overdue = stats.overdue_count || 0;
  const closed = (stats.by_status || {}).closed || 0;

  // ── KPI плитки (синхронные, простые) ──
  safe('kpi-total', () => {
    const el = document.getElementById('dash-total');
    if (el) el.textContent = total.toLocaleString('ru');
    const sub = document.getElementById('dash-total-sub');
    if (sub) sub.textContent = total ? 'данных в системе' : 'загрузка…';
  });
  safe('kpi-active', () => {
    const el = document.getElementById('dash-active');
    if (el) el.textContent = active.toLocaleString('ru');
    const pct = document.getElementById('dash-active-pct');
    if (pct) pct.textContent = total ? `${((active / total) * 100).toFixed(1)}% от общего` : '— от общего';
    setBar('kpi-prog-active', total ? (active/total)*100 : 0);
  });
  safe('kpi-critical', () => {
    const el = document.getElementById('dash-critical');
    if (el) el.textContent = critical.toLocaleString('ru');
    const pct = document.getElementById('dash-critical-pct');
    if (pct) pct.textContent = total ? `${((critical / total) * 100).toFixed(1)}% от общего` : '— от общего';
    setBar('kpi-prog-critical', total ? (critical/total)*100 : 0);
  });
  safe('kpi-overdue', () => {
    const el = document.getElementById('dash-overdue');
    if (el) el.textContent = overdue.toLocaleString('ru');
    const pct = document.getElementById('dash-overdue-pct');
    if (pct) pct.textContent = (active+critical) ? `из ${(active+critical).toLocaleString('ru')} активных` : '— активных';
    setBar('kpi-prog-overdue', (active+critical) ? (overdue/(active+critical))*100 : 0);
  });
  safe('kpi-closed', () => {
    const el = document.getElementById('dash-closed');
    if (el) el.textContent = closed.toLocaleString('ru');
    const pct = document.getElementById('dash-closed-pct');
    if (pct) pct.textContent = total ? `${((closed / total) * 100).toFixed(1)}% от общего` : '— от общего';
    setBar('kpi-prog-closed', total ? (closed/total)*100 : 0);
  });

  // ── Простые виджеты на тех же данных ──
  safe('resolution-funnel', () => renderResolutionFunnel(stats.by_status || {}, total));
  safe('district-breakdown', () => renderDistrictBreakdown(stats.by_district || {}));

  // Комбо «Эффективность устранения»: кольцо + bullet по округам + тренд (п.6)
  safe('wellbeing-index', () => renderWellbeingIndex());

  // Виджеты переведены с canvas на HTML-списки (renderScrollList):
  // полный текст с переносом, бар в цвете палитры, значение и процент.
  // Решает обрезку длинных названий и пустое место на canvas (п.7).
  safe('chart-violation-names', () => renderScrollList('chart-violation-names',
    Object.entries(stats.by_violation_name || {})
      .map(([k, v]) => ({ name: k, total: v }))
      .sort((a, b) => b.total - a.total),
    { valueKey: 'total', nameKey: 'name', showPct: true }));

  safe('chart-departments', () => renderScrollList('chart-departments',
    Object.entries(stats.by_department || {})
      .map(([k, v]) => ({ name: k, total: v }))
      .sort((a, b) => b.total - a.total),
    { valueKey: 'total', nameKey: 'name', showPct: true }));

  safe('chart-object-kinds', () => renderScrollList('chart-object-kinds',
    Object.entries(stats.by_object_kind || {})
      .map(([k, v]) => ({ name: k.replace('ВК_', ''), total: v }))
      .sort((a, b) => b.total - a.total),
    { valueKey: 'total', nameKey: 'name', showPct: true }));

  // ── Асинхронные виджеты (каждый сам обрабатывает свой fetch) ──
  safe('velocity-widget', () => renderVelocityWidget());
  safe('peak-hours', () => renderPeakHours());
  safe('raion-leaderboard', () => renderRaionLeaderboard());
  safe('classification-by-district', () => renderClassificationByDistrict(stats.cross_by_district_type || {}, stats.by_district || []));
  safe('classification-kind-by-district', () => renderClassificationKindByDistrict(stats.cross_by_district_kind || {}, stats.by_district || []));
  // (виджет «Устранимые vs Неустранимые · сводно» удалён — п.9)
  safe('minimap', () => renderMinimap());
  safe('period-compare', () => renderPeriodCompare());
  safe('activity-widgets', () => renderActivityWidgets());
  safe('rich-aggregates', () => renderRichAggregates());
  safe('index-models', () => renderIndexModels());

  // Timeline — отдельным запросом, текущий бакет (месяцы/недели)
  safe('timeline', async () => {
    const ts = await api(`/api/objects/timeseries?bucket=${_timelineBucket}`);
    const tlMode = document.querySelector('.wtab.active[data-tl]')?.dataset.tl || 'stacked';
    drawTimeline('chart-timeline', ts.data, tlMode);
    const title = document.getElementById('timeline-title');
    if (title) {
      title.textContent = _timelineBucket === 'week'
        ? 'Динамика проверок по неделям'
        : 'Динамика проверок по месяцам';
    }
  });
}

function setBar(id, pct) {
  const el = document.getElementById(id);
  if (el) el.style.width = Math.min(100, Math.max(0, pct)) + '%';
}

/* ════════════════ МИНИ-КАРТА МОСКВЫ В ДАШБОРДЕ ════════════════ */

// Текущий режим — сохраняется между перерисовками
let _minimapMode = 'districts';
let _minimapSelectedId = null;

async function renderMinimap() {
  const svg = document.getElementById('minimap-svg');
  if (!svg) return;

  // Шкала-легенда под картой — в цвете текущей палитры (фиолетовая → от
  // светло-фиолетового к тёмному, как сама карта).
  const legendEl = document.querySelector('.minimap-legend-gradient');
  if (legendEl) legendEl.style.background = legendGradient();

  const q = buildQuery();

  // Универсальный fallback — грузит контуры округов или районов без агрегатов
  async function tryFallback(reason) {
    console.warn(`Minimap: ${reason}, использую fallback по /api/districts/...`);
    try {
      const fallbackUrl = _minimapMode === 'districts'
        ? '/api/districts/geojson'
        : '/api/districts/raions/geojson';
      const fb = await api(fallbackUrl);
      if (fb && fb.features && fb.features.length > 0) {
        const features = fb.features.map(f => ({
          type: 'Feature',
          geometry: f.geometry,
          properties: {
            id: f.properties.id,
            code: f.properties.code,
            name: f.properties.name,
            full_name: f.properties.full_name,
            total: f.properties.count || 0,
            active: 0,
          },
        }));
        drawMinimapSVG(svg, { type: 'FeatureCollection', level: _minimapMode, features });
        return true;
      }
    } catch (e2) {
      console.warn('Minimap fallback failed:', e2);
    }
    return false;
  }

  let data;
  try {
    data = await api(`/api/objects/agg/minimap?level=${_minimapMode}&` + q);
  } catch (e) {
    console.warn('Minimap primary endpoint error:', e);
    // Endpoint упал — пробуем fallback (показать контуры без данных)
    if (await tryFallback('primary endpoint failed: ' + e.message)) return;
    svg.innerHTML = `<text x="50%" y="50%" text-anchor="middle" fill="#ef4444" font-family="JetBrains Mono" font-size="11">ошибка загрузки</text>`;
    return;
  }

  if (!data || !data.features || data.features.length === 0) {
    // Endpoint вернул пусто — пробуем fallback
    if (await tryFallback('empty features in response')) return;
    svg.innerHTML = '<text x="50%" y="50%" text-anchor="middle" fill="#4a5268" font-family="JetBrains Mono" font-size="11">нет данных</text>';
    return;
  }

  drawMinimapSVG(svg, data);
}

function drawMinimapSVG(svg, geo) {
  const features = geo.features || [];
  if (!features.length) {
    svg.innerHTML = '<text x="50%" y="50%" text-anchor="middle" fill="#4a5268" font-family="monospace" font-size="11">нет данных</text>';
    return;
  }

  // Вычисляем bbox по всем полигонам
  let minLon = Infinity, minLat = Infinity;
  let maxLon = -Infinity, maxLat = -Infinity;
  for (const f of features) {
    for (const ring of f.geometry.coordinates) {
      for (const [lon, lat] of ring) {
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      }
    }
  }

  // SVG viewBox 1000 x 700 (примерно соотношение Москвы)
  const VW = 1000, VH = 700;
  const padding = 12;
  const sx = (VW - 2 * padding) / (maxLon - minLon);
  const sy = (VH - 2 * padding) / (maxLat - minLat);
  const scale = Math.min(sx, sy);
  // Центрирование
  const offX = (VW - (maxLon - minLon) * scale) / 2;
  const offY = (VH - (maxLat - minLat) * scale) / 2;

  // Преобразование: lon, lat → SVG-координаты (учитываем что lat растёт вверх)
  const proj = (lon, lat) => {
    const x = offX + (lon - minLon) * scale;
    const y = offY + (maxLat - lat) * scale;
    return [x, y];
  };

  // Максимум для цветовой нормализации
  let maxV = 0;
  for (const f of features) {
    if (f.properties.total > maxV) maxV = f.properties.total;
  }
  if (maxV === 0) maxV = 1;

  // Очищаем SVG
  svg.setAttribute('viewBox', `0 0 ${VW} ${VH}`);
  svg.innerHTML = '';

  // Сортируем — большие нарушения рисуем поверх (чтобы их клик был доступен)
  const sorted = [...features].sort((a, b) =>
    (a.properties.total || 0) - (b.properties.total || 0)
  );

  for (const f of sorted) {
    const ratio = (f.properties.total || 0) / maxV;
    const color = minimapColorScale(ratio);

    for (const ring of f.geometry.coordinates) {
      const pts = ring.map(([lon, lat]) => proj(lon, lat).join(',')).join(' ');
      const poly = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
      poly.setAttribute('points', pts);
      poly.setAttribute('fill', color);
      poly.setAttribute('fill-opacity', f.properties.total > 0 ? '0.85' : '0.25');
      poly.setAttribute('class', 'minimap-polygon' +
        (f.properties.id === _minimapSelectedId ? ' selected' : ''));
      poly.dataset.id = f.properties.id;
      poly.dataset.name = f.properties.name || '';
      poly.dataset.code = f.properties.code || '';
      poly.dataset.total = f.properties.total || 0;
      poly.dataset.active = f.properties.active || 0;

      // Hover — тултип
      poly.addEventListener('mousemove', (e) => showMinimapTooltip(e, f.properties));
      poly.addEventListener('mouseleave', hideMinimapTooltip);

      // Клик — фильтр по округу (для районов пока без фильтрации в этой версии)
      poly.addEventListener('click', () => {
        if (_minimapMode === 'districts') {
          toggleDistrict(f.properties.id);
        }
        _minimapSelectedId =
          _minimapSelectedId === f.properties.id ? null : f.properties.id;
        // Перерисовываем чтобы выделение обновилось
        svg.querySelectorAll('.minimap-polygon').forEach(p => {
          p.classList.toggle('selected',
            +p.dataset.id === _minimapSelectedId);
        });
      });

      svg.appendChild(poly);
    }
  }

  // Подпись максимума в легенде
  const maxLbl = document.getElementById('minimap-max-label');
  if (maxLbl) maxLbl.textContent = `до ${maxV.toLocaleString('ru')}`;
}

// Цветовая шкала: зелёный → жёлтый → оранжевый → красный → бордовый
function minimapColorScale(ratio) {
  return scaleColor(ratio);
}

function showMinimapTooltip(evt, props) {
  const tt = document.getElementById('minimap-tooltip');
  if (!tt) return;
  const container = tt.parentElement;
  const rect = container.getBoundingClientRect();
  const x = evt.clientX - rect.left;
  const y = evt.clientY - rect.top;

  const codePart = props.code ? `<strong>${esc(props.code)}</strong> · ` : '';
  tt.innerHTML = `
    ${codePart}${esc(props.name || '')}<br/>
    нарушений: <span class="mm-tt-cnt">${(props.total || 0).toLocaleString('ru')}</span>
    ${props.active ? ` <span style="color:var(--text-faint)">· активных ${props.active}</span>` : ''}
  `;
  tt.style.display = 'block';

  // Позиционирование — справа от курсора, в пределах контейнера
  const ttRect = tt.getBoundingClientRect();
  let left = x + 14;
  let top = y + 14;
  if (left + ttRect.width > rect.width) left = x - ttRect.width - 12;
  if (top + ttRect.height > rect.height) top = y - ttRect.height - 12;
  tt.style.left = Math.max(4, left) + 'px';
  tt.style.top = Math.max(4, top) + 'px';
}

function hideMinimapTooltip() {
  const tt = document.getElementById('minimap-tooltip');
  if (tt) tt.style.display = 'none';
}

// Обработчики табов Округа / Районы
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.minimap-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      const mode = tab.dataset.mm;
      if (!mode || mode === _minimapMode) return;
      document.querySelectorAll('.minimap-tab').forEach(t =>
        t.classList.toggle('active', t.dataset.mm === mode)
      );
      _minimapMode = mode;
      _minimapSelectedId = null;
      renderMinimap();
    });
  });
});

// BI-виджет «Воронка устранения» — путь нарушения от выявления до снятия
// с контроля, с конверсией на каждом этапе. Вложенный слой: доля критических
// внутри активных (drill-down без клика, видно сразу).
function renderResolutionFunnel(byStatus, total) {
  const container = document.getElementById('resolution-funnel');
  if (!container) return;
  container.innerHTML = '';

  const violation = byStatus.violation || 0;
  const critical = byStatus.critical || 0;
  const closed = byStatus.closed || 0;
  const pending = byStatus.pending || 0;
  const unknown = byStatus.unknown || 0;

  const totalAll = total || (violation + critical + closed + pending + unknown);
  if (!totalAll) {
    container.innerHTML = '<div class="cls-empty">нет данных</div>';
    return;
  }

  const active = violation + critical + pending;  // на контроле
  const resolved = closed;                         // снято с контроля
  const closeRate = totalAll ? (resolved / totalAll * 100) : 0;
  const criticalShare = active ? (critical / active * 100) : 0;

  // Этапы воронки: каждый — доля от общего, ширина пропорциональна
  const stages = [
    { label: 'Выявлено всего', value: totalAll, pct: 100, cls: 'fn-total',
      sub: 'все зарегистрированные нарушения' },
    { label: 'На контроле', value: active, pct: totalAll ? active / totalAll * 100 : 0, cls: 'fn-active',
      sub: `${criticalShare.toFixed(0)}% из них критические (${critical.toLocaleString('ru')})` },
    { label: 'Снято с контроля', value: resolved, pct: totalAll ? resolved / totalAll * 100 : 0, cls: 'fn-closed',
      sub: `конверсия устранения ${closeRate.toFixed(1)}%` },
  ];

  let html = '<div class="funnel-stages">';
  stages.forEach((s, i) => {
    // вложенный слой критических внутри «На контроле»
    const inner = (s.cls === 'fn-active' && critical > 0)
      ? `<div class="funnel-inner" style="width:${active ? critical / active * 100 : 0}%" title="Критические: ${critical}"></div>`
      : '';
    html += `
      <div class="funnel-stage ${s.cls}">
        <div class="funnel-row">
          <span class="funnel-label">${s.label}</span>
          <span class="funnel-value">${s.value.toLocaleString('ru')}</span>
        </div>
        <div class="funnel-track">
          <div class="funnel-fill" style="width:${Math.max(s.pct, 2)}%">${inner}</div>
        </div>
        <div class="funnel-sub">${s.sub}</div>
      </div>`;
    // стрелка-конверсия между этапами
    if (i < stages.length - 1) {
      const next = stages[i + 1];
      const conv = s.value ? (next.value / s.value * 100) : 0;
      html += `<div class="funnel-arrow">↓ <span>${conv.toFixed(0)}%</span></div>`;
    }
  });
  html += '</div>';

  // Итоговая метрика-акцент
  html += `
    <div class="funnel-kpi">
      <div class="funnel-kpi-big">${closeRate.toFixed(1)}%</div>
      <div class="funnel-kpi-label">доля снятых с контроля от всех выявленных</div>
    </div>`;

  container.innerHTML = html;
}

function renderStatusBreakdownBar(byStatus, total) {
  const bar = document.getElementById('status-breakdown-bar');
  const legend = document.getElementById('status-breakdown-legend');
  if (!bar || !legend) return;
  bar.innerHTML = '';
  legend.innerHTML = '';

  // Активные статусы из фильтра (если все 5 — значит фильтра нет, легенда без подсветки)
  const allActive = state.statusFilter.size === NORM_STATUS_ORDER.length;

  for (const key of NORM_STATUS_ORDER) {
    const cnt = byStatus[key] || 0;
    if (!cnt) continue;
    const pct = total ? (cnt/total)*100 : 0;
    const isActive = state.statusFilter.has(key);
    const dim = !allActive && !isActive;

    const seg = document.createElement('div');
    seg.className = 'status-bar-seg';
    seg.style.width = pct + '%';
    seg.style.background = NORM_STATUS_COLORS[key];
    seg.style.opacity = dim ? '0.25' : '1';
    seg.title = `${NORM_STATUS_LABELS[key]}: ${cnt.toLocaleString('ru')}`;
    seg.style.cursor = 'pointer';
    seg.addEventListener('click', () => toggleStatusFilter(key));
    bar.appendChild(seg);

    const item = document.createElement('div');
    item.className = 'status-bar-item' + (dim ? ' is-dimmed' : '');
    if (!allActive && isActive) item.classList.add('is-selected');
    item.style.cursor = 'pointer';
    item.innerHTML = `<div class="sbi-dot" style="background:${NORM_STATUS_COLORS[key]}"></div><span>${NORM_STATUS_LABELS[key]}</span><span class="sbi-val">${cnt.toLocaleString('ru')}</span>`;
    item.addEventListener('click', () => toggleStatusFilter(key));
    legend.appendChild(item);
  }
}

// Переключение фильтра по статусу с клика на легенду статусов в дашборде.
// Логика как у округов: «соло» → клик → drill-in на один статус; повторный клик → сброс.
function toggleStatusFilter(key) {
  const all = NORM_STATUS_ORDER;
  if (state.statusFilter.size === all.length) {
    // Сейчас все — переходим в drill-in на выбранный
    state.statusFilter = new Set([key]);
  } else if (state.statusFilter.has(key) && state.statusFilter.size === 1) {
    // Только этот — сброс на все
    state.statusFilter = new Set(all);
  } else if (state.statusFilter.has(key)) {
    state.statusFilter.delete(key);
  } else {
    state.statusFilter.add(key);
  }
  // reloadEverything заодно перерендерит pill'ы в сайдбаре
  reloadEverything();
}

function renderDistrictBreakdown(byDistrict) {
  const container = document.getElementById('district-breakdown');
  if (!container) return;
  container.innerHTML = '';
  if (!byDistrict || !byDistrict.length) return;
  const sorted = [...byDistrict].sort((a, b) => b.count - a.count);
  const max = sorted[0]?.count || 1;
  sorted.forEach(d => {
    const ratio = d.count / max;
    const pct = ratio * 100;
    const row = document.createElement('div');
    row.className = 'district-row';
    const barColor = colorScale(ratio);
    row.innerHTML = `
      <div class="district-row-code">${esc(d.code || '—')}</div>
      <div class="district-row-name">${esc(d.name || d.full_name || '')}</div>
      <div class="district-row-bar-wrap">
        <div class="district-row-bar" style="width:${pct}%;background:${barColor}"></div>
      </div>
      <div class="district-row-val" style="color:${barColor}">${d.count.toLocaleString('ru')}</div>
    `;
    row.style.cursor = 'pointer';
    row.addEventListener('click', () => {
      toggleDistrict(d.id);
      document.querySelector('.tab[data-view="map"]').click();
    });
    container.appendChild(row);
  });
}

// ════════════════════════════════════════════════════════════════
// VELOCITY WIDGET — темп закрытия 7d
// ════════════════════════════════════════════════════════════════
async function renderVelocityWidget() {
  const valEl = document.getElementById('dash-velocity');
  const trendEl = document.getElementById('dash-velocity-trend');
  if (!valEl || !trendEl) return;

  try {
    const v = await api('/api/objects/agg/closure-velocity?' + buildQuery());
    valEl.textContent = (v.closed_last_7d || 0).toLocaleString('ru');

    const arrow = trendEl.querySelector('.trend-arrow');
    const pct = trendEl.querySelector('.trend-pct');
    if (v.delta_pct > 0) {
      trendEl.className = 'kpi-plate-trend is-up';
      arrow.textContent = '↑';
      pct.textContent = `+${v.delta_pct}%`;
    } else if (v.delta_pct < 0) {
      trendEl.className = 'kpi-plate-trend is-down';
      arrow.textContent = '↓';
      pct.textContent = `${v.delta_pct}%`;
    } else {
      trendEl.className = 'kpi-plate-trend is-flat';
      arrow.textContent = '·';
      pct.textContent = '0%';
    }
  } catch (e) {
    valEl.textContent = '—';
  }
}

// ════════════════════════════════════════════════════════════════
// PEAK HOURS — топ-5 самых горячих часов недели
// ════════════════════════════════════════════════════════════════
async function renderPeakHours() {
  const container = document.getElementById('peak-list');
  if (!container) return;
  container.innerHTML = '';

  try {
    const data = await api('/api/objects/agg/peak-hours?' + buildQuery());
    const peaks = data.peaks || [];

    if (!peaks.length) {
      container.innerHTML = '<div class="peak-empty">нет данных<br/>с временными метками</div>';
      return;
    }

    const max = Math.max(...peaks.map(p => p.count), 1);
    const colors = ['#ef4444', '#f59e0b', '#eab308', '#4e9eff', '#6b7590'];

    peaks.forEach((p, i) => {
      const row = document.createElement('div');
      row.className = 'peak-row';
      row.style.setProperty('--peak-color', colors[i] || colors[4]);
      const h = String(p.hour).padStart(2, '0');
      row.innerHTML = `
        <span class="peak-time">${h}:00</span>
        <span class="peak-dow">${p.dow_name}</span>
        <span class="peak-count">${p.count.toLocaleString('ru')}</span>
      `;
      container.appendChild(row);
    });
  } catch (e) {
    container.innerHTML = '<div class="peak-empty">нет данных</div>';
  }
}

// ════════════════════════════════════════════════════════════════
// TOP VIOLATORS — топ-5 балансодержателей (мини-виджет рядом с donut)
// ════════════════════════════════════════════════════════════════
// ════════════════════════════════════════════════════════════════
// CLASSIFICATION — Простые/Грубые × Округа, Устранимые/Неустранимые
// ════════════════════════════════════════════════════════════════
// Универсальный рендер «классификация по округам с чёткими числами».
// catA/catB — две категории (напр. грубые/простые или неустранимые/устранимые),
// matchA/matchB — подстроки для распознавания в названиях.
function renderClassByDistrict(containerId, crossData, byDistrict, opts) {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.innerHTML = '';
  if (!crossData || !Object.keys(crossData).length) {
    container.innerHTML = '<div class="cls-empty">нет данных</div>';
    return;
  }
  const { labelA, labelB, matchA, matchB, clsA, clsB } = opts;

  // Соберём по округам: { code, name, a, b, other }
  const byCode = {};
  for (const d of (byDistrict || [])) {
    byCode[d.code] = { code: d.code, name: d.name, a: 0, b: 0, other: 0 };
  }
  for (const [code, cats] of Object.entries(crossData)) {
    if (!byCode[code]) byCode[code] = { code, name: code, a: 0, b: 0, other: 0 };
    for (const [catName, cnt] of Object.entries(cats)) {
      const lower = String(catName).toLowerCase();
      if (matchA.some(m => lower.includes(m))) byCode[code].a += cnt;
      else if (matchB.some(m => lower.includes(m))) byCode[code].b += cnt;
      else byCode[code].other += cnt;
    }
  }

  const rows = Object.values(byCode)
    .filter(r => (r.a + r.b + r.other) > 0)
    .sort((x, y) => (y.a + y.b) - (x.a + x.b));

  let html = '';
  rows.forEach(r => {
    const total = r.a + r.b + r.other;
    const aPct = total ? (r.a / total) * 100 : 0;
    const bPct = total ? (r.b / total) * 100 : 0;
    html += `
      <div class="clsd-row">
        <div class="clsd-code" title="${esc(r.name)}">${esc(r.code)}</div>
        <div class="clsd-mid">
          <div class="clsd-bar">
            <div class="clsd-seg ${clsA}" style="width:${aPct}%"></div>
            <div class="clsd-seg ${clsB}" style="width:${bPct}%"></div>
          </div>
          <div class="clsd-nums">
            <span class="clsd-num ${clsA}-text">${labelA}: <b>${r.a.toLocaleString('ru')}</b></span>
            <span class="clsd-num ${clsB}-text">${labelB}: <b>${r.b.toLocaleString('ru')}</b></span>
          </div>
        </div>
        <div class="clsd-total">${total.toLocaleString('ru')}</div>
      </div>`;
  });
  container.innerHTML = html;
}

function renderClassificationByDistrict(crossData, byDistrict) {
  renderClassByDistrict('classification-type-by-district', crossData, byDistrict, {
    labelA: 'Грубые', labelB: 'Простые',
    matchA: ['груб'], matchB: ['прост'],
    clsA: 'cls-gross', clsB: 'cls-simple',
  });
}

function renderClassificationKindByDistrict(crossData, byDistrict) {
  renderClassByDistrict('classification-kind-by-district', crossData, byDistrict, {
    labelA: 'Неустранимые', labelB: 'Устранимые',
    matchA: ['неустран'], matchB: ['устран'],
    clsA: 'cls-non-removable', clsB: 'cls-removable',
  });
}

function renderClassificationByDistrict_OLD(crossData, byDistrict) {
  const container = document.getElementById('classification-type-by-district');
  if (!container) return;
  container.innerHTML = '';
  if (!crossData || !Object.keys(crossData).length) {
    container.innerHTML = '<div class="cls-empty">нет данных о типе нарушений</div>';
    return;
  }

  // Соберём по округам: { code: { name, gross, simple } }
  const byCode = {};
  for (const d of (byDistrict || [])) {
    byCode[d.code] = { code: d.code, name: d.name, gross: 0, simple: 0, other: 0 };
  }
  for (const [code, types] of Object.entries(crossData)) {
    if (!byCode[code]) byCode[code] = { code, name: code, gross: 0, simple: 0, other: 0 };
    for (const [typeName, cnt] of Object.entries(types)) {
      const lower = String(typeName).toLowerCase();
      if (lower.includes('груб')) byCode[code].gross += cnt;
      else if (lower.includes('прост')) byCode[code].simple += cnt;
      else byCode[code].other += cnt;
    }
  }

  const rows = Object.values(byCode)
    .filter(r => (r.gross + r.simple + r.other) > 0)
    .sort((a, b) => (b.gross + b.simple + b.other) - (a.gross + a.simple + a.other));

  rows.forEach(r => {
    const total = r.gross + r.simple + r.other;
    const grossPct = total ? (r.gross / total) * 100 : 0;
    const simplePct = total ? (r.simple / total) * 100 : 0;
    const otherPct = 100 - grossPct - simplePct;

    const row = document.createElement('div');
    row.className = 'cls-row';
    row.innerHTML = `
      <div class="cls-row-code">${esc(r.code)}</div>
      <div class="cls-row-bar">
        ${r.gross ? `<div class="cls-seg cls-gross" style="width:${grossPct}%" title="Грубые: ${r.gross}"></div>` : ''}
        ${r.simple ? `<div class="cls-seg cls-simple" style="width:${simplePct}%" title="Простые: ${r.simple}"></div>` : ''}
        ${r.other ? `<div class="cls-seg cls-other" style="width:${otherPct}%" title="Прочие: ${r.other}"></div>` : ''}
      </div>
      <div class="cls-row-val">${total}</div>
    `;
    container.appendChild(row);
  });

  // Легенда
  const legend = document.createElement('div');
  legend.className = 'cls-legend';
  legend.innerHTML = `
    <span class="cls-leg-item"><span class="cls-leg-dot cls-gross"></span>Грубые</span>
    <span class="cls-leg-item"><span class="cls-leg-dot cls-simple"></span>Простые</span>
  `;
  container.appendChild(legend);
}

function renderClassificationKind(byKind, splitData) {
  const container = document.getElementById('classification-kind');
  if (!container) return;
  container.innerHTML = '';
  if (!byKind || !Object.keys(byKind).length) {
    container.innerHTML = '<div class="cls-empty">нет данных о виде нарушений</div>';
    return;
  }

  // Агрегируем устранимые/неустранимые, разбивая на активные и снятые с контроля.
  // splitData = { "Устранимое": {active, closed}, ... }
  let rem = { active: 0, closed: 0 }, non = { active: 0, closed: 0 }, other = { active: 0, closed: 0 };
  for (const [name, cnt] of Object.entries(byKind)) {
    const lower = String(name).toLowerCase();
    const split = (splitData && splitData[name]) || { active: cnt, closed: 0 };
    let bucket;
    if (lower.includes('неустран')) bucket = non;
    else if (lower.includes('устран')) bucket = rem;
    else bucket = other;
    bucket.active += split.active || 0;
    bucket.closed += split.closed || 0;
  }
  const totalAll = rem.active + rem.closed + non.active + non.closed + other.active + other.closed;
  if (!totalAll) {
    container.innerHTML = '<div class="cls-empty">нет данных о виде нарушений</div>';
    return;
  }

  // Карточка вида: активные крупно, снятые мелко (это не «без нарушения», а уже устранённые)
  function kindCard(cls, label, data) {
    const sum = data.active + data.closed;
    if (!sum) return '';
    const pct = (sum / totalAll * 100).toFixed(1);
    return `
      <div class="cls-kind-card ${cls}">
        <div class="cls-kind-label">${esc(label)}</div>
        <div class="cls-kind-value">${sum.toLocaleString('ru')}</div>
        <div class="cls-kind-pct">${pct}% от всех</div>
        <div class="cls-kind-split">
          <span class="cls-split-active" title="Активные (на контроле)">● ${data.active.toLocaleString('ru')} активных</span>
          <span class="cls-split-closed" title="Снято с контроля (устранено)">● ${data.closed.toLocaleString('ru')} снято</span>
        </div>
      </div>`;
  }

  container.innerHTML = `
    <div class="cls-kind-cards">
      ${kindCard('cls-card-removable', 'Устранимые', rem)}
      ${kindCard('cls-card-non-removable', 'Неустранимые', non)}
      ${other.active + other.closed ? kindCard('cls-card-other', 'Прочее', other) : ''}
    </div>
    <div class="cls-kind-note">
      «Снято» — нарушение было устранено и снято с контроля. Это не значит что объект изначально был без нарушений.
    </div>
  `;
}

async function renderTopViolators() {
  const container = document.getElementById('top-violators-mini');
  if (!container) return;
  container.innerHTML = '';

  try {
    const data = await api('/api/objects/agg/balance-holders?' + buildQuery() + '&limit=5');
    const items = data.items || [];
    if (!items.length) {
      container.innerHTML = '<div class="tvm-empty">нет данных</div>';
      return;
    }
    const colors = ['#ef4444', '#f59e0b', '#eab308', '#4e9eff', '#6b7590'];
    items.forEach((r, i) => {
      const row = document.createElement('div');
      row.className = 'tvm-row';
      row.style.setProperty('--tvm-color', colors[i] || colors[4]);
      // Убираем префикс формы собственности (он одинаковый у большинства),
      // CSS сам сделает перенос если длинно — не обрезаем
      let name = r.name || '—';
      name = name.replace(/^ГБУ\s+/, '').replace(/^ГКУ\s+/, '').replace(/^ООО\s+/, '');
      row.innerHTML = `
        <span class="tvm-rank">${String(i + 1).padStart(2, '0')}</span>
        <span class="tvm-name" title="${esc(r.name || '')}">${esc(name)}</span>
        <span class="tvm-count">${(r.total || 0).toLocaleString('ru')}</span>
      `;
      container.appendChild(row);
    });
  } catch (e) {
    container.innerHTML = '<div class="tvm-empty">ошибка загрузки</div>';
  }
}

// ════════════════════════════════════════════════════════════════
// RAION LEADERBOARD — топ-10 районов рядом с картой
// ════════════════════════════════════════════════════════════════
async function renderRaionLeaderboard() {
  const container = document.getElementById('raion-leaderboard');
  if (!container) return;

  try {
    // Все районы, по убыванию (бэкенд лимит до 500)
    const data = await api('/api/objects/agg/raions?' + buildQuery() + '&limit=500');
    const items = data.items || [];

    if (!items.length) {
      container.innerHTML = '<div class="peak-empty">нет привязки нарушений к районам<br/>пересоберите данные</div>';
      const c = document.getElementById('raions-count');
      if (c) c.textContent = '0';
      return;
    }

    renderScrollList('raion-leaderboard', items, {
      countId: 'raions-count',
      valueKey: 'total',
      nameKey: 'name',
      metaFn: r => r.district_code ? `округ ${r.district_code}` : '',
    });
  } catch (e) {
    container.innerHTML = '<div class="peak-empty">не удалось загрузить</div>';
  }
}

async function renderRaionGrid(stats) {
  const container = document.getElementById('raion-grid');
  if (!container) return;
  container.innerHTML = '';

  // Грузим напрямую из endpoint /agg/raions (через raion_id, не текстовое поле)
  let raionData = null;
  try {
    const q = buildQuery();
    const res = await api('/api/objects/agg/raions?' + q + '&limit=200');
    raionData = (res.items || []).map(r => ({
      name: r.name, count: r.total, district_code: r.district_code || ''
    }));
  } catch (e) { /* silent */ }

  if (!raionData || !raionData.length) {
    container.innerHTML = `<div style="grid-column:1/-1;color:var(--text-muted);font-size:11px;padding:24px 0;text-align:center;font-family:var(--mono);letter-spacing:0.04em">
      <div style="opacity:0.7;margin-bottom:6px">данные по районам пока недоступны</div>
      <div style="font-size:10px;opacity:0.5">загрузите нарушения с координатами · привязка к районам произойдёт автоматически</div>
    </div>`;
    return;
  }

  const max = Math.max(...raionData.map(r => r.count || 0), 1);
  const sorted = [...raionData].sort((a,b) => (b.count||0) - (a.count||0));

  sorted.forEach(r => {
    const ratio = (r.count || 0) / max;
    const cls = heatClass(ratio);
    const card = document.createElement('div');
    card.className = `raion-card ${cls}`;
    card.title = `${r.name} — ${(r.count||0).toLocaleString('ru')} нарушений`;
    card.innerHTML = `
      <div class="raion-card-name">${esc(r.name || '—')}</div>
      <div class="raion-card-count">${(r.count||0).toLocaleString('ru')}</div>
      ${r.district_code ? `<div class="raion-card-district">${esc(r.district_code)}</div>` : ''}
    `;
    container.appendChild(card);
  });
}

/* ════════════════ АКТИВНОСТЬ ПО ЧАСАМ И ДНЯМ ════════════════ */

// Текущий выбор недели для часов/дней. null = все недели.
let _selectedWeek = null;

async function renderActivityWidgets() {
  try {
    const q = buildQuery();
    let url = '/api/objects/agg/activity-heatmap?' + q;
    if (_selectedWeek) url += '&week=' + encodeURIComponent(_selectedWeek);
    const data = await api(url);
    _cachedActivityData = data;
    _selectedDow = null; // сброс при перерисовке
    drawHourlyChartV2(data.by_hour);
    drawWeekdayChart('chart-weekday', data.by_dow);
    renderActivityHeatmap('activity-heatmap', data);

    // Обновим подпись виджета «по часам»
    const sub = document.getElementById('hourly-subtitle');
    if (sub) {
      sub.textContent = _selectedWeek
        ? `Неделя с ${_selectedWeek} · разбивка активные / закрытые`
        : 'Обследования по времени суток · разбивка на активные и закрытые';
    }
  } catch (e) { /* silent — endpoint может отсутствовать если нет survey_date */ }

  try {
    const q = buildQuery();
    const idata = await api('/api/objects/agg/inspector-activity?' + q);
    if (document.getElementById('chart-inspectors')) {
      drawInspectorGrouped('chart-inspectors', idata.weekly_by_inspector, idata.dow_names);
    }
    if (document.getElementById('inspector-table')) {
      renderInspectorTable('inspector-table', idata.top_inspectors);
    }
  } catch (e) { /* silent */ }
}

// Навешивает обработчик на селектор недели. Вызывается из main.js.
function initWeekSelector() {
  const sel = document.getElementById('week-selector');
  if (sel) {
    sel.addEventListener('change', () => {
      _selectedWeek = sel.value === 'all' ? null : sel.value;
      renderActivityWidgets();
    });
  }
}

// Заполнение селектора недели — вызывается один раз при загрузке + после каждого reload
async function populateWeekSelector() {
  const sel = document.getElementById('week-selector');
  if (!sel) return;
  try {
    const data = await api('/api/objects/agg/available-weeks');
    const weeks = data.weeks || [];
    const currentValue = sel.value;
    sel.innerHTML = '<option value="all">все недели</option>';
    weeks.forEach(w => {
      const d = new Date(w.week_start);
      const end = new Date(d); end.setDate(end.getDate() + 6);
      const fmt = dt => `${String(dt.getDate()).padStart(2,'0')}.${String(dt.getMonth()+1).padStart(2,'0')}`;
      const opt = document.createElement('option');
      opt.value = w.week_start;
      opt.textContent = `${fmt(d)}–${fmt(end)} · ${w.count}`;
      sel.appendChild(opt);
    });
    // Восстанавливаем предыдущий выбор если он ещё актуален
    if (currentValue && [...sel.options].some(o => o.value === currentValue)) {
      sel.value = currentValue;
    }
  } catch (e) { /* silent */ }
}

// ── Наработка по часам — DOM-версия с разбивкой ──
function drawHourlyChartV2(byHour) {
  const barsEl = document.getElementById('hcv-bars');
  const labelsEl = document.getElementById('hcv-labels');
  if (!barsEl || !labelsEl || !byHour) return;

  // Обновляем подзаголовок: показываем выбранный день если есть
  const subtitle = document.getElementById('hourly-subtitle');
  if (subtitle) {
    const DOW_NAMES_FULL = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'];
    if (_selectedDow !== null && DOW_NAMES_FULL[_selectedDow]) {
      subtitle.innerHTML = `<span style="color:var(--accent)">▸ ${DOW_NAMES_FULL[_selectedDow]}</span> · клик по дню недели меняет фильтр`;
    } else if (_selectedWeek) {
      subtitle.textContent = `Неделя с ${_selectedWeek} · разбивка активные / закрытые`;
    } else {
      subtitle.textContent = 'Обследования по времени суток · разбивка на активные и закрытые';
    }
  }

  // Считаем максимум для нормализации высот + итоговые суммы для подписи
  let maxV = 0;
  let sumActive = 0, sumClosed = 0;
  for (const h of byHour) {
    const a = h.with_violation || 0, c = h.without_violation || 0;
    sumActive += a; sumClosed += c;
    const total = a + c;
    if (total > maxV) maxV = total;
  }
  if (maxV === 0) maxV = 1;

  // Подзаголовок с числами: сколько активных и снятых видно по часам (п.5)
  if (subtitle && _selectedDow === null && !_selectedWeek) {
    subtitle.innerHTML = `Обследования по времени суток · ` +
      `<span style="color:#ef4444">активных ${sumActive.toLocaleString('ru')}</span> · ` +
      `<span style="color:#22c55e">снято ${sumClosed.toLocaleString('ru')}</span>`;
  }

  // Очищаем (кроме фонового рабочего дня)
  const workdayBg = barsEl.querySelector('.hcv-workday-bg');
  barsEl.innerHTML = '';
  if (workdayBg) barsEl.appendChild(workdayBg);

  labelsEl.innerHTML = '';

  for (let hour = 0; hour < 24; hour++) {
    const data = byHour[hour] || { with_violation: 0, without_violation: 0, count: 0 };
    const w = data.with_violation || 0;
    const wo = data.without_violation || 0;
    const total = w + wo;

    const bar = document.createElement('div');
    bar.className = 'hcv-bar';

    if (total === 0) {
      const empty = document.createElement('div');
      empty.className = 'hcv-bar-empty';
      bar.appendChild(empty);
    } else {
      const heightPct = (total / maxV) * 100;
      // Внутри столбика — пропорционально разбивка
      const wPct = w / total * 100;
      const woPct = wo / total * 100;

      if (w > 0) {
        const withSeg = document.createElement('div');
        withSeg.className = 'hcv-bar-with';
        withSeg.style.height = `${heightPct * wPct / 100}%`;
        bar.appendChild(withSeg);
      }
      if (wo > 0) {
        const woSeg = document.createElement('div');
        woSeg.className = 'hcv-bar-without';
        woSeg.style.height = `${heightPct * woPct / 100}%`;
        bar.appendChild(woSeg);
      }
    }

    bar.title = `${hour}:00 — ${hour}:59\n` +
                `активные: ${w}\n` +
                `снято с контроля: ${wo}\n` +
                `всего: ${total}`;
    barsEl.appendChild(bar);

    // Метка часа
    const lbl = document.createElement('div');
    lbl.textContent = hour;
    labelsEl.appendChild(lbl);
  }
}

// ── Столбчатый / радиальный график по часам ──
function drawHourlyChart(canvasId, byHour, mode) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !byHour) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const H = 160;
  canvas.style.height = H + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H);

  const total = byHour.reduce((s, d) => s + d.count, 0);
  if (!total) {
    ctx.fillStyle = '#4a5268'; ctx.font = '11px JetBrains Mono';
    ctx.fillText('Нет данных с датами обследований', 10, 24);
    return;
  }

  const max = Math.max(...byHour.map(d => d.count));
  const pad = { l: 30, r: 10, t: 10, b: 28 };
  const W = rect.width - pad.l - pad.r;
  const barW = Math.max(2, W / 24 - 2);

  // Сетка
  ctx.strokeStyle = '#1e2330'; ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const y = pad.t + ((H - pad.t - pad.b) / 3) * i;
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + W, y); ctx.stroke();
    if (i < 3) {
      ctx.fillStyle = '#4a5268'; ctx.font = '8.5px JetBrains Mono'; ctx.textAlign = 'right';
      ctx.fillText(Math.round(max * (1 - i/3)), pad.l - 4, y + 3);
    }
  }

  // Рабочие/нерабочие часы — фон (рабочий день 8:00–17:00)
  ctx.fillStyle = 'rgba(78,158,255,0.04)';
  const workX = pad.l + (8 / 24) * W;
  const workW = (9 / 24) * W;   // 8..17 = 9 часов
  ctx.fillRect(workX, pad.t, workW, H - pad.t - pad.b);

  // Бары
  byHour.forEach((d, i) => {
    if (!d.count) return;
    const ratio = d.count / max;
    const bH = ratio * (H - pad.t - pad.b);
    const x = pad.l + (i / 24) * W + (W / 24 - barW) / 2;
    const y = H - pad.b - bH;

    // Цвет: рабочие часы (8-17) синий, ранние/ночные — малиновый, вечер — оранжевый
    let color;
    if (i >= 8 && i < 17) color = '#4e9eff';
    else if (i >= 17 && i < 22) color = '#f0a030';
    else color = '#e84040';

    const grad = ctx.createLinearGradient(0, y, 0, y + bH);
    grad.addColorStop(0, color);
    grad.addColorStop(1, color + '55');
    ctx.fillStyle = grad;
    ctx.fillRect(x, y, barW, bH);
  });

  // X-labels (0,3,6,9,12,15,18,21)
  ctx.fillStyle = '#4a5268'; ctx.font = '8.5px JetBrains Mono'; ctx.textAlign = 'center';
  [0, 3, 6, 9, 12, 15, 18, 21, 23].forEach(h => {
    const x = pad.l + (h / 24) * W + (W / 24) / 2;
    ctx.fillText(h.toString().padStart(2, '0'), x, H - pad.b + 12);
  });

  // Peak label
  const peak = byHour.reduce((a, b) => b.count > a.count ? b : a, byHour[0]);
  ctx.fillStyle = '#6b7590'; ctx.font = '9px JetBrains Mono'; ctx.textAlign = 'right';
  ctx.fillText(`пик: ${peak.hour.toString().padStart(2,'0')}:00 · ${peak.count.toLocaleString('ru')}`, rect.width - 4, H - 2);
}

// ── Горизонтальные бары по дням недели ──
// ── По дням недели (DOM-версия, кликабельная) ──
let _selectedDow = null; // null = все дни, иначе 0..6
let _cachedActivityData = null;

function drawWeekdayChart(containerId, byDow) {
  const container = document.getElementById(containerId);
  if (!container || !byDow) return;
  container.innerHTML = '';

  const total = byDow.reduce((s, d) => s + d.count, 0);
  if (!total) {
    container.innerHTML = '<div style="color:var(--text-faint);font-size:11px;font-family:var(--mono);padding:18px 0;text-align:center">Нет данных</div>';
    return;
  }
  const max = Math.max(...byDow.map(d => d.count), 1);

  byDow.forEach((d, i) => {
    const row = document.createElement('div');
    row.className = 'weekday-row';
    if (i >= 5) row.classList.add('is-weekend');
    if (_selectedDow === i) row.classList.add('is-selected');
    if (_selectedDow !== null && _selectedDow !== i) row.classList.add('is-dimmed');

    const pct = total ? ((d.count / total) * 100).toFixed(0) : 0;
    const barW = (d.count / max) * 100;

    row.innerHTML = `
      <span class="wd-name">${d.name}</span>
      <span class="wd-track">
        <span class="wd-fill" style="width:${barW}%"></span>
      </span>
      <span class="wd-value">${d.count.toLocaleString('ru')}</span>
      <span class="wd-pct">${pct}%</span>
    `;
    row.addEventListener('click', () => toggleDow(i));
    container.appendChild(row);
  });

  // Кнопка сброса
  const resetBtn = document.getElementById('weekday-reset');
  if (resetBtn) {
    resetBtn.style.display = _selectedDow !== null ? '' : 'none';
    if (!resetBtn._handlerAttached) {
      resetBtn._handlerAttached = true;
      resetBtn.addEventListener('click', () => {
        _selectedDow = null;
        if (_cachedActivityData) {
          drawWeekdayChart('chart-weekday', _cachedActivityData.by_dow);
          drawHourlyChartV2(_cachedActivityData.by_hour);
        }
      });
    }
  }
}

function toggleDow(dow) {
  _selectedDow = (_selectedDow === dow) ? null : dow;
  if (!_cachedActivityData) return;
  drawWeekdayChart('chart-weekday', _cachedActivityData.by_dow);
  if (_selectedDow === null) {
    drawHourlyChartV2(_cachedActivityData.by_hour);
  } else {
    const filtered = filterHourlyByDow(_cachedActivityData, _selectedDow);
    drawHourlyChartV2(filtered);
  }
}

function filterHourlyByDow(activityData, dow) {
  const lookup = {};
  for (let h = 0; h < 24; h++) {
    lookup[h] = { hour: h, count: 0, with_violation: 0, without_violation: 0 };
  }
  for (const c of (activityData.cells || [])) {
    if (c.dow === dow) {
      lookup[c.hour].count += c.count;
      lookup[c.hour].with_violation += c.with_violation || 0;
      lookup[c.hour].without_violation += c.without_violation || 0;
      if (!c.with_violation && !c.without_violation) {
        lookup[c.hour].with_violation += c.count;
      }
    }
  }
  return Object.values(lookup);
}

function drawWeekdayChart_OLD_CANVAS(canvasId, byDow) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !byDow) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const H = 160;
  canvas.style.height = H + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H);

  const total = byDow.reduce((s, d) => s + d.count, 0);
  if (!total) {
    ctx.fillStyle = '#4a5268'; ctx.font = '11px JetBrains Mono';
    ctx.fillText('Нет данных', 10, 24); return;
  }

  const max = Math.max(...byDow.map(d => d.count));
  const pad = { l: 28, r: 60, t: 6, b: 6 };
  const barH = Math.floor((H - pad.t - pad.b) / 7) - 3;

  // Цвета: Пн-Пт синий, Сб-Вс оранжевый
  const COLORS = ['#4e9eff','#4e9eff','#4e9eff','#4e9eff','#4e9eff','#f0a030','#e84040'];

  byDow.forEach((d, i) => {
    const y = pad.t + i * (barH + 3);
    const W = rect.width - pad.l - pad.r;
    const bW = max > 0 ? (d.count / max) * W : 0;

    // Track
    ctx.fillStyle = '#1a1f28'; ctx.fillRect(pad.l, y, W, barH);
    // Bar
    if (bW > 0) {
      const grad = ctx.createLinearGradient(pad.l, 0, pad.l + bW, 0);
      grad.addColorStop(0, COLORS[i]);
      grad.addColorStop(1, COLORS[i] + '88');
      ctx.fillStyle = grad; ctx.fillRect(pad.l, y, bW, barH);
    }
    // Label left
    ctx.fillStyle = i >= 5 ? '#f0a030' : '#a0a9bc';
    ctx.font = '600 9.5px JetBrains Mono'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
    ctx.fillText(d.name, pad.l - 4, y + barH / 2);
    // Value right
    ctx.fillStyle = '#e8eaf0'; ctx.font = '500 9.5px JetBrains Mono'; ctx.textAlign = 'left';
    ctx.fillText(d.count.toLocaleString('ru'), pad.l + bW + 5, y + barH / 2);
    // % right edge
    const pct = total ? ((d.count / total) * 100).toFixed(0) : 0;
    ctx.fillStyle = '#4a5268'; ctx.textAlign = 'right';
    ctx.fillText(pct + '%', rect.width - 2, y + barH / 2);
  });
}

// ── Тепловая матрица 7×24 ──
function renderActivityHeatmap(containerId, data) {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.innerHTML = '';

  if (!data.cells || !data.cells.length) {
    container.innerHTML = '<div style="color:var(--text-muted);font-size:11px;padding:12px;font-family:var(--mono)">Нет данных с временными метками обследований</div>';
    return;
  }

  // Строим lookup и считаем максимум
  const lookup = {};
  let max = 0;
  for (const c of data.cells) {
    lookup[`${c.dow}_${c.hour}`] = c.count;
    if (c.count > max) max = c.count;
  }
  max = Math.max(max, 1);

  const DOW_NAMES = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

  // Современный градиент: тёмный → бирюзовый → жёлтый → красный
  const colorFor = (ratio) => {
    if (ratio === 0) return 'transparent';
    // 5 ступеней цвета как в GitHub-style
    if (ratio < 0.15) return 'rgba(78, 158, 255, 0.20)';
    if (ratio < 0.35) return 'rgba(64, 200, 175, 0.45)';
    if (ratio < 0.55) return 'rgba(245, 200, 80, 0.55)';
    if (ratio < 0.80) return 'rgba(245, 130, 50, 0.75)';
    return 'rgba(220, 60, 80, 0.92)';
  };

  const wrap = document.createElement('div');
  wrap.className = 'hm2-wrap';

  // Header: row для часов (только 0,6,12,18 + подписи)
  const headerRow = document.createElement('div');
  headerRow.className = 'hm2-header';

  const cornerEl = document.createElement('div');
  cornerEl.className = 'hm2-corner';
  headerRow.appendChild(cornerEl);

  for (let h = 0; h < 24; h++) {
    const lbl = document.createElement('div');
    lbl.className = 'hm2-hour';
    // Показываем подписи только на 0, 6, 12, 18
    if (h === 0 || h === 6 || h === 12 || h === 18) {
      lbl.textContent = h.toString().padStart(2, '0');
      lbl.classList.add('hm2-hour-major');
    }
    headerRow.appendChild(lbl);
  }
  wrap.appendChild(headerRow);

  // Строки дней
  for (let dow = 0; dow < 7; dow++) {
    const row = document.createElement('div');
    row.className = 'hm2-row';

    const rowLabel = document.createElement('div');
    rowLabel.className = 'hm2-day-label';
    if (dow >= 5) rowLabel.classList.add('hm2-weekend');
    rowLabel.textContent = DOW_NAMES[dow];
    row.appendChild(rowLabel);

    for (let h = 0; h < 24; h++) {
      const cnt = lookup[`${dow}_${h}`] || 0;
      const ratio = cnt / max;
      const cell = document.createElement('div');
      cell.className = 'hm2-cell';
      if (cnt > 0) {
        cell.style.background = colorFor(ratio);
      }
      cell.title = `${DOW_NAMES[dow]} ${h.toString().padStart(2,'0')}:00 — ${cnt} ${cnt ? 'обсл.' : ''}`;
      row.appendChild(cell);
    }
    wrap.appendChild(row);
  }

  // Подпись осей снизу
  const footer = document.createElement('div');
  footer.className = 'hm2-footer';
  footer.innerHTML = `
    <span>пик · ${max.toLocaleString('ru')} обсл/час</span>
    <div class="hm2-legend">
      <span>мало</span>
      <span class="hm2-legend-cells">
        <span style="background: rgba(78,158,255,0.20)"></span>
        <span style="background: rgba(64,200,175,0.45)"></span>
        <span style="background: rgba(245,200,80,0.55)"></span>
        <span style="background: rgba(245,130,50,0.75)"></span>
        <span style="background: rgba(220,60,80,0.92)"></span>
      </span>
      <span>много</span>
    </div>
  `;
  wrap.appendChild(footer);

  container.appendChild(wrap);
}

// ── Сгруппированные бары инспекторов по дням ──
function drawInspectorGrouped(canvasId, weeklyData, dowNames) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !weeklyData || !weeklyData.length) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const H = 200;
  canvas.style.height = H + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H);

  const INSP_COLORS = ['#4e9eff', '#e84040', '#2dba6e', '#f0a030', '#a855f7'];
  const numInsp = Math.min(5, weeklyData.length);
  const allVals = weeklyData.slice(0, numInsp).flatMap(d => d.counts);
  const max = Math.max(...allVals, 1);

  const pad = { l: 24, r: 12, t: 20, b: 20 };
  const W = rect.width - pad.l - pad.r;
  const groupW = W / 7;
  const barW = Math.max(2, groupW / (numInsp + 1));

  // Сетка
  ctx.strokeStyle = '#1e2330'; ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const y = pad.t + ((H - pad.t - pad.b) / 3) * i;
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + W, y); ctx.stroke();
  }

  // Бары
  for (let dow = 0; dow < 7; dow++) {
    for (let idx = 0; idx < numInsp; idx++) {
      const cnt = weeklyData[idx].counts[dow] || 0;
      if (!cnt) continue;
      const ratio = cnt / max;
      const bH = ratio * (H - pad.t - pad.b);
      const x = pad.l + dow * groupW + (idx + 0.5) * (groupW / (numInsp + 1));
      const y = H - pad.b - bH;
      ctx.fillStyle = INSP_COLORS[idx] + 'cc';
      ctx.fillRect(x, y, barW, bH);
    }
    // X-label
    ctx.fillStyle = dow >= 5 ? '#f0a030' : '#4a5268';
    ctx.font = '8.5px JetBrains Mono'; ctx.textAlign = 'center';
    ctx.fillText(dowNames[dow], pad.l + dow * groupW + groupW / 2, H - pad.b + 12);
  }

  // Легенда инспекторов
  weeklyData.slice(0, numInsp).forEach((d, idx) => {
    ctx.fillStyle = INSP_COLORS[idx];
    ctx.fillRect(pad.l + idx * 90, 4, 8, 8);
    ctx.fillStyle = '#6b7590'; ctx.font = '8.5px Inter Tight'; ctx.textAlign = 'left';
    ctx.fillText(shortify(d.name.split(' ')[0], 12), pad.l + idx * 90 + 11, 12);
  });
}

// ── Таблица инспекторов ──
function renderInspectorTable(tableId, topInspectors) {
  const tbody = document.querySelector(`#${tableId} tbody`);
  if (!tbody || !topInspectors) return;
  tbody.innerHTML = '';
  const total = topInspectors.reduce((s, d) => s + d.total, 0);
  topInspectors.slice(0, 20).forEach((insp, idx) => {
    const pct = total ? ((insp.total / total) * 100).toFixed(1) : 0;
    const rankClass = idx === 0 ? 'rank-1' : idx === 1 ? 'rank-2' : idx === 2 ? 'rank-3' : 'rank-n';
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span class="rank-badge ${rankClass}">${idx + 1}</span></td>
      <td class="col-name">${esc(insp.name || '—')}</td>
      <td class="num">${insp.total.toLocaleString('ru')}</td>
      <td class="num" style="color:var(--text-muted)">${pct}%</td>
      <td class="num">—</td>
    `;
    tbody.appendChild(tr);
  });

  // Если нет данных
  if (!topInspectors.length) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:16px;font-family:var(--mono)">Нет данных</td></tr>`;
  }
}

// (Старый обработчик data-hw удалён — наработка по часам теперь рендерится через drawHourlyChartV2)

// Кэш кластеров (для заголовка модалки) + попап со всеми нарушениями объекта (п.2)
let _clustersCache = [];

const _statusLabels = {
  violation: 'На устранении', critical: 'Критическое', closed: 'Снято с контроля',
  pending: 'Ожидание', unknown: 'Без статуса',
};

async function openClusterModal(cid) {
  const modal = document.getElementById('cluster-modal');
  const body = document.getElementById('cluster-modal-body');
  const titleEl = document.getElementById('cluster-modal-title');
  if (!modal || !body) return;

  const cl = _clustersCache.find(c => c.id === cid);
  if (titleEl) titleEl.textContent = cl && cl.sample_address ? cl.sample_address : `Объект #${cid}`;
  body.innerHTML = '<div class="cls-empty">Загрузка…</div>';
  modal.style.display = 'flex';

  try {
    const data = await api(`/api/objects/inferred-clusters/${cid}/violations?limit=200`);
    const items = data.violations || [];
    if (!items.length) {
      body.innerHTML = '<div class="cls-empty">Нет нарушений</div>';
      return;
    }
    body.innerHTML = `
      <div class="cm-count">Всего нарушений: <b>${data.count}</b></div>
      <div class="cm-list">
        ${items.map(v => `
          <div class="cm-item">
            <div class="cm-item-head">
              <span class="cm-status cm-status-${v.status}">${_statusLabels[v.status] || v.status}</span>
              ${v.survey_date ? `<span class="cm-date">${esc(v.survey_date)}</span>` : ''}
            </div>
            <div class="cm-violation">${esc(v.violation || 'Нарушение не указано')}</div>
            <div class="cm-row"><span class="cm-label">Место:</span> ${esc(v.address || '—')}</div>
            <div class="cm-row"><span class="cm-label">Балансодержатель:</span> ${esc(v.balance_holder || '—')}</div>
            <div class="cm-row"><span class="cm-label">Координаты:</span>
              ${v.lat != null && v.lon != null
                ? `<span class="cm-coords">${v.lat.toFixed(5)}, ${v.lon.toFixed(5)}</span>`
                : '—'}
            </div>
          </div>`).join('')}
      </div>`;
  } catch (e) {
    body.innerHTML = '<div class="cls-empty">Не удалось загрузить</div>';
  }
}

function closeClusterModal() {
  const modal = document.getElementById('cluster-modal');
  if (modal) modal.style.display = 'none';
}


async function renderRichAggregates() {
  const q = buildQuery({}, {useViewportBbox: true});

  // Балансодержатели — полный список со скроллом (от большего к меньшему)
  try {
    const bh = await api('/api/objects/agg/balance-holders?' + q + '&limit=500');
    renderScrollList('balance-holders-list', (bh.items || []), {
      countId: 'balance-holders-count',
      valueKey: 'total',
      metaFn: b => `активных ${b.active + b.critical} · снято ${b.closed} · просрочка ${b.overdue}`,
    });
  } catch (e) { /* silent */ }

  // Подрядчики — полный список
  try {
    const co = await api('/api/objects/agg/contractors?' + q + '&limit=500');
    renderScrollList('contractors-list', (co.items || []), {
      countId: 'contractors-count',
      valueKey: 'total',
      metaFn: c => `снято ${c.closed} · просрочка ${c.overdue} · закрытие ${c.close_rate}%`,
    });
  } catch (e) { /* silent */ }

  // Улицы — полный список
  try {
    const st = await api('/api/objects/agg/streets?' + q + '&limit=500');
    renderScrollList('streets-list', (st.items || []), {
      countId: 'streets-count',
      valueKey: 'total',
      metaFn: s => `активных ${s.active}`,
    });
  } catch (e) { /* silent */ }

  // Виртуальные объекты (DBSCAN кластеры) — таблица с полным адресом и кликом.
  try {
    const ic = await api('/api/objects/inferred-clusters?' + q + '&limit=20');
    _clustersCache = ic.clusters || [];
    const tbody = document.querySelector('#inferred-clusters-table tbody');
    if (tbody) {
      if (!_clustersCache.length) {
        tbody.innerHTML = '<tr><td colspan="4" style="text-align:center;color:var(--text-muted);padding:20px">Нет данных</td></tr>';
      } else {
        tbody.innerHTML = _clustersCache.map(c => {
          const addr = c.sample_address || `Объект #${c.id}`;
          const type = c.top_type ? `<span class="cluster-type">${esc(c.top_type)}</span>` : '';
          const active = c.count - (c.overdue || 0);
          return `
            <tr class="cluster-row" data-cid="${c.id}" title="Нажмите, чтобы увидеть все нарушения">
              <td class="col-name">
                <div class="cluster-addr">${esc(addr)}</div>
                ${type}
              </td>
              <td class="num">${c.count}</td>
              <td class="num">${active}</td>
              <td class="num">${c.overdue || 0}</td>
            </tr>`;
        }).join('');
        // Клик по строке → попап со всеми нарушениями объекта
        tbody.querySelectorAll('.cluster-row').forEach(tr => {
          tr.addEventListener('click', () => openClusterModal(parseInt(tr.dataset.cid, 10)));
        });
      }
    }
  } catch (e) { /* silent */ }

  // Инспекторы — полный список со скроллом
  try {
    const idata = await api('/api/objects/agg/inspector-activity?' + buildQuery() + '&limit=500');
    renderScrollList('responsibles-list', (idata.top_inspectors || []), {
      countId: 'responsibles-count',
      valueKey: 'total',
      metaFn: i => `снято ${i.closed} · активных ${i.active}`,
    });
  } catch (e) { /* silent */ }

  // Co-occurrence — таблица
  try {
    const co = await api('/api/objects/cooccurrence?level=9');
    const rows = (co.pairs || []).slice(0, 15).map(p => [
      shortify(p.type_a, 80), shortify(p.type_b, 80),
      `<b>${p.lift.toFixed(2)}×</b>`, p.cells_with_both,
    ]);
    renderTable('cooccurrence-table', rows, ['col-name', 'col-name', 'num', 'num']);
  } catch (e) { /* silent */ }
}

/**
 * Рендерит прокручиваемый ранжированный список (от большего к меньшему).
 * Виджет фиксированной высоты (CSS .scroll-list), список скроллится внутри.
 * @param {string} containerId — id контейнера
 * @param {Array} items — уже отсортированные элементы (бэкенд отдаёт по убыванию)
 * @param {Object} opts — { valueKey, metaFn, countId, nameKey }
 */
function renderScrollList(containerId, items, opts = {}) {
  const container = document.getElementById(containerId);
  if (!container) return;
  const valueKey = opts.valueKey || 'total';
  const nameKey = opts.nameKey || 'name';

  if (!items.length) {
    container.innerHTML = '<div class="cls-empty">нет данных</div>';
    if (opts.countId) {
      const c = document.getElementById(opts.countId);
      if (c) c.textContent = '0';
    }
    return;
  }

  // Счётчик в подзаголовке
  if (opts.countId) {
    const c = document.getElementById(opts.countId);
    if (c) c.textContent = items.length.toLocaleString('ru');
  }

  const maxVal = Math.max(...items.map(i => i[valueKey] || 0), 1);
  const sumVal = items.reduce((s, i) => s + (i[valueKey] || 0), 0) || 1;
  let html = '';
  items.forEach((item, idx) => {
    const val = item[valueKey] || 0;
    const pct = (val / maxVal) * 100;
    const name = item[nameKey] || '—';
    let meta = opts.metaFn ? opts.metaFn(item) : '';
    // Доля от общего (для виджетов разбивки) — показываем рядом со значением
    const sharePct = opts.showPct ? ` · ${(val / sumVal * 100).toFixed(1)}%` : '';
    const ratio = val / maxVal;
    html += `
      <div class="rank-row${idx < 3 ? ' top-3' : ''}">
        <div class="rank-pos">${idx + 1}</div>
        <div class="rank-body">
          <div class="rank-name" title="${esc(name)}">${esc(name)}</div>
          ${meta ? `<div class="rank-meta">${esc(meta)}</div>` : ''}
          <div class="rank-bar-track">
            <div class="rank-bar-fill" style="width:${pct}%;background:${scaleColor(ratio)}"></div>
          </div>
        </div>
        <div class="rank-value">${val.toLocaleString('ru')}<span class="rank-share">${sharePct}</span></div>
      </div>`;
  });
  container.innerHTML = html;
}

// ── Комбо «Эффективность устранения» (п.6): кольцо + bullet + тренд ──
// ── Сравнение периодов: вычисление диапазонов + рендер карточек дельт ──
let _pcPreset = 'week';

function _pcRanges(preset) {
  // Возвращает {a:[from,to], b:[from,to]} — A текущий, B предыдущий
  const fmt = (d) => d.toISOString().slice(0, 10);
  const now = new Date();
  if (preset === 'year') {
    const yA0 = new Date(now.getFullYear(), 0, 1), yA1 = new Date(now.getFullYear(), 11, 31);
    const yB0 = new Date(now.getFullYear() - 1, 0, 1), yB1 = new Date(now.getFullYear() - 1, 11, 31);
    return { a: [fmt(yA0), fmt(yA1)], b: [fmt(yB0), fmt(yB1)], la: `${yA0.getFullYear()}`, lb: `${yB0.getFullYear()}` };
  }
  if (preset === 'quarter') {
    const q = Math.floor(now.getMonth() / 3);
    const aA0 = new Date(now.getFullYear(), q * 3, 1), aA1 = new Date(now.getFullYear(), q * 3 + 3, 0);
    const pq = q - 1 < 0 ? 3 : q - 1;
    const py = q - 1 < 0 ? now.getFullYear() - 1 : now.getFullYear();
    const bB0 = new Date(py, pq * 3, 1), bB1 = new Date(py, pq * 3 + 3, 0);
    return { a: [fmt(aA0), fmt(aA1)], b: [fmt(bB0), fmt(bB1)], la: `Q${q+1} ${aA0.getFullYear()}`, lb: `Q${pq+1} ${py}` };
  }
  if (preset === 'week') {
    // Текущая неделя (Пн–Вс) vs прошлая неделя
    const day = now.getDay() || 7;  // Пн=1..Вс=7
    const aMon = new Date(now); aMon.setDate(now.getDate() - day + 1);
    const aSun = new Date(aMon); aSun.setDate(aMon.getDate() + 6);
    const bMon = new Date(aMon); bMon.setDate(aMon.getDate() - 7);
    const bSun = new Date(aMon); bSun.setDate(aMon.getDate() - 1);
    const d2 = (d) => `${d.getDate().toString().padStart(2,'0')}.${(d.getMonth()+1).toString().padStart(2,'0')}`;
    return { a: [fmt(aMon), fmt(aSun)], b: [fmt(bMon), fmt(bSun)],
      la: `${d2(aMon)}–${d2(aSun)}`, lb: `${d2(bMon)}–${d2(bSun)}` };
  }
  // month
  const mA0 = new Date(now.getFullYear(), now.getMonth(), 1), mA1 = new Date(now.getFullYear(), now.getMonth() + 1, 0);
  const mB0 = new Date(now.getFullYear(), now.getMonth() - 1, 1), mB1 = new Date(now.getFullYear(), now.getMonth(), 0);
  const mon = ['Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек'];
  return { a: [fmt(mA0), fmt(mA1)], b: [fmt(mB0), fmt(mB1)], la: `${mon[mA0.getMonth()]} ${mA0.getFullYear()}`, lb: `${mon[mB0.getMonth()]} ${mB0.getFullYear()}` };
}

async function renderPeriodCompare() {
  const container = document.getElementById('pc-cards');
  const sub = document.getElementById('pc-subtitle');
  if (!container) return;
  const r = _pcRanges(_pcPreset);
  if (sub) sub.textContent = `${r.la} в сравнении с ${r.lb}`;
  let data;
  try {
    data = await api(`/api/objects/agg/period-compare?a_from=${r.a[0]}&a_to=${r.a[1]}&b_from=${r.b[0]}&b_to=${r.b[1]}`);
  } catch (e) {
    container.innerHTML = '<div class="cls-empty">Не удалось загрузить сравнение</div>';
    return;
  }
  const a = data.period_a, d = data.deltas;
  // Метрики: для total/closed рост = хорошо (зелёный); для critical/overdue рост = плохо (красный)
  const metrics = [
    { key: 'total', label: 'Выявлено всего', val: a.total, goodUp: true },
    { key: 'closed', label: 'Снято с контроля', val: a.closed, goodUp: true },
    { key: 'close_rate', label: 'Доля устранения', val: a.close_rate, suffix: '%', goodUp: true },
    { key: 'active', label: 'На контроле', val: a.active, goodUp: false },
    { key: 'critical', label: 'Критические', val: a.critical, goodUp: false },
    { key: 'overdue', label: 'Просрочено', val: a.overdue, goodUp: false },
  ];
  container.innerHTML = metrics.map(m => {
    const dd = d[m.key] || { abs: 0, pct: 0 };
    const up = dd.abs > 0, down = dd.abs < 0, flat = dd.abs === 0;
    // хорошо ли это изменение?
    const good = flat ? null : ((up && m.goodUp) || (down && !m.goodUp));
    const arrow = flat ? '→' : (up ? '↑' : '↓');
    const cls = flat ? 'pc-flat' : (good ? 'pc-good' : 'pc-bad');
    const sign = dd.pct > 0 ? '+' : '';
    return `
      <div class="pc-card">
        <div class="pc-label">${m.label}</div>
        <div class="pc-value">${m.val.toLocaleString('ru')}${m.suffix || ''}</div>
        <div class="pc-delta ${cls}">
          <span class="pc-arrow">${arrow}</span>
          <span>${sign}${dd.pct}%</span>
          <span class="pc-abs">(${sign}${dd.abs.toLocaleString('ru')}${m.suffix || ''})</span>
        </div>
      </div>`;
  }).join('');
}

// Обработчик пресетов сравнения периодов
document.querySelectorAll('.wtab[data-pc]').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.wtab[data-pc]').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    _pcPreset = btn.dataset.pc;
    renderPeriodCompare();
  });
});

// ── Математические модели: нормализация, рецидив, методика ──
async function renderIndexModels() {
  const container = document.getElementById('index-models');
  if (!container) return;
  let m;
  try {
    m = await api('/api/objects/agg/index-models?' + buildQuery());
  } catch (e) {
    container.innerHTML = '<div class="cls-empty">Не удалось рассчитать модели</div>';
    return;
  }

  // Модель 1 — z-оценки по округам
  const m1 = m.model_1 || {};
  const m1rows = (m1.districts || []).map(d => {
    const zColor = d.z_score > 0.5 ? '#2dba6e' : d.z_score < -0.5 ? '#e84040' : '#8a93a6';
    const barW = Math.min(100, Math.abs(d.z_score) * 35);
    const dir = d.z_score >= 0 ? 'right' : 'left';
    return `
      <div class="mz-row">
        <div class="mz-code">${esc(d.code || '—')}</div>
        <div class="mz-track">
          <div class="mz-center"></div>
          <div class="mz-bar" style="${dir}:50%;width:${barW/2}%;background:${zColor}"></div>
        </div>
        <div class="mz-z" style="color:${zColor}">${d.z_score > 0 ? '+' : ''}${d.z_score}</div>
        <div class="mz-rate">${d.close_rate}%</div>
      </div>`;
  }).join('');

  // Модель 2 — рецидив точек
  const m2 = m.model_2 || {};
  const maxR = Math.max(...(m2.points || []).map(p => p.recidivism_score), 1);
  const m2rows = (m2.points || []).map(p => {
    const w = (p.recidivism_score / maxR) * 100;
    return `
      <div class="mr-row" title="${esc(p.address || '')}">
        <div class="mr-addr">${esc(p.address || 'Точка #' + p.cluster_id)}</div>
        <div class="mr-bar-track"><div class="mr-bar-fill" style="width:${w}%"></div></div>
        <div class="mr-meta"><b>${p.recidivism_score}</b> · ${p.count} наруш. (${p.active} акт.)</div>
      </div>`;
  }).join('');

  // Модель 3 — методика весов
  const m3 = m.model_3 || {};
  const m3rows = (m3.weights_rationale || []).map(w => `
    <div class="mw-row">
      <div class="mw-weight">${w.weight}%</div>
      <div class="mw-body">
        <div class="mw-factor">${esc(w.factor)}</div>
        <div class="mw-why">${esc(w.why)}</div>
      </div>
    </div>`).join('');

  container.innerHTML = `
    <div class="model-card">
      <div class="model-card-title">${esc(m1.title || '')}</div>
      <div class="model-card-method">${esc(m1.method || '')}</div>
      <div class="model-card-body">
        ${m1rows || '<div class="cls-empty">Недостаточно округов с данными (нужно ≥2)</div>'}
      </div>
      <div class="model-card-hint">${esc(m1.interpretation || '')}</div>
    </div>
    <div class="model-card">
      <div class="model-card-title">${esc(m2.title || '')}</div>
      <div class="model-card-method">${esc(m2.method || '')}</div>
      <div class="model-card-body model-scroll">
        ${m2rows || '<div class="cls-empty">Нет повторяющихся точек</div>'}
      </div>
      <div class="model-card-hint">${esc(m2.interpretation || '')}</div>
    </div>
    <div class="model-card">
      <div class="model-card-title">${esc(m3.title || '')}</div>
      <div class="model-card-method">${esc(m3.method || '')}</div>
      <div class="model-card-body">${m3rows}</div>
      <div class="model-card-hint">Веса подобраны экспертно исходя из приоритетов городского надзора</div>
    </div>`;
}

// «Индекс благополучия города» — сводный коэффициент + 4 субиндекса с формулами.
// Раскрывает методику расчёта (важно для защиты: свой методологический вклад).
async function renderWellbeingIndex() {
  const container = document.getElementById('wellbeing-index');
  if (!container) return;
  let data;
  try {
    data = await api('/api/objects/agg/wellbeing-index?' + buildQuery());
  } catch (e) {
    container.innerHTML = '<div class="cls-empty">Не удалось рассчитать индекс</div>';
    return;
  }

  const composite = data.composite || 0;
  const frac = Math.max(0, Math.min(composite / 100, 1));
  // цвет сводного индекса по уровню
  const ringColor = composite >= 80 ? '#2dba6e'
    : composite >= 60 ? '#7dd13f'
    : composite >= 40 ? '#f0a83a' : '#e84040';

  const subs = (data.indices || []).map(ix => {
    const w = Math.max(0, Math.min(ix.value / 100, 1));
    const col = ix.value >= 70 ? '#2dba6e' : ix.value >= 45 ? '#f0a83a' : '#e84040';
    return `
      <div class="wb-sub">
        <div class="wb-sub-head">
          <span class="wb-sub-label">${esc(ix.label)}</span>
          <span class="wb-sub-val" style="color:${col}">${ix.value}</span>
        </div>
        <div class="wb-sub-track"><div class="wb-sub-fill" style="width:${w*100}%;background:${col}"></div></div>
        <div class="wb-sub-formula">
          <span class="wb-weight">вес ${ix.weight}%</span>
          <span class="wb-formula-text">${esc(ix.formula)} = <b>${esc(ix.detail)}</b></span>
        </div>
        <div class="wb-sub-hint">${esc(ix.hint)}</div>
      </div>`;
  }).join('');

  container.innerHTML = `
    <div class="wb-top">
      <div class="wb-gauge">
        <svg viewBox="0 0 120 120" class="wb-gauge-svg">
          <circle cx="60" cy="60" r="50" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="12"/>
          <circle cx="60" cy="60" r="50" fill="none" stroke="${ringColor}" stroke-width="12"
            stroke-linecap="round" stroke-dasharray="${frac * 314} 314"
            transform="rotate(-90 60 60)"/>
        </svg>
        <div class="wb-gauge-center">
          <div class="wb-gauge-num" style="color:${ringColor}">${composite}</div>
          <div class="wb-gauge-grade">${esc(data.grade || '')}</div>
        </div>
      </div>
      <div class="wb-explain">
        <div class="wb-explain-title">Сводный индекс благополучия</div>
        <div class="wb-explain-text">
          Интегральная оценка состояния городской среды по данным ОАТИ (0–100).
          Считается как взвешенная сумма четырёх субиндексов:
        </div>
        <div class="wb-explain-formula">
          W = 0.40·Устранение + 0.25·Оперативность + 0.20·Безопасность + 0.15·Покрытие
        </div>
      </div>
    </div>
    <div class="wb-subs">${subs}</div>`;
}

// (renderEfficiencyCombo / drawEfficiencyRing удалены — заменены индексом благополучия)
function _unused_drawEfficiencyRing(canvasId, pct) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const size = 150;
  canvas.width = size * dpr; canvas.height = size * dpr;
  canvas.style.width = size + 'px'; canvas.style.height = size + 'px';
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, size, size);
  const cx = size / 2, cy = size / 2, r = 58, lw = 14;
  // фон-кольцо
  ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(255,255,255,0.06)'; ctx.lineWidth = lw; ctx.stroke();
  // заполнение по палитре
  const frac = Math.max(0, Math.min(pct / 100, 1));
  const start = -Math.PI / 2;
  const end = start + frac * Math.PI * 2;
  ctx.beginPath(); ctx.arc(cx, cy, r, start, end);
  ctx.strokeStyle = scaleColor(frac); ctx.lineWidth = lw; ctx.lineCap = 'round'; ctx.stroke();
  // число в центре
  ctx.fillStyle = '#e8eaf0'; ctx.font = '700 28px JetBrains Mono';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText(`${pct.toFixed(1)}%`, cx, cy - 4);
  ctx.fillStyle = '#8a93a6'; ctx.font = '500 10px Inter Tight';
  ctx.fillText('устранено', cx, cy + 16);
}

// Простой спарклайн (линия тренда) в цвете палитры
function drawSparkline(canvasId, series) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !series || !series.length) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 30) { requestAnimationFrame(() => drawSparkline(canvasId, series)); return; }
  const H = 48;
  canvas.width = rect.width * dpr; canvas.height = H * dpr;
  canvas.style.height = H + 'px';
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H);
  const max = Math.max(...series, 1), min = Math.min(...series, 0);
  const pad = 4;
  const W = rect.width - pad * 2;
  const step = series.length > 1 ? W / (series.length - 1) : 0;
  const yOf = v => pad + (1 - (v - min) / (max - min || 1)) * (H - pad * 2);
  // заливка под линией
  ctx.beginPath();
  ctx.moveTo(pad, H - pad);
  series.forEach((v, i) => ctx.lineTo(pad + i * step, yOf(v)));
  ctx.lineTo(pad + (series.length - 1) * step, H - pad);
  ctx.closePath();
  ctx.fillStyle = toRgba(scaleColor(0.7), 0.15); ctx.fill();
  // линия
  ctx.beginPath();
  series.forEach((v, i) => { const x = pad + i * step, y = yOf(v); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.strokeStyle = scaleColor(0.8); ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.stroke();
  // последняя точка
  const lx = pad + (series.length - 1) * step, ly = yOf(series[series.length - 1]);
  ctx.beginPath(); ctx.arc(lx, ly, 3, 0, Math.PI * 2);
  ctx.fillStyle = scaleColor(0.9); ctx.fill();
}

// ── Переключаемая диаграмма статусов: кольцо ↔ столбцы (Блок 6) ──
let _statusChartData = [];
let _statusChartType = 'donut';  // 'donut' | 'bars'

function renderStatusChart() {
  const wrap = document.getElementById('donut-status-wrap');
  const barsCanvas = document.getElementById('status-bars');
  if (_statusChartType === 'donut') {
    if (wrap) wrap.style.display = '';
    if (barsCanvas) barsCanvas.style.display = 'none';
    drawDonut('donut-status', 'donut-status-legend', _statusChartData);
  } else {
    if (wrap) wrap.style.display = 'none';
    if (barsCanvas) barsCanvas.style.display = '';
    drawStatusBars('status-bars', _statusChartData);
  }
}

// Вертикальные столбцы статусов (альтернатива кольцу)
function drawStatusBars(canvasId, data) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const filtered = data.filter(d => d.value > 0);
  if (!filtered.length) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 50) { requestAnimationFrame(() => drawStatusBars(canvasId, data)); return; }
  const H = 170;
  canvas.style.height = H + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H);

  const pad = { l: 8, r: 8, t: 10, b: 42 };
  const W = rect.width - pad.l - pad.r;
  const chartH = H - pad.t - pad.b;
  const max = Math.max(...filtered.map(d => d.value), 1);
  const n = filtered.length;
  const gap = 10;
  const barW = Math.min(46, (W - gap * (n - 1)) / n);
  const totalW = barW * n + gap * (n - 1);
  let x = pad.l + (W - totalW) / 2;

  function roundTop(x, y, w, h, r) {
    r = Math.min(r, w / 2, h);
    ctx.beginPath();
    ctx.moveTo(x, y + h);
    ctx.lineTo(x, y + r);
    ctx.arcTo(x, y, x + r, y, r);
    ctx.lineTo(x + w - r, y);
    ctx.arcTo(x + w, y, x + w, y + r, r);
    ctx.lineTo(x + w, y + h);
    ctx.closePath();
  }

  filtered.forEach(d => {
    const bh = Math.max((d.value / max) * chartH, 2);
    const y = pad.t + chartH - bh;
    const grad = ctx.createLinearGradient(0, y, 0, y + bh);
    grad.addColorStop(0, d.color);
    grad.addColorStop(1, d.color + '88');
    ctx.fillStyle = grad;
    roundTop(x, y, barW, bh, 4); ctx.fill();
    // значение над столбцом
    ctx.fillStyle = '#e8eaf0'; ctx.font = '600 11px JetBrains Mono';
    ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
    ctx.fillText(d.value.toLocaleString('ru'), x + barW / 2, y - 3);
    // подпись снизу (короткая, в 2 строки если надо)
    ctx.fillStyle = '#8a93a6'; ctx.font = '500 9px Inter Tight';
    ctx.textBaseline = 'top';
    const words = d.label.split(' ');
    let line = '', ly = pad.t + chartH + 6;
    words.forEach(w => {
      const test = line ? line + ' ' + w : w;
      if (ctx.measureText(test).width > barW + gap && line) {
        ctx.fillText(line, x + barW / 2, ly); ly += 11; line = w;
      } else line = test;
    });
    ctx.fillText(line, x + barW / 2, ly);
    x += barW + gap;
  });
}

function drawDonut(canvasId, legendId, data) {
  const canvas = document.getElementById(canvasId);
  const legend = document.getElementById(legendId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const size = 130;
  canvas.width = size * dpr; canvas.height = size * dpr;
  canvas.style.width = size + 'px'; canvas.style.height = size + 'px';
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, size, size);

  const total = data.reduce((s, d) => s + (d.value || 0), 0);
  if (!total) {
    ctx.fillStyle = '#4a5268'; ctx.font = '10px JetBrains Mono';
    ctx.textAlign = 'center'; ctx.fillText('Нет данных', size/2, size/2);
    return;
  }

  const cx = size / 2, cy = size / 2, r = 54, ri = 34;
  let angle = -Math.PI / 2;
  const gap = 0.018;

  // Внешнее «гало» — едва заметное свечение под сегментами
  ctx.save();
  ctx.shadowColor = 'rgba(78,158,255,0.18)';
  ctx.shadowBlur = 12;
  ctx.beginPath();
  ctx.arc(cx, cy, r + 1, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(78,158,255,0.0)';
  ctx.lineWidth = 0;
  ctx.stroke();
  ctx.restore();

  for (const seg of data) {
    if (!seg.value) continue;
    const sweep = (seg.value / total) * (Math.PI * 2) - gap;

    // Градиент по сегменту (от насыщенного к чуть прозрачному)
    const midA = angle + sweep / 2;
    const x1 = cx + Math.cos(midA) * ri;
    const y1 = cy + Math.sin(midA) * ri;
    const x2 = cx + Math.cos(midA) * r;
    const y2 = cy + Math.sin(midA) * r;
    const grad = ctx.createLinearGradient(x1, y1, x2, y2);
    grad.addColorStop(0, seg.color + 'cc');
    grad.addColorStop(1, seg.color);

    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(angle + gap/2) * ri, cy + Math.sin(angle + gap/2) * ri);
    ctx.arc(cx, cy, r, angle + gap/2, angle + sweep);
    ctx.arc(cx, cy, ri, angle + sweep, angle + gap/2, true);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
    angle += sweep + gap;
  }

  // Центральный круг с лёгкой подсветкой
  const centerGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, ri);
  centerGrad.addColorStop(0, '#1a1f28');
  centerGrad.addColorStop(1, '#0f1218');
  ctx.fillStyle = centerGrad;
  ctx.beginPath(); ctx.arc(cx, cy, ri - 2, 0, Math.PI*2); ctx.fill();

  // Тонкое кольцо границы центра
  ctx.strokeStyle = 'rgba(78,158,255,0.15)';
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.arc(cx, cy, ri - 2, 0, Math.PI*2); ctx.stroke();

  ctx.fillStyle = '#e8eaf0'; ctx.font = 'bold 16px JetBrains Mono';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText(total.toLocaleString('ru'), cx, cy - 4);
  ctx.fillStyle = '#6b7590'; ctx.font = '9px JetBrains Mono';
  ctx.fillText('ВСЕГО', cx, cy + 12);

  // Легенда
  if (legend) {
    legend.innerHTML = data.filter(d => d.value > 0).map(d => {
      const pct = ((d.value / total) * 100).toFixed(1);
      return `<div class="donut-legend-item">
        <div class="donut-legend-dot" style="background:${d.color}"></div>
        <span class="donut-legend-label">${esc(d.label)}</span>
        <span class="donut-legend-val">${d.value.toLocaleString('ru')}</span>
        <span class="donut-legend-pct">${pct}%</span>
      </div>`;
    }).join('');
  }
}


// Преобразует цвет (rgb(r,g,b) или #hex) в rgba с заданной альфой.
// Нужен чтобы делать полупрозрачные градиенты независимо от формата палитры.
function toRgba(color, alpha) {
  if (!color) return `rgba(120,120,120,${alpha})`;
  const s = String(color).trim();
  // rgb(r, g, b)
  const m = s.match(/rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)/i);
  if (m) return `rgba(${m[1]},${m[2]},${m[3]},${alpha})`;
  // #rrggbb или #rgb
  let hex = s.replace('#', '');
  if (hex.length === 3) hex = hex.split('').map(c => c + c).join('');
  if (hex.length === 6) {
    const r = parseInt(hex.slice(0, 2), 16);
    const g = parseInt(hex.slice(2, 4), 16);
    const b = parseInt(hex.slice(4, 6), 16);
    return `rgba(${r},${g},${b},${alpha})`;
  }
  return s;  // уже rgba или именованный — отдаём как есть
}

function drawHBar(canvasId, data) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 50) {
    requestAnimationFrame(() => drawHBar(canvasId, data));
    return;
  }
  const rowH = 30;  // выше строки — воздух между барами
  const targetH = Math.max(80, data.length * rowH + 10);
  canvas.style.height = targetH + 'px';
  canvas.width = rect.width * dpr;
  canvas.height = targetH * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, targetH);
  if (!data.length) {
    ctx.fillStyle = '#4a5268'; ctx.font = '11px JetBrains Mono';
    ctx.fillText('Нет данных', 10, 24);
    return;
  }
  const labelW = 175;
  const pad = { l: labelW, r: 70, t: 5, b: 5 };
  const W = rect.width - pad.l - pad.r;
  const H = targetH - pad.t - pad.b;
  const max = Math.max(...data.map(d => d.value));
  const totalSum = data.reduce((s, d) => s + d.value, 0) || 1;
  const barH = Math.min(16, H / data.length - 8);
  const radius = barH / 2;

  // helper: скруглённый прямоугольник
  function roundRect(x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  data.forEach((d, i) => {
    const rowTop = pad.t + i * (H / data.length);
    const y = rowTop + (H / data.length - barH) / 2;
    const w = Math.max((d.value / max) * W, barH);  // не меньше высоты (чтобы скругление не схлопывалось)
    const ratio = max > 0 ? d.value / max : 0;
    const barColor = d.color || scaleColor(ratio);

    // Трек (фон бара) — едва заметный
    ctx.fillStyle = 'rgba(255,255,255,0.04)';
    roundRect(pad.l, y, W, barH, radius); ctx.fill();

    // Заливка с градиентом палитры. barColor может быть rgb(...) или #hex,
    // поэтому не клеим 'cc' (это валидно только для hex). Делаем градиент
    // через прозрачную копию: helper toRgba справляется с обоими форматами.
    const grad = ctx.createLinearGradient(pad.l, 0, pad.l + w, 0);
    grad.addColorStop(0, toRgba(barColor, 0.8));
    grad.addColorStop(1, toRgba(barColor, 1));
    ctx.fillStyle = grad;
    roundRect(pad.l, y, w, barH, radius); ctx.fill();

    // Подпись слева
    ctx.fillStyle = '#c2c8d4'; ctx.font = '500 11px Inter Tight';
    ctx.textBaseline = 'middle'; ctx.textAlign = 'right';
    ctx.fillText(shortify(d.label, 26), pad.l - 10, y + barH / 2);

    // Значение + процент справа
    const pct = (d.value / totalSum * 100).toFixed(0);
    ctx.textAlign = 'left';
    ctx.fillStyle = '#e8eaf0'; ctx.font = '600 11px JetBrains Mono';
    const valStr = d.value.toLocaleString('ru');
    ctx.fillText(valStr, pad.l + w + 8, y + barH / 2);
    const valW = ctx.measureText(valStr).width;
    ctx.fillStyle = '#5a6378'; ctx.font = '500 9px JetBrains Mono';
    ctx.fillText(`${pct}%`, pad.l + w + 8 + valW + 5, y + barH / 2);
  });
}

function drawTimeline(canvasId, data, mode, split) {
  mode = mode || 'stacked';
  split = split || 'status';
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 50) {
    requestAnimationFrame(() => drawTimeline(canvasId, data, mode, split));
    return;
  }
  const H_TOTAL = 160;
  canvas.style.height = H_TOTAL + 'px';
  canvas.width = rect.width * dpr; canvas.height = H_TOTAL * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, H_TOTAL);
  if (!data || !data.length) {
    ctx.fillStyle = '#4a5268'; ctx.font = '11px JetBrains Mono';
    ctx.textAlign = 'center';
    ctx.fillText('Нет данных с датами', rect.width / 2, H_TOTAL / 2);
    return;
  }
  const pad = { l: 42, r: 16, t: 12, b: 24 };
  const W = rect.width - pad.l - pad.r;
  const H = H_TOTAL - pad.t - pad.b;

  // Серии и их цвета зависят от выбранной разбивки:
  // status   — активные (красный) / снято (зелёный)
  // presence — с нарушением (оранжевый) / без нарушения (синий)
  let keys, colorMap, legendLabels;
  if (split === 'presence') {
    keys = ['without_violation', 'with_violation'];
    colorMap = { with_violation: '#f0843a', without_violation: '#3a8aff' };
    legendLabels = { with_violation: 'с нарушением', without_violation: 'без нарушения' };
  } else {
    keys = ['closed', 'active'];
    colorMap = { active: '#e84040', closed: '#2dba6e' };
    legendLabels = { active: 'активные', closed: 'снято с контроля' };
  }
  // total для нормализации — сумма видимых серий (а не общий total, который мог
  // включать статусы не попавшие в разбивку)
  data.forEach(d => { d._vis = keys.reduce((s, k) => s + (d[k] || 0), 0); });
  const max = Math.max(1, ...data.map(d => d._vis));

  // Сетка — точечная, edge-to-edge
  ctx.strokeStyle = 'rgba(255,255,255,0.05)';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.t + (H / 4) * i;
    ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(pad.l + W, y);
    if (i === 4) {
      ctx.strokeStyle = 'rgba(255,255,255,0.12)';
    } else {
      ctx.setLineDash([2, 3]);
      ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    }
    ctx.stroke();
    ctx.setLineDash([]);
    // Подписи оси Y
    ctx.fillStyle = '#4a5268';
    ctx.font = '9px JetBrains Mono';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.fillText(Math.round(max * (1 - i / 4)).toLocaleString('ru'), pad.l - 8, y);
  }

  if (mode === 'line') {
    const pts = data.map((d, i) => ({
      x: pad.l + (W / data.length) * i + (W / data.length) / 2,
      y: pad.t + H - (d._vis / max) * H,
      v: d._vis,
    }));
    // Область под кривой с градиентом
    ctx.beginPath();
    ctx.moveTo(pts[0].x, pad.t + H);
    pts.forEach(p => ctx.lineTo(p.x, p.y));
    ctx.lineTo(pts[pts.length - 1].x, pad.t + H);
    ctx.closePath();
    const aGrad = ctx.createLinearGradient(0, pad.t, 0, pad.t + H);
    aGrad.addColorStop(0, 'rgba(78,158,255,0.32)');
    aGrad.addColorStop(0.5, 'rgba(78,158,255,0.12)');
    aGrad.addColorStop(1, 'rgba(78,158,255,0.0)');
    ctx.fillStyle = aGrad; ctx.fill();

    // Линия
    ctx.beginPath();
    pts.forEach((p, i) => i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y));
    ctx.strokeStyle = '#4e9eff';
    ctx.lineWidth = 2;
    ctx.lineJoin = 'round';
    ctx.shadowColor = 'rgba(78,158,255,0.5)';
    ctx.shadowBlur = 6;
    ctx.stroke();
    ctx.shadowBlur = 0;

    // Точки
    pts.forEach(p => {
      ctx.beginPath(); ctx.arc(p.x, p.y, 3.5, 0, Math.PI*2);
      ctx.fillStyle = '#4e9eff'; ctx.fill();
      ctx.beginPath(); ctx.arc(p.x, p.y, 1.5, 0, Math.PI*2);
      ctx.fillStyle = '#0d0f14'; ctx.fill();
    });
  } else {
    // Stacked bars: ограничиваем ширину бара и центрируем группу, чтобы при
    // малом числе периодов бар не растягивался в «пустой прямоугольник» (п.4).
    const slot = W / data.length;
    const barW = Math.min(64, Math.max(3, slot - 14));
    data.forEach((d, i) => {
      const x = pad.l + slot * i + (slot - barW) / 2;
      let yBase = pad.t + H;
      let totalH = 0;
      for (const k of keys) {
        const v = d[k] || 0; if (!v) continue;
        const h = (v / max) * H;
        const grad = ctx.createLinearGradient(0, yBase - h, 0, yBase);
        grad.addColorStop(0, colorMap[k]);
        grad.addColorStop(1, colorMap[k] + 'cc');
        ctx.fillStyle = grad;
        ctx.fillRect(x, yBase - h, barW, h);
        yBase -= h;
        totalH += h;
      }
      if (totalH > 0) {
        ctx.fillStyle = 'rgba(255,255,255,0.12)';
        ctx.fillRect(x, pad.t + H - totalH, barW, 1);
        // Значение итога над столбцом — заполняет «пустоту» полезным числом
        ctx.fillStyle = '#c2c8d4'; ctx.font = '600 10px JetBrains Mono';
        ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
        ctx.fillText(d._vis.toLocaleString('ru'), x + barW / 2, pad.t + H - totalH - 4);
      }
    });
    // Накопительная линия-тренд поверх стека (разноплановость, п.4) — в палитре
    if (data.length > 1) {
      const lpts = data.map((d, i) => ({
        x: pad.l + slot * i + slot / 2,
        y: pad.t + H - (d._vis / max) * H,
      }));
      ctx.beginPath();
      lpts.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
      ctx.strokeStyle = toRgba(scaleColor(0.85), 0.9);
      ctx.lineWidth = 2; ctx.lineJoin = 'round';
      ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
      lpts.forEach(p => {
        ctx.beginPath(); ctx.arc(p.x, p.y, 2.5, 0, Math.PI * 2);
        ctx.fillStyle = scaleColor(0.9); ctx.fill();
      });
    }
  }

  // X-подписи
  const step = Math.ceil(data.length / 10);
  ctx.fillStyle = '#6b7590';
  ctx.font = '9px JetBrains Mono';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  data.forEach((d, i) => {
    if (i % step !== 0) return;
    const x = pad.l + (W / data.length) * i + (W / data.length) / 2;
    const dt = new Date(d.period);
    if (!isNaN(dt)) {
      const dd = dt.getDate().toString().padStart(2, '0');
      const mm = (dt.getMonth() + 1).toString().padStart(2, '0');
      const yy = dt.getFullYear() % 100;
      // Дни → ДД.ММ, недели/месяцы → ММ.ГГ
      const lbl = _timelineBucket === 'day' ? `${dd}.${mm}` : `${mm}.${yy}`;
      ctx.fillText(lbl, x, pad.t + H + 8);
    }
  });

  // Компактная легенда в правом верхнем углу — что означают цвета при текущей разбивке
  let lx = pad.l + 4, ly = 4;
  ctx.textAlign = 'left'; ctx.textBaseline = 'top';
  ctx.font = '600 9px Inter Tight';
  for (const k of [...keys].reverse()) {
    ctx.fillStyle = colorMap[k];
    ctx.fillRect(lx, ly + 1, 9, 9);
    ctx.fillStyle = '#a0a9bc';
    const lbl = legendLabels[k];
    ctx.fillText(lbl, lx + 13, ly + 1);
    lx += 15 + ctx.measureText(lbl).width + 12;
  }
}

function renderTable(tableId, rows, colClasses) {
  const tbody = document.querySelector(`#${tableId} tbody`);
  if (!tbody) return;
  tbody.innerHTML = '';
  const colCount = colClasses.length || 4;
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="${colCount}" style="text-align:center;color:var(--text-muted);padding:20px">Нет данных</td></tr>`;
    return;
  }
  for (const row of rows) {
    const tr = document.createElement('tr');
    tr.innerHTML = row.map((v, i) => {
      const cls = colClasses[i] || '';
      // Если значение содержит HTML-тег — вставляем как есть
      const html = (typeof v === 'string' && v.includes('<')) ? v : esc(String(v));
      return `<td class="${cls}">${html}</td>`;
    }).join('');
    tbody.appendChild(tr);
  }
}

/* ════════════════ TOAST / LOADING ════════════════ */

// ── Перезагрузка данных ──
let reloadTimer = null;
function scheduleReload() {
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(reloadEverything, 250);
}

async function reloadEverything() {
  try {
    const stats = await api('/api/objects/stats?' + buildQuery());
    document.getElementById('stat-total').textContent = stats.total.toLocaleString('ru');
    document.getElementById('stat-active').textContent = (stats.by_status.violation || 0).toLocaleString('ru');
    document.getElementById('stat-critical').textContent = (stats.by_status.critical || 0).toLocaleString('ru');
    document.getElementById('stat-overdue').textContent = stats.overdue_count.toLocaleString('ru');
    document.getElementById('stat-closed').textContent = (stats.by_status.closed || 0).toLocaleString('ru');
    renderStatusFilters(stats.by_status);
    renderDistrictFilters(stats.by_district);

    document.getElementById('empty-state').style.display = stats.total ? 'none' : '';

    await renderMap();

    if (document.querySelector('.view-analytics').classList.contains('active')) {
      renderDashboard();
    }
    populateWeekSelector();
  } catch (e) {
    showToast('Ошибка: ' + e.message, 'err');
  }
}

async function reloadStatsOnly() {
  try {
    const stats = await api('/api/objects/stats?' + buildQuery({}, {useViewportBbox: true}));
    document.getElementById('stat-visible').textContent = stats.visible.toLocaleString('ru');
    if (document.querySelector('.view-analytics').classList.contains('active')) {
      renderDashboard();
    }
  } catch (e) { /* silent */ }
}

async function reloadFilterValues() {
  try {
    state.filterValues = await api('/api/objects/filters');
  } catch (e) { /* silent */ }
}

// ── Экспорты для main.js и map.js ──
export {
  renderStatusFilters, renderDistrictFilters, initMultiSelects, refreshModeChecks,
  renderDashboard, scheduleReload, reloadEverything, reloadStatsOnly, reloadFilterValues,
  renderActivityWidgets, populateWeekSelector, toggleStatusFilter, handleFile,
  initWeekSelector,
};
