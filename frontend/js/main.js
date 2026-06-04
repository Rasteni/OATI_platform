/* ═══════════════════════════════════════════════════════════════
   main.js — точка входа. Импортирует все модули, связывает колбэки,
   навешивает обработчики, запускает первичную загрузку.

   Порядок важен: theme → map events → reload-колбэки → init фич → старт.
   ═══════════════════════════════════════════════════════════════ */
import { initTheme } from './features/theme.js';
import { getPaletteName, setPalette, onPaletteChange, applyPaletteCssVars } from './palette.js';
import { initAuth } from './features/auth.js';
import { initShare } from './features/share.js';
import { initLayers, openLayersView } from './features/layers.js';
import { initAudit } from './features/audit.js';
import { initUsers } from './features/users.js';
import { state } from './state.js';
import { showToast } from './core/toast.js';
import {
  bindMapEvents, getViewportBbox, loadDistrictsLayer, invalidateMapSize,
  onMapNeedsReload, initBaseLayerSelect, bindMapSearch,
} from './map.js';
import {
  initMultiSelects, refreshModeChecks, renderDashboard,
  scheduleReload, reloadEverything, reloadStatsOnly, reloadFilterValues,
  renderActivityWidgets, populateWeekSelector, initWeekSelector,
} from './dashboard.js';

// 1. Тема (кнопка переключения)
initTheme();

// 1b. Палитра интенсивности (зелёный-красный / фиолетовая)
const paletteSelect = document.getElementById('palette-select');
if (paletteSelect) {
  paletteSelect.value = getPaletteName();
  paletteSelect.addEventListener('change', () => setPalette(paletteSelect.value));
}
applyPaletteCssVars();  // проставить --heat-0..4 под текущую палитру
// При смене палитры — обновить CSS-переменные и перерисовать карту+дашборд
onPaletteChange(() => {
  applyPaletteCssVars();
  try { reloadEverything(); } catch (e) { /* до инициализации */ }
});

// 2. Связываем колбэки перезагрузки: map.js дёргает функции dashboard.js
onMapNeedsReload(scheduleReload, reloadEverything, reloadStatsOnly, refreshModeChecks);

// 3. События карты (движение/зум)
bindMapEvents();
bindMapSearch();

// 3b. Селектор подложек карты (зависит от приватного BASE_LAYERS из map.js)
initBaseLayerSelect();

// 4. Инициализация фич
initAuth();
initShare();
initLayers();
initAudit();
initUsers();

// 5. Переключение вкладок Карта / Аналитика
document.querySelectorAll('.view-tabs .tab').forEach(tab => {
  tab.addEventListener('click', () => {
    const v = tab.dataset.view;
    document.querySelectorAll('.view-tabs .tab').forEach(t => t.classList.remove('active'));
    tab.classList.add('active');
    document.querySelector('.view-map').classList.toggle('active', v === 'map');
    document.querySelector('.view-analytics').classList.toggle('active', v === 'analytics');
    document.querySelector('.view-layers')?.classList.toggle('active', v === 'layers');
    if (v === 'map') {
      setTimeout(() => invalidateMapSize(), 50);
    } else if (v === 'analytics') {
      renderDashboard();
    } else if (v === 'layers') {
      openLayersView();
    }
  });
});

// 6. Селектор недели для часов/дней
initWeekSelector();

// 7. Первичная загрузка
(async function init() {
  initMultiSelects();
  refreshModeChecks();
  state.currentBbox = getViewportBbox();

  try {
    await loadDistrictsLayer();
  } catch (e) { console.error('Districts failed:', e); }
  await reloadFilterValues();
  await reloadEverything();
  await populateWeekSelector();

  if (!localStorage.getItem('oati_seen_intro')) {
    setTimeout(() => {
      showToast('Нажмите «+500 демо» или перетащите файл выгрузки в зону импорта');
      localStorage.setItem('oati_seen_intro', '1');
    }, 800);
  }
})();
