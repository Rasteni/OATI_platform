/* ═══════════════════════════════════════════════════════════════
   map.js — вся логика карты: подложки, слои (точки/кластеры/heatmap/
   H3/hotspots/виртуальные объекты), попапы, шторка-карточка, легенды.

   Перенесено из app.js. Объект Leaflet `map` приватный внутри модуля.
   Наружу экспортируются функции которые вызывает остальной код.

   Зависимость на scheduleReload/reloadEverything (dashboard) разорвана
   через колбэк onMapNeedsReload() — main.js регистрирует перезагрузку.
   ═══════════════════════════════════════════════════════════════ */
import { esc, shortify, formatDate, formatDateTime } from './core/utils.js';
import { api } from './core/api.js';
import { showToast, showLoading } from './core/toast.js';
import { state, districts, raionsCache, buildQuery } from './state.js';
import { NORM_STATUS_ORDER, NORM_STATUS_LABELS, NORM_STATUS_COLORS } from './core/const.js';
import { onThemeChange } from './features/theme.js';
import { scaleColor, scaleClass, legendGradient } from './palette.js';

// Колбэки для перезагрузки данных (dashboard) — разрыв цикла map↔dashboard
const reloadCallbacks = { schedule: () => {}, full: () => {}, statsOnly: () => {}, refreshModes: () => {} };
export function onMapNeedsReload(scheduleFn, fullFn, statsOnlyFn, refreshModesFn) {
  if (scheduleFn) reloadCallbacks.schedule = scheduleFn;
  if (fullFn) reloadCallbacks.full = fullFn;
  if (statsOnlyFn) reloadCallbacks.statsOnly = statsOnlyFn;
  if (refreshModesFn) reloadCallbacks.refreshModes = refreshModesFn;
}
function scheduleReload() { reloadCallbacks.schedule(); }
function reloadEverything() { reloadCallbacks.full(); }
function reloadStatsOnly() { reloadCallbacks.statsOnly(); }
function refreshModeChecks() { reloadCallbacks.refreshModes(); }

// Реакция на движение/зум карты
let bboxReloadTimer = null;
function onMapBboxChange() {
  state.currentBbox = getViewportBbox();
  if (state.linkDashboard) {
    clearTimeout(bboxReloadTimer);
    bboxReloadTimer = setTimeout(() => reloadStatsOnly(), 400);
  }
  if (state.modes.has('h3') || state.modes.has('hotspots')) {
    clearTimeout(bboxReloadTimer);
    bboxReloadTimer = setTimeout(() => renderMap(), 400);
  }
}


// Возвращает уровень H3 на основе текущего зума карты или явно выбранного
function pickH3Level() {
  if (state.h3Level !== 'auto') return +state.h3Level;
  const z = map.getZoom();
  if (z <= 11) return 8;
  if (z <= 13) return 9;
  return 10;
}

// Извлекает bbox видимой области карты
function getViewportBbox() {
  const b = map.getBounds();
  return `${b.getWest().toFixed(5)},${b.getSouth().toFixed(5)},${b.getEast().toFixed(5)},${b.getNorth().toFixed(5)}`;
}

/* ════════════════ КАРТА ════════════════ */
const BASE_LAYERS = {
  voyager: {
    name: 'CARTO Voyager',
    url: 'https://{s}.basemaps.cartocdn.com/voyager/{z}/{x}/{y}{r}.png',
    attribution: '&copy; OSM, &copy; CARTO',
    options: { subdomains: 'abcd', maxZoom: 19 },
    hint: 'Светлая дашборд-стилистика. Хорошо для аналитики.',
  },
  positron: {
    name: 'CARTO Positron',
    url: 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png',
    attribution: '&copy; OSM, &copy; CARTO',
    options: { subdomains: 'abcd', maxZoom: 19 },
    hint: 'Очень светлая, чтобы точки нарушений выделялись.',
  },
  darkmatter: {
    name: 'CARTO Dark Matter ⭐',
    url: 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
    attribution: '&copy; OSM, &copy; CARTO',
    options: { subdomains: 'abcd', maxZoom: 19 },
    hint: 'Тёмная подложка под dark-тему дашборда. Точки и хороплет выглядят ярко.',
  },
  osm: {
    name: 'OpenStreetMap',
    url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap contributors',
    options: { maxZoom: 19 },
    hint: 'Максимум деталей по улицам и зданиям.',
  },
  satellite: {
    name: 'Спутник Esri',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Esri, Maxar',
    options: { maxZoom: 19 },
    hint: 'Спутниковые снимки. Полезно для проверки геопривязки.',
  },
  satellite_hybrid: {
    name: 'Спутник + подписи',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    overlay: 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Esri',
    options: { maxZoom: 19 },
    hint: 'Спутник с названиями улиц поверх. Универсально.',
  },
  topo: {
    name: 'Топографическая',
    url: 'https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenTopoMap, &copy; OSM',
    options: { subdomains: 'abc', maxZoom: 17 },
    hint: 'С рельефом и горизонталями. Для понимания микрорельефа.',
  },
  toner: {
    name: 'Stamen Toner (контраст)',
    url: 'https://tiles.stadiamaps.com/tiles/stamen_toner/{z}/{x}/{y}{r}.png',
    attribution: '&copy; Stamen Design, &copy; OSM',
    options: { maxZoom: 18 },
    hint: 'Чёрно-белая высококонтрастная. Для печати и презентаций.',
  },
  dgis: {
    name: '2GIS (нужен API-ключ)',
    needsApiKey: true,
    attribution: '&copy; 2ГИС',
    hint: '2GIS отдаёт растровые тайлы только с API-ключом. ' +
          'Получить бесплатный ключ на dev.2gis.ru, затем вставить в поле ниже. ' +
          'Без ключа подложка переключится на OpenStreetMap.',
  },
};

function buildDGisLayer(apiKey) {
  // 2GIS Map Tiles API — растровый раздаточный endpoint
  // Используется TilesAPI 2GIS, требует action key
  return L.tileLayer(
    `https://tile{s}.maps.2gis.com/tiles?x={x}&y={y}&z={z}&v=1&key=${apiKey}`,
    {
      subdomains: ['0', '1', '2', '3'],
      attribution: '&copy; 2ГИС',
      maxZoom: 19,
      errorTileUrl: '',  // если тайл не отдался — fallback
    }
  );
}

const map = L.map('map', { center: [55.7558, 37.6173], zoom: 10, preferCanvas: true });
// Убираем дефолтный prefix Leaflet (там флаг и ссылка) — оставляем чистую атрибуцию
map.attributionControl.setPrefix(false);

// Z-order layers: подложка → округа → районы → choropleth → heat → h3 → hotspots → inferred → точки
map.createPane('districtsPane').style.zIndex = 250;
map.createPane('raionsPane').style.zIndex = 260;
map.createPane('choroplethPane').style.zIndex = 270;
map.createPane('heatPane').style.zIndex = 380;
map.createPane('h3Pane').style.zIndex = 390;
map.createPane('hotspotsPane').style.zIndex = 400;
map.createPane('inferredPane').style.zIndex = 410;
// markerPane и tooltipPane по умолчанию = 600/650 — точки сверху

let currentLayerKey = localStorage.getItem('oati_base_layer') || 'darkmatter';
let currentTileLayer = null;
let currentOverlayLayer = null;
function applyBaseLayer(key) {
  const cfg = BASE_LAYERS[key];
  if (!cfg) return;
  if (currentTileLayer) map.removeLayer(currentTileLayer);
  if (currentOverlayLayer) { map.removeLayer(currentOverlayLayer); currentOverlayLayer = null; }

  if (cfg.needsApiKey) {
    const apiKey = (document.getElementById('dgis-api-key')?.value || '').trim()
      || localStorage.getItem('oati_dgis_key') || '';
    if (!apiKey) {
      showToast('Введите API-ключ 2GIS в поле ниже. Пока переключаю на OpenStreetMap.', 'err');
      key = 'osm';
      const cfgOsm = BASE_LAYERS.osm;
      currentTileLayer = L.tileLayer(cfgOsm.url, {
        attribution: cfgOsm.attribution, pane: 'tilePane', ...cfgOsm.options,
      });
    } else {
      localStorage.setItem('oati_dgis_key', apiKey);
      currentTileLayer = buildDGisLayer(apiKey);
    }
  } else {
    currentTileLayer = L.tileLayer(cfg.url, {
      attribution: cfg.attribution, pane: 'tilePane', ...cfg.options,
    });
    // Если у подложки есть overlay (подписи поверх спутника) — добавляем его
    if (cfg.overlay) {
      currentOverlayLayer = L.tileLayer(cfg.overlay, {
        pane: 'tilePane', ...cfg.options,
      });
    }
  }
  currentTileLayer.addTo(map);
  if (currentOverlayLayer) currentOverlayLayer.addTo(map);
  currentLayerKey = key;
  localStorage.setItem('oati_base_layer', key);

  // Обновляем подсказку
  const hintEl = document.getElementById('base-layer-hint');
  if (hintEl) hintEl.textContent = cfg.hint || '';
  // Показываем/скрываем поле API-ключа
  const keyInput = document.getElementById('dgis-api-key');
  if (keyInput) {
    keyInput.style.display = cfg.needsApiKey ? '' : 'none';
    if (cfg.needsApiKey) keyInput.value = localStorage.getItem('oati_dgis_key') || '';
  }
}

// Автопереключение подложки при смене темы — если пользователь не выбирал явно,
// тёмная тема использует CartoDB Dark Matter, светлая — OpenStreetMap
function updateMapTileForTheme(theme) {
  // Если пользователь явно выбрал подложку через переключатель — не перебиваем
  const userChose = localStorage.getItem('oati_base_layer_explicit');
  if (userChose) return;
  const targetKey = theme === 'light' ? 'osm' : 'darkmatter';
  if (currentLayerKey !== targetKey && BASE_LAYERS[targetKey]) {
    applyBaseLayer(targetKey);
  }
}

// Создаём панели (panes) для управления z-order слоёв
// Чем выше zIndex — тем выше слой на карте
// tilePane (200) → подложка
// districtsPane (250) → округа
// raionsPane (260) → районы
// choroplethPane (270) → раскраска округов
// heatPane (380) → теплокарта
// h3Pane (390) → H3 сетка
// hotspotsPane (400) → горячие точки
// inferredPane (410) → виртуальные объекты
// markerPane (600) → точки нарушений (по умолчанию Leaflet)
applyBaseLayer(currentLayerKey);

// Инициализация селектора подложек в шапке (раньше было в dashboard.js,
// но BASE_LAYERS и currentLayerKey — приватные map.js).
function initBaseLayerSelect() {
  const sel = document.getElementById('base-layer-select');
  if (!sel) return;
  sel.innerHTML = '';
  for (const [key, cfg] of Object.entries(BASE_LAYERS)) {
    const opt = document.createElement('option');
    opt.value = key; opt.textContent = cfg.name;
    if (key === currentLayerKey) opt.selected = true;
    sel.appendChild(opt);
  }
  sel.addEventListener('change', e => {
    applyBaseLayer(e.target.value);
    localStorage.setItem('oati_base_layer_explicit', '1');
  });
}

const clusterLayer = L.markerClusterGroup({
  showCoverageOnHover: false, maxClusterRadius: 60, chunkedLoading: true,
});
const markersLayer = L.layerGroup();
let heatLayer = null;
let districtsGeoLayer = null;
let raionsGeoLayer = null;
let h3Layer = null;
let hotspotsLayer = null;
let inferredLayer = null;

function clearAllLayers() {
  clusterLayer.clearLayers();
  markersLayer.clearLayers();
  if (map.hasLayer(clusterLayer)) map.removeLayer(clusterLayer);
  if (map.hasLayer(markersLayer)) map.removeLayer(markersLayer);
  if (heatLayer) { map.removeLayer(heatLayer); heatLayer = null; }
  if (h3Layer) { map.removeLayer(h3Layer); h3Layer = null; }
  if (hotspotsLayer) { map.removeLayer(hotspotsLayer); hotspotsLayer = null; }
  if (inferredLayer) { map.removeLayer(inferredLayer); inferredLayer = null; }
}

async function loadDistrictsLayer() {
  let geo;
  try {
    geo = await api('/api/districts/geojson');
  } catch (e) {
    // 401 до логина / нет данных — слой границ не критичен для старта,
    // он перерисуется при reloadEverything после авторизации
    return;
  }
  districtsGeoLayer = L.geoJSON(geo, {
    pane: 'districtsPane',
    style: f => districtStyle(f),
    onEachFeature: (f, layer) => {
      layer.bindTooltip(
        `<b>${f.properties.code}</b> · ${f.properties.name}<br/>` +
        `нарушений: ${f.properties.count || 0}`,
        { sticky: true }
      );
      layer.on('click', () => {
        if (!state.modes.has('choropleth')) toggleDistrict(f.properties.id);
      });
    },
  });
  districtsGeoLayer.addTo(map);
  for (const f of geo.features) {
    districts.push({ id: f.properties.id, code: f.properties.code, name: f.properties.name });
  }
}

async function loadRaionsLayer() {
  if (raionsGeoLayer) return;
  try {
    const geo = await api('/api/districts/raions/geojson');
    if (!geo.features || geo.features.length === 0) {
      showToast('Районы не загружены. Запустите: docker compose exec app python -m app.scripts.load_real_raions', 'err');
      return;
    }
    raionsGeoLayer = L.geoJSON(geo, {
      pane: 'raionsPane',
      style: f => raionStyle(f),
      onEachFeature: (f, layer) => {
        const count = f.properties.count || 0;
        layer.bindTooltip(
          `<b style="color:#e8eaf0">${f.properties.name}</b><br/>` +
          `<span style="color:#6b7590">округ:</span> ${f.properties.district_code || '—'}<br/>` +
          `<span style="color:#6b7590">нарушений:</span> <span style="color:#f59e0b;font-weight:700">${count}</span>`,
          { sticky: true, className: 'dark-tooltip' }
        );
        layer.on('mouseover', function() {
          if (!state.raionFilter.has(f.properties.id)) {
            this.setStyle({ color: '#4e9eff', weight: 1.6, fillOpacity: 0.18, opacity: 0.95 });
          }
        });
        layer.on('mouseout', function() {
          this.setStyle(raionStyle(f));
        });
        layer.on('click', e => {
          L.DomEvent.stopPropagation(e);
          toggleRaion(f.properties.id);
        });
      },
    });
    for (const f of geo.features) {
      raionsCache.push({
        id: f.properties.id, name: f.properties.name,
        district_id: f.properties.district_id,
      });
    }
  } catch (e) {
    showToast('Не удалось загрузить районы: ' + e.message, 'err');
  }
}

// Стиль района — зависит от того выбран он или нет
function raionStyle(f) {
  const isSelected = state.raionFilter.has(f.properties.id);
  if (isSelected) {
    return {
      color: '#4e9eff',
      weight: 2.5,
      fillColor: '#4e9eff',
      fillOpacity: 0.22,
      opacity: 1,
      dashArray: null,
    };
  }
  return {
    color: '#3d4a60',
    weight: 0.8,
    fillColor: '#1e3a6e',
    fillOpacity: 0.06,
    opacity: 0.6,
    dashArray: '3,4',
  };
}

function toggleRaion(id) {
  if (state.raionFilter.has(id)) {
    state.raionFilter.delete(id);
  } else {
    state.raionFilter.add(id);
  }
  // Перерисовываем стили всех районов на карте
  if (raionsGeoLayer) {
    raionsGeoLayer.eachLayer(l => l.setStyle(raionStyle(l.feature)));
  }
  // Обновляем счётчик выбранных
  updateRaionFilterChip();
  // Reload через стандартный механизм (карта + дашборд)
  scheduleReload();
}

function updateRaionFilterChip() {
  const chip = document.getElementById('raion-filter-chip');
  if (!chip) return;
  const n = state.raionFilter.size;
  if (n === 0) {
    chip.style.display = 'none';
  } else {
    chip.style.display = '';
    chip.querySelector('.rfc-count').textContent = n;
  }
}

function toggleRaionsLayer(visible) {
  if (visible) {
    if (!raionsGeoLayer) {
      loadRaionsLayer().then(() => {
        if (raionsGeoLayer) raionsGeoLayer.addTo(map);
        // районы под округами визуально
        if (districtsGeoLayer) districtsGeoLayer.bringToFront();
      });
    } else if (!map.hasLayer(raionsGeoLayer)) {
      raionsGeoLayer.addTo(map);
      if (districtsGeoLayer) districtsGeoLayer.bringToFront();
    }
  } else {
    if (raionsGeoLayer && map.hasLayer(raionsGeoLayer)) {
      map.removeLayer(raionsGeoLayer);
    }
  }
}

function districtStyle(f) {
  const isActive = state.districtFilter.has(f.properties.id);
  const solo = state.districtFilter.size > 0;
  return {
    color: isActive ? '#4e9eff' : '#3d4a60',
    weight: isActive ? 2.5 : 1.0,
    fillColor: isActive ? '#4e9eff' : '#1e3a6e',
    fillOpacity: isActive ? 0.20 : (solo ? 0.02 : 0.06),
    opacity: isActive ? 0.9 : 0.55,
  };
}
function refreshDistrictsStyle() {
  if (!districtsGeoLayer) return;
  districtsGeoLayer.eachLayer(l => l.setStyle(districtStyle(l.feature)));
}

function toggleDistrict(id) {
  if (state.districtFilter.has(id)) state.districtFilter.delete(id);
  else state.districtFilter.add(id);
  if (!state.modes.has('choropleth')) refreshDistrictsStyle();
  scheduleReload();
}

/* ════════════════ ОТРИСОВКА ════════════════ */
async function renderMap() {
  clearAllLayers();

  // Если выбран choropleth — он раскрашивает округа, остальные не показываем сверху
  const modes = state.modes;

  // Хороплет первый, чтобы остальные слои легли поверх
  if (modes.has('choropleth')) await renderChoropleth();

  // Слои-агрегаты
  if (modes.has('heat')) await renderHeat();
  if (modes.has('h3')) await renderH3Grid();
  if (modes.has('hotspots')) await renderHotspots();
  if (modes.has('inferred')) await renderInferredObjects();

  // Точки/кластеры — самым верхним слоем
  if (modes.has('clusters')) await renderClusters();
  else if (modes.has('points')) await renderPoints();
  // если включены оба — рисуем кластеры (clusters делает то же что и points, но удобнее)

  // Если choropleth не включён — рисуем стандартный стиль округов
  if (!modes.has('choropleth')) refreshDistrictsStyle();

  // Если ничего не выбрано — показываем пустое состояние
  if (modes.size === 0) {
    document.getElementById('stat-visible').textContent = '—';
    showLegend(false);
  }
}

async function renderH3Grid() {
  const level = pickH3Level();
  const q = buildQuery({ level: level, bbox: state.currentBbox || getViewportBbox() });
  const data = await api('/api/objects/h3-cells?' + q);
  const cells = data.cells || [];
  if (!cells.length) {
    document.getElementById('stat-visible').textContent = 0;
    updateLegend('h3', {cells: 0, level});
    return;
  }
  const max = Math.max(...cells.map(c => c.count));
  h3Layer = L.layerGroup();
  let totalEvents = 0;
  for (const cell of cells) {
    const ratio = cell.count / max;
    const color = h3ColorScale(ratio);
    const poly = L.polygon(
      cell.polygon.map(p => [p[1], p[0]]),
      {
        pane: 'h3Pane',
        color: color, weight: 1.2,
        fillColor: color, fillOpacity: 0.55, opacity: 0.9,
      }
    );
    poly.bindTooltip(
      `<b>H3 ${cell.h3.slice(0,10)}…</b><br/>` +
      `Нарушений: <b>${cell.count}</b><br/>` +
      (cell.critical ? `🩷 Критических: ${cell.critical}<br/>` : '') +
      (cell.overdue ? `⏱ Просрочено: ${cell.overdue}` : '') +
      `<div style="margin-top:4px;font-size:10px;opacity:0.7">Клик — детали</div>`,
      { sticky: true }
    );
    poly.on('click', (e) => {
      L.DomEvent.stop(e);
      openH3Popup(cell, level, [e.latlng.lat, e.latlng.lng]);
    });
    poly.addTo(h3Layer);
    totalEvents += cell.count;
  }
  h3Layer.addTo(map);
  document.getElementById('stat-visible').textContent = totalEvents;
  updateLegend('h3', {cells: cells.length, level, max});
}

function getCellBbox(polygon) {
  let minLat=90, maxLat=-90, minLon=180, maxLon=-180;
  for (const [lon, lat] of polygon) {
    if (lat < minLat) minLat = lat;
    if (lat > maxLat) maxLat = lat;
    if (lon < minLon) minLon = lon;
    if (lon > maxLon) maxLon = lon;
  }
  return `${minLon},${minLat},${maxLon},${maxLat}`;
}

async function openH3Popup(cell, level, latlng) {
  // Создаём попап в позиции клика, грузим статистику по ячейке
  const popup = L.popup({ maxWidth: 380, className: 'h3-popup' })
    .setLatLng(latlng)
    .setContent(`<div class="popup-card"><div style="padding:10px;color:var(--text-muted)">Загрузка статистики…</div></div>`)
    .openOn(map);

  try {
    // Запрос статистики с фильтром по конкретной ячейке
    const q = buildQuery({ h3_cell: cell.h3, h3_level: level });
    const stats = await api('/api/objects/stats?' + q);

    // Топ нарушений по этой ячейке
    const topViolations = Object.entries(stats.by_violation_name).slice(0, 5);
    const topBalanceHolders = Object.entries(stats.by_balance_holder).slice(0, 3);
    const topObjectKinds = Object.entries(stats.by_object_kind).slice(0, 3);

    const violationsHTML = topViolations.length
      ? topViolations.map(([name, cnt]) =>
          `<div class="h3-popup-row"><span>${esc(shortify(name, 40))}</span><span class="num">${cnt}</span></div>`
        ).join('')
      : '<div style="color:var(--text-muted);font-size:11px">нет данных</div>';

    const balanceHTML = topBalanceHolders.length
      ? topBalanceHolders.map(([name, cnt]) =>
          `<div class="h3-popup-row"><span>${esc(shortify(name, 40))}</span><span class="num">${cnt}</span></div>`
        ).join('')
      : '<div style="color:var(--text-muted);font-size:11px">—</div>';

    const objectsHTML = topObjectKinds.length
      ? topObjectKinds.map(([name, cnt]) =>
          `<div class="h3-popup-row"><span>${esc(shortify(name.replace('ВК_',''), 40))}</span><span class="num">${cnt}</span></div>`
        ).join('')
      : '';

    const cellAreaApprox = {8: '~460м', 9: '~170м', 10: '~65м'}[level] || '?';

    popup.setContent(`
      <div class="popup-card">
        <div class="popup-header" style="margin-bottom:8px">
          <div>
            <div class="popup-violation-no">H3 · уровень ${level} · ${cellAreaApprox}</div>
            <div class="popup-title">Гекс-ячейка ${cell.h3.slice(0,12)}…</div>
          </div>
        </div>

        <div class="h3-popup-stats">
          <div class="h3-popup-stat">
            <div class="h3-popup-stat-label">Всего</div>
            <div class="h3-popup-stat-value">${stats.visible}</div>
          </div>
          <div class="h3-popup-stat">
            <div class="h3-popup-stat-label">Активных</div>
            <div class="h3-popup-stat-value" style="color:var(--status-violation)">${stats.by_status.violation || 0}</div>
          </div>
          <div class="h3-popup-stat">
            <div class="h3-popup-stat-label">Просрочка</div>
            <div class="h3-popup-stat-value" style="color:var(--status-warn)">${stats.overdue_count}</div>
          </div>
          <div class="h3-popup-stat">
            <div class="h3-popup-stat-label">Критических</div>
            <div class="h3-popup-stat-value" style="color:var(--status-critical)">${stats.by_status.critical || 0}</div>
          </div>
        </div>

        <div class="h3-popup-section">
          <div class="h3-popup-section-title">Топ типов нарушений</div>
          ${violationsHTML}
        </div>

        ${topBalanceHolders.length ? `
        <div class="h3-popup-section">
          <div class="h3-popup-section-title">Балансодержатели</div>
          ${balanceHTML}
        </div>` : ''}

        ${topObjectKinds.length ? `
        <div class="h3-popup-section">
          <div class="h3-popup-section-title">Виды объектов</div>
          ${objectsHTML}
        </div>` : ''}

        <div class="h3-popup-actions">
          <button class="btn primary" onclick="document.querySelector('.leaflet-popup-close-button').click();zoomToCell(${JSON.stringify(cell.polygon).replace(/"/g,'&quot;')})">Приблизить</button>
          <button class="btn" onclick="document.querySelector('.leaflet-popup-close-button').click();filterByCell('${cell.h3}', ${level})">Фильтр по ячейке</button>
        </div>
      </div>
    `);
  } catch (e) {
    popup.setContent(`<div class="popup-card"><div style="padding:10px;color:var(--status-violation)">Ошибка: ${esc(e.message)}</div></div>`);
  }
}

window.zoomToCell = function(polygon) {
  const lats = polygon.map(p => p[1]);
  const lons = polygon.map(p => p[0]);
  const bounds = L.latLngBounds(
    [Math.min(...lats), Math.min(...lons)],
    [Math.max(...lats), Math.max(...lons)]
  );
  map.fitBounds(bounds.pad(2));  // приблизить с запасом
};

window.filterByCell = function(h3, level) {
  // Применить bbox-фильтр и переключиться на точки
  state.modes.clear();
  state.modes.add('points');
  refreshModeChecks();
  // Используем bbox ячейки как фильтр карты
  // (через map.fitBounds + bbox-связку дашборд тоже подхватит)
  reloadEverything();
};

function h3ColorScale(ratio) {
  return scaleColor(ratio);
}

async function renderHotspots() {
  const level = pickH3Level();
  const data = await api('/api/objects/hotspots?' + buildQuery({level}));
  const hotspots = data.hotspots || [];
  const coldspots = data.coldspots || [];
  hotspotsLayer = L.layerGroup();
  // Горячие точки — красные
  for (const cell of hotspots) {
    if (!cell.polygon) continue;
    const intensity = Math.min(1.0, cell.z_score / 5.0);
    const poly = L.polygon(
      cell.polygon.map(p => [p[1], p[0]]),
      {
        pane: 'hotspotsPane',
        color: '#dc2626', weight: 2,
        fillColor: '#dc2626', fillOpacity: 0.3 + intensity * 0.4,
      }
    );
    poly.bindTooltip(
      `<b>🔥 Горячая точка</b><br/>` +
      `Нарушений: ${cell.count}<br/>` +
      `z = ${cell.z_score.toFixed(2)}, p = ${cell.p_value.toFixed(4)}`,
      { sticky: true }
    );
    poly.addTo(hotspotsLayer);
  }
  // Холодные точки — синие
  for (const cell of coldspots) {
    if (!cell.polygon) continue;
    const poly = L.polygon(
      cell.polygon.map(p => [p[1], p[0]]),
      {
        pane: 'hotspotsPane',
        color: '#2563eb', weight: 1.5,
        fillColor: '#2563eb', fillOpacity: 0.25,
      }
    );
    poly.bindTooltip(
      `<b>❄ Холодная точка</b><br/>` +
      `Нарушений: ${cell.count}<br/>` +
      `z = ${cell.z_score.toFixed(2)}`,
      { sticky: true }
    );
    poly.addTo(hotspotsLayer);
  }
  hotspotsLayer.addTo(map);
  document.getElementById('stat-visible').textContent =
    hotspots.length + coldspots.length;
  updateLegend('hotspots', {hotspots: hotspots.length, coldspots: coldspots.length});
}

async function renderInferredObjects() {
  const data = await api('/api/objects/inferred-clusters?' + buildQuery({limit: 500}));
  const clusters = data.clusters || [];
  inferredLayer = L.layerGroup();
  for (const c of clusters) {
    // Размер маркера зависит от count
    const radius = Math.min(28, 6 + Math.sqrt(c.count) * 2);
    const color = c.critical > 0 ? '#ec4899' :
                  c.overdue > 0 ? '#f59e0b' : '#ef4444';
    const marker = L.circleMarker([c.lat, c.lon], {
      pane: 'inferredPane',
      radius, color: 'white', weight: 2,
      fillColor: color, fillOpacity: 0.85,
    });
    marker.bindTooltip(
      `<b>Виртуальный объект #${c.id}</b><br/>` +
      `Нарушений: ${c.count}<br/>` +
      (c.top_type ? `Тип: ${c.top_type}<br/>` : '') +
      (c.sample_address ? `Адрес: ${c.sample_address.slice(0,60)}…` : ''),
      { sticky: true }
    );
    marker.on('click', () => {
      // показать все нарушения этого виртуального объекта
      window.openPopupForCluster && window.openPopupForCluster(c.id, c.lat, c.lon);
    });
    marker.addTo(inferredLayer);
  }
  inferredLayer.addTo(map);
  document.getElementById('stat-visible').textContent = clusters.length;
  updateLegend('inferred', {count: clusters.length});
}

async function renderPoints() {
  const geo = await api('/api/objects/geojson?' + buildQuery({ limit: 20000 }));
  for (const f of geo.features) {
    const [lon, lat] = f.geometry.coordinates;
    const p = f.properties;
    const marker = makeMarker(lat, lon, p);
    marker.on('click', () => openViolationPopup(marker, p.id));
    markersLayer.addLayer(marker);
  }
  map.addLayer(markersLayer);
  updateLegend('points');
  document.getElementById('stat-visible').textContent = geo.features.length;
}

async function renderClusters() {
  const geo = await api('/api/objects/geojson?' + buildQuery({ limit: 50000 }));
  for (const f of geo.features) {
    const [lon, lat] = f.geometry.coordinates;
    const p = f.properties;
    const marker = makeMarker(lat, lon, p);
    marker.on('click', () => openViolationPopup(marker, p.id));
    clusterLayer.addLayer(marker);
  }
  map.addLayer(clusterLayer);
  updateLegend('points');
  document.getElementById('stat-visible').textContent = geo.features.length;
}

function makeMarker(lat, lon, p) {
  const overdueClass = p.is_overdue ? ' overdue' : '';
  const icon = L.divIcon({
    className: '',
    html: `<div class="obj-marker${overdueClass}" style="background:${p.status_color}"></div>`,
    iconSize: [14, 14], iconAnchor: [7, 7],
  });
  return L.marker([lat, lon], { icon });
}

async function renderHeat() {
  const geo = await api('/api/objects/geojson?' + buildQuery({ limit: 50000 }));
  if (!geo.features.length) {
    document.getElementById('stat-visible').textContent = 0;
    return;
  }
  // Веса: активные нарушения весят больше. Критические — максимально.
  const weights = { critical: 1.0, violation: 0.85, pending: 0.5, closed: 0.15, unknown: 0.1 };
  const points = geo.features.map(f => {
    const [lon, lat] = f.geometry.coordinates;
    return [lat, lon, weights[f.properties.norm_status] ?? 0.3];
  });

  // Параметры зависят от зума: на детальном уровне — компактнее, на обзорном — крупнее
  const zoom = map.getZoom();
  const heatParams = computeHeatParams(zoom);

  // Спокойная палитра: холодные части почти прозрачны, горячие — мягкий жёлто-оранжевый
  heatLayer = L.heatLayer(points, {
    ...heatParams,
    minOpacity: 0.18,
    maxZoom: 14,
    max: 1.0,
    gradient: {
      0.0: 'rgba(94, 156, 255, 0)',
      0.2: 'rgba(94, 156, 255, 0.40)',
      0.4: 'rgba(64, 200, 175, 0.55)',
      0.6: 'rgba(245, 200, 80, 0.72)',
      0.8: 'rgba(245, 130, 50, 0.84)',
      1.0: 'rgba(220, 60, 80, 0.92)',
    },
  });
  map.addLayer(heatLayer);
  updateHeatLegend();
  document.getElementById('stat-visible').textContent = geo.features.length;
}

function computeHeatParams(zoom) {
  if (zoom >= 14) return { radius: 18, blur: 16 };
  if (zoom >= 12) return { radius: 26, blur: 22 };
  return { radius: 34, blur: 28 };
}

async function renderChoropleth() {
  if (!districtsGeoLayer) return;
  const data = await api(`/api/objects/choropleth?metric=${state.choroplethMetric}`);
  let max = 0;
  for (const d of data.data) max = Math.max(max, d.value);
  const byId = {}; for (const d of data.data) byId[d.district_id] = d;
  districtsGeoLayer.eachLayer(layer => {
    const id = layer.feature.properties.id;
    const d = byId[id] || { value: 0 };
    const ratio = max > 0 ? d.value / max : 0;
    const fill = colorScale(ratio);
    // Критические округа (ratio > 0.8) — чёткая граница
    const isCritical = ratio > 0.8;
    layer.setStyle({
      color: isCritical ? '#ff3060' : '#3d4a60',
      weight: isCritical ? 2.0 : 0.8,
      fillColor: fill,
      fillOpacity: 0.72 + ratio * 0.15,
      opacity: 1,
    });
    const text = state.choroplethMetric === 'critical_ratio'
      ? `${(d.value * 100).toFixed(1)}%` : d.value.toLocaleString('ru');
    const rankBadge = isCritical ? ' ⚠' : '';
    layer.bindTooltip(
      `<b style="color:#e8eaf0">${layer.feature.properties.code}${rankBadge}</b> · <span style="color:${fill}">${text}</span>`,
      { sticky: true }
    );
  });
  updateChoroplethLegend(max);
}

// Красно-алармовый хороплет: синий нейтральный → жёлтый → оранжевый → красный → малиновый
function colorScale(ratio) {
  return scaleColor(ratio);
}

// Тот же спектр для раскраски карточек районов (возвращает CSS-класс)
function heatClass(ratio) {
  return scaleClass(ratio);
}

function showLegend(visible) {
  const legend = document.getElementById('legend');
  if (legend) legend.style.display = visible ? '' : 'none';
}

function updateLegend(kind, data) {
  const legend = document.getElementById('legend');
  const body = document.getElementById('legend-body');
  if (kind === 'points') {
    const items = NORM_STATUS_ORDER.map(k =>
      `<div class="legend-row"><span class="dot" style="background:${NORM_STATUS_COLORS[k]}"></span>${NORM_STATUS_LABELS[k]}</div>`
    ).join('');
    body.innerHTML = `<h4>Статусы нарушений</h4>${items}`;
  } else if (kind === 'h3') {
    const d = data || {};
    body.innerHTML = `
      <h4>H3 сетка · уровень ${d.level || 9}</h4>
      <div class="legend-gradient" style="background:${legendGradient()}"></div>
      <div class="legend-scale"><span>0</span><span>${d.max ? Math.round(d.max) : '—'}</span></div>
      <div style="margin-top:6px;font-size:10px;color:var(--text-muted)">
        Ячеек: ${d.cells || 0} · кликабельно
      </div>
    `;
  } else if (kind === 'hotspots') {
    const d = data || {};
    body.innerHTML = `
      <h4>Getis-Ord Gi*</h4>
      <div class="legend-row"><span class="dot" style="background:#dc2626"></span>Горячие (${d.hotspots || 0})</div>
      <div class="legend-row"><span class="dot" style="background:#2563eb"></span>Холодные (${d.coldspots || 0})</div>
      <div style="margin-top:6px;font-size:10px;color:var(--text-muted)">
        Значимость p&lt;0.05
      </div>
    `;
  } else if (kind === 'inferred') {
    const d = data || {};
    body.innerHTML = `
      <h4>Виртуальные объекты</h4>
      <div class="legend-row"><span class="dot" style="background:#ef4444"></span>Обычный</div>
      <div class="legend-row"><span class="dot" style="background:#f59e0b"></span>С просрочкой</div>
      <div class="legend-row"><span class="dot" style="background:#ec4899"></span>С критическими</div>
      <div style="margin-top:6px;font-size:10px;color:var(--text-muted)">
        Размер ∝ числу нарушений · ${d.count || 0} объектов
      </div>
    `;
  }
  legend.style.display = '';
}

function updateHeatLegend() {
  document.getElementById('legend-body').innerHTML = `
    <h4>Плотность нарушений</h4>
    <div class="legend-gradient" style="background:${legendGradient()}"></div>
    <div class="legend-scale"><span>низкая</span><span>высокая</span></div>
    <div style="margin-top:6px;font-size:9.5px;color:var(--text-faint);font-family:var(--mono)">
      радиус пятна меняется с зумом
    </div>
  `;
  document.getElementById('legend').style.display = '';
}

function updateChoroplethLegend(maxVal) {
  const titles = { density:'Плотность', violations:'Активных', overdue:'Просроченных', critical_ratio:'Доля активных' };
  const formatted = state.choroplethMetric === 'critical_ratio'
    ? `${(maxVal*100).toFixed(1)}%` : Math.round(maxVal).toLocaleString('ru');
  document.getElementById('legend-body').innerHTML = `
    <h4>${titles[state.choroplethMetric]}</h4>
    <div class="legend-gradient" style="background:${legendGradient()}"></div>
    <div class="legend-scale"><span>0</span><span>${formatted}</span></div>
    <div style="margin-top:6px;font-size:9.5px;color:var(--text-muted);font-family:var(--mono)">
      синий = мало · красный = критично
    </div>
  `;
  document.getElementById('legend').style.display = '';
}

/* ════════════════ ПОПАП ВИОЛЕЙШНА ════════════════ */
async function openViolationPopup(marker, violationId) {
  // Используем шторку вместо leaflet-попапа
  openViolationDrawer(violationId);
}

/* ════════════════ ВЫЕЗЖАЮЩАЯ ШТОРКА КАРТОЧКИ ════════════════ */

let _currentDrawerId = null;

function openViolationDrawer(violationId) {
  const drawer = document.getElementById('violation-drawer');
  if (!drawer) return;
  _currentDrawerId = violationId;
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');

  // Placeholder пока грузится
  document.getElementById('vd-number').textContent = '';
  document.getElementById('vd-title').textContent = 'Загрузка…';
  document.getElementById('vd-status-row').innerHTML = '';
  document.getElementById('vd-body').innerHTML =
    '<div style="padding:30px 18px;color:var(--text-faint);text-align:center;font-family:var(--mono);font-size:11px">загрузка карточки…</div>';

  api(`/api/objects/${violationId}`)
    .then(v => {
      // Если за время загрузки открыли другую — игнорируем
      if (_currentDrawerId !== violationId) return;
      renderDrawerContent(v);
    })
    .catch(e => {
      if (_currentDrawerId !== violationId) return;
      document.getElementById('vd-body').innerHTML =
        `<div style="padding:24px;color:var(--status-critical);text-align:center;font-size:12px">Ошибка: ${esc(e.message)}</div>`;
    });
}

function closeViolationDrawer() {
  const drawer = document.getElementById('violation-drawer');
  if (!drawer) return;
  drawer.classList.remove('open');
  drawer.setAttribute('aria-hidden', 'true');
  _currentDrawerId = null;
}

function renderDrawerContent(v) {
  // Заголовок
  document.getElementById('vd-number').textContent =
    v.violation_number ? `№ ${v.violation_number}` : '';
  document.getElementById('vd-title').textContent =
    v.violation_name || 'Нарушение';

  // Статус
  const statusRow = document.getElementById('vd-status-row');
  statusRow.innerHTML = `
    <span class="vd-status-tag" style="background:${v.status_color}1a;color:${v.status_color}">
      <span class="dot" style="background:${v.status_color}"></span>${esc(v.status_label || '')}
    </span>
    ${v.is_overdue ? '<span class="vd-overdue-badge">⏱ просрочено</span>' : ''}
    ${v.criticality === 'Да' ? '<span class="vd-overdue-badge" style="background:rgba(236,72,153,.15);color:var(--status-critical);border-color:rgba(236,72,153,.3)">⚠ критическое</span>' : ''}
  `;

  // Содержимое
  const parts = [];

  // === АДРЕС И КООРДИНАТЫ ===
  parts.push(`<div class="vd-section">
    <div class="vd-section-title">Расположение</div>
    ${v.address ? `<div class="vd-field"><span class="vd-field-label">Адрес</span><span class="vd-field-value">${esc(v.address)}</span></div>` : ''}
    ${v.district_name ? `<div class="vd-field"><span class="vd-field-label">Округ</span><span class="vd-field-value">${esc(v.district_name)}</span></div>` : ''}
    ${v.raion ? `<div class="vd-field"><span class="vd-field-label">Район</span><span class="vd-field-value">${esc(v.raion)}</span></div>` : ''}
    ${(v.lat && v.lon) ? renderCoordsBlock(v.lat, v.lon) : ''}
  </div>`);

  // === ФОТО ===
  const photos = [];
  if (v.photo_violation_url) photos.push(['Нарушение', v.photo_violation_url]);
  if (v.photo_fix_url) photos.push(['Устранение', v.photo_fix_url]);
  if (v.photo_control_url) photos.push(['Контроль', v.photo_control_url]);

  if (photos.length) {
    const photosHTML = photos.map(([label, url], idx) => {
      const proxyUrl = `/api/photo/proxy?url=${encodeURIComponent(url)}`;
      const photoId = `vd-photo-${v.id}-${idx}`;
      return `<a class="vd-photo" id="${photoId}" href="${esc(url)}" target="_blank" rel="noopener" title="Открыть оригинал в новой вкладке">
        <span class="vd-photo-loading">загрузка…</span>
        <img class="vd-photo-img" data-target="${photoId}" src="${esc(proxyUrl)}" alt="${esc(label)}" />
        <span class="vd-photo-label">${esc(label)}</span>
      </a>`;
    }).join('');

    parts.push(`<div class="vd-section">
      <div class="vd-section-title">Фотофиксация</div>
      <div class="vd-photos">${photosHTML}</div>
    </div>`);
  }

  // === ОТВЕТСТВЕННЫЕ ===
  const respFields = [
    ['Балансодержатель', v.balance_holder],
    ['Подрядчик', v.contractor],
    ['Подразделение', v.department],
    ['Ответственный', v.responsible],
  ].filter(([_, v]) => v);

  if (respFields.length) {
    parts.push(`<div class="vd-section">
      <div class="vd-section-title">Ответственные</div>
      ${respFields.map(([l, val]) => `<div class="vd-field"><span class="vd-field-label">${esc(l)}</span><span class="vd-field-value">${esc(val)}</span></div>`).join('')}
    </div>`);
  }

  // === СРОКИ ===
  const dateFields = [];
  if (v.survey_date) dateFields.push(['Обследовано', formatDateTime(v.survey_date)]);
  if (v.fix_deadline) dateFields.push(['Срок устранения', formatDate(v.fix_deadline) + (v.is_overdue ? ' ⚠' : '')]);
  if (v.last_fix_mark_date) dateFields.push(['Отметка об устранении', formatDate(v.last_fix_mark_date)]);
  if (v.control_count) dateFields.push(['Контролей', String(v.control_count)]);

  if (dateFields.length) {
    parts.push(`<div class="vd-section">
      <div class="vd-section-title">Сроки</div>
      ${dateFields.map(([l, val]) => `<div class="vd-field"><span class="vd-field-label">${esc(l)}</span><span class="vd-field-value">${esc(val)}</span></div>`).join('')}
    </div>`);
  }

  // === ХАРАКТЕРИСТИКА ===
  const charFields = [
    ['Вид объекта', v.object_kind],
    ['Элемент', v.object_element],
    ['Тип нарушения', v.violation_type],
    ['Вид нарушения', v.violation_kind],
    ['Статья КоАП', v.koap_article],
  ].filter(([_, v]) => v);

  if (charFields.length) {
    parts.push(`<div class="vd-section">
      <div class="vd-section-title">Характеристика</div>
      ${charFields.map(([l, val]) => `<div class="vd-field"><span class="vd-field-label">${esc(l)}</span><span class="vd-field-value">${esc(val)}</span></div>`).join('')}
    </div>`);
  }

  // === ОПИСАНИЕ ===
  if (v.description || v.comment) {
    parts.push(`<div class="vd-section">
      <div class="vd-section-title">Описание</div>
      ${v.description ? `<div class="vd-field"><span class="vd-field-label">Описание нарушения</span><span class="vd-field-value">${esc(v.description)}</span></div>` : ''}
      ${v.comment ? `<div class="vd-field"><span class="vd-field-label">Комментарий</span><span class="vd-field-value">${esc(v.comment)}</span></div>` : ''}
    </div>`);
  }

  document.getElementById('vd-body').innerHTML = parts.join('');

  // Хендлеры фото: проверяем что картинка не плейсхолдер 1×1
  document.querySelectorAll('#vd-body .vd-photo-img').forEach(img => {
    const target = document.getElementById(img.dataset.target);
    if (!target) return;
    const loading = target.querySelector('.vd-photo-loading');

    img.addEventListener('load', () => {
      // Если это 1×1 placeholder — показываем "недоступно"
      if (img.naturalWidth <= 4 && img.naturalHeight <= 4) {
        img.style.display = 'none';
        if (loading) {
          loading.outerHTML = '<span class="vd-photo-error">фото<br/>недоступно</span>';
        }
      } else {
        if (loading) loading.style.display = 'none';
      }
    });
    img.addEventListener('error', () => {
      img.style.display = 'none';
      if (loading) {
        loading.outerHTML = '<span class="vd-photo-error">фото<br/>недоступно</span>';
      }
    });
  });
}

function renderCoordsBlock(lat, lon) {
  // Формат как у Яндекс.Карт: "55.751244, 37.618423"
  const coordsStr = `${Number(lat).toFixed(6)}, ${Number(lon).toFixed(6)}`;
  const yandexUrl = `https://yandex.ru/maps/?ll=${lon},${lat}&z=17&pt=${lon},${lat}`;
  return `
    <div class="vd-field">
      <span class="vd-field-label">Координаты</span>
      <div class="vd-coords">
        <span class="vd-coords-icon">📍</span>
        <span class="vd-coords-text">${coordsStr}</span>
        <button class="vd-coords-copy" onclick="navigator.clipboard.writeText('${coordsStr}').then(()=>{this.textContent='✓';setTimeout(()=>this.textContent='копировать',1200)})">копировать</button>
        <a class="vd-coords-copy" href="${yandexUrl}" target="_blank" rel="noopener" style="text-decoration:none">Я.Карты ↗</a>
      </div>
    </div>
  `;
}

// Закрытие шторки: клик по крестику, Escape
document.addEventListener('DOMContentLoaded', () => {
  const closeBtn = document.getElementById('vd-close');
  if (closeBtn) closeBtn.addEventListener('click', closeViolationDrawer);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeViolationDrawer();
  });

  // Сброс фильтра районов
  const raionReset = document.getElementById('raion-filter-reset');
  if (raionReset) {
    raionReset.addEventListener('click', e => {
      e.stopPropagation();
      state.raionFilter.clear();
      if (raionsGeoLayer) {
        raionsGeoLayer.eachLayer(l => l.setStyle(raionStyle(l.feature)));
      }
      updateRaionFilterChip();
      scheduleReload();
    });
  }
});

function popupHTML(v) {
  const overdueBadge = v.is_overdue
    ? `<span class="popup-overdue-badge">просрочено</span>` : '';
  const fields = [];
  const add = (label, value) => { if (value) fields.push([label, value]); };

  add('Нарушение', v.violation_name);
  add('Адрес', v.address);
  add('Округ', v.district_name);
  add('Район', v.raion);
  add('Вид объекта', v.object_kind);
  add('Элемент', v.object_element);
  add('Балансодержатель', v.balance_holder);
  add('Подрядчик', v.contractor);
  add('Подразделение', v.department);
  add('Ответственный', v.responsible);
  if (v.survey_date) add('Обследовано', formatDateTime(v.survey_date));
  if (v.fix_deadline) add('Срок устранения', formatDate(v.fix_deadline) + (v.is_overdue ? ' ⚠' : ''));
  if (v.last_fix_mark_date) add('Отметка об устранении', formatDate(v.last_fix_mark_date));
  add('Критичность', v.criticality === 'Да' ? '⚠ Да' : v.criticality);
  add('Тип', v.violation_type);
  add('Вид', v.violation_kind);
  if (v.koap_article) add('Статья КоАП', v.koap_article);
  if (v.control_count) add('Контролей', v.control_count);
  if (v.description) add('Описание', v.description);
  if (v.comment) add('Комментарий', v.comment);

  const fieldsHTML = fields.map(([l, val]) =>
    `<div class="popup-field"><span class="label">${esc(l)}</span><span class="value">${esc(val)}</span></div>`
  ).join('');

  // Фото — превью + клик открывает в новой вкладке
  const photos = [];
  if (v.photo_violation_url) photos.push(['📷 Фото нарушения', v.photo_violation_url]);
  if (v.photo_fix_url) photos.push(['✓ Фото устранения', v.photo_fix_url]);
  if (v.photo_control_url) photos.push(['🔍 Фото контроля', v.photo_control_url]);

  const photosHTML = photos.length ? `
    <div class="popup-photos">
      ${photos.map(([label, url]) => `
        <a class="popup-photo" href="${esc(url)}" target="_blank" rel="noopener" title="Открыть оригинал">
          <img class="popup-photo-img" src="${esc(url)}" alt="${esc(label)}"
               onerror="this.style.display='none';this.parentElement.querySelector('.popup-photo-label').style.padding='30px 8px';" />
          <div class="popup-photo-label">${esc(label)}</div>
        </a>
      `).join('')}
    </div>
  ` : '';

  return `
    <div class="popup-card">
      <div class="popup-header">
        <div>
          ${v.violation_number ? `<div class="popup-violation-no">№ ${esc(v.violation_number)}</div>` : ''}
          <div class="popup-title">${esc(v.violation_name || 'Нарушение')}</div>
        </div>
        <div>
          <span class="popup-status-tag" style="background:${v.status_color}1a;color:${v.status_color}">
            <span class="dot" style="background:${v.status_color}"></span>${esc(v.status_label)}
          </span>
          ${overdueBadge}
        </div>
      </div>
      ${fieldsHTML}
      ${photosHTML}
    </div>
  `;
}


// ── Экспорты для остального кода ──
export {
  pickH3Level, getViewportBbox, applyBaseLayer, updateMapTileForTheme,
  clearAllLayers, loadDistrictsLayer, loadRaionsLayer,
  toggleRaion, toggleRaionsLayer, toggleDistrict, refreshDistrictsStyle,
  renderMap, renderH3Grid, renderHotspots, renderInferredObjects,
  renderPoints, renderClusters, renderHeat, renderChoropleth,
  showLegend, updateLegend, openViolationDrawer, closeViolationDrawer,
  onMapBboxChange, colorScale, heatClass, initBaseLayerSelect,
};
// Доступ к объекту карты для main.js (event binding при инициализации)
export function getMap() { return map; }
export function invalidateMapSize() { map.invalidateSize(); }
export function bindMapEvents() {
  map.on('moveend zoomend', onMapBboxChange);
  map.on('zoomend', () => {
    if (heatLayer && map.hasLayer(heatLayer)) {
      const params = computeHeatParams(map.getZoom());
      heatLayer.setOptions(params);
    }
  });
}

// Регистрируем смену tile при смене темы (было: setTheme→updateMapTileForTheme)
onThemeChange((theme) => updateMapTileForTheme(theme));

// ════════════ ПОИСК НАРУШЕНИЯ НА КАРТЕ ════════════
// Слой подсветки найденного нарушения (пульсирующий маркер поверх остальных)
let _searchHighlight = null;
let _searchDebounce = null;

function clearSearchHighlight() {
  if (_searchHighlight) {
    map.removeLayer(_searchHighlight);
    _searchHighlight = null;
  }
}

function highlightOnMap(item) {
  clearSearchHighlight();
  if (item.lat == null || item.lon == null) {
    showToast('У этого нарушения нет координат', 'warn');
    return;
  }
  const color = NORM_STATUS_COLORS[item.status] || '#4e9eff';
  // Пульсирующий маркер + постоянный popup
  _searchHighlight = L.circleMarker([item.lat, item.lon], {
    radius: 14, fillColor: color, color: '#fff', weight: 3,
    fillOpacity: 0.9, className: 'search-pulse',
  }).addTo(map);
  const label = item.violation || 'Нарушение';
  const num = item.number ? `<br><span style="opacity:.7">№ ${esc(item.number)}</span>` : '';
  _searchHighlight.bindPopup(
    `<b>${esc(label)}</b>${num}<br>${esc(item.address || '')}` +
    (item.balance_holder ? `<br><span style="opacity:.7">${esc(item.balance_holder)}</span>` : ''),
    { autoClose: false }
  ).openPopup();
  map.flyTo([item.lat, item.lon], 16, { duration: 0.8 });
}

function renderSearchResults(results) {
  const box = document.getElementById('map-search-results');
  if (!box) return;
  if (!results.length) {
    box.innerHTML = '<div class="map-search-empty">Ничего не найдено</div>';
    box.style.display = 'block';
    return;
  }
  box.innerHTML = results.map((r, i) => {
    const st = NORM_STATUS_LABELS[r.status] || r.status || '';
    const noGeo = (r.lat == null || r.lon == null) ? ' <span class="msr-nogeo">нет коорд.</span>' : '';
    return `
      <div class="map-search-item" data-idx="${i}">
        <div class="msr-title">${esc(r.violation || 'Нарушение')}${noGeo}</div>
        <div class="msr-sub">${r.number ? '№ ' + esc(r.number) + ' · ' : ''}${esc(r.address || '—')}</div>
        <div class="msr-meta">${esc(r.balance_holder || '')} <span class="msr-status">${esc(st)}</span></div>
      </div>`;
  }).join('');
  box.style.display = 'block';
  // Клик по результату → подсветка и зум
  box.querySelectorAll('.map-search-item').forEach(el => {
    el.addEventListener('click', () => {
      const item = results[parseInt(el.dataset.idx, 10)];
      highlightOnMap(item);
      box.style.display = 'none';
    });
  });
}

async function doMapSearch(q) {
  const box = document.getElementById('map-search-results');
  if (!q || q.trim().length < 2) {
    if (box) box.style.display = 'none';
    return;
  }
  try {
    const data = await api(`/api/objects/search?q=${encodeURIComponent(q.trim())}&limit=50`);
    const results = data.results || [];
    renderSearchResults(results);
    // Если ровно одно совпадение — сразу подсветить и приблизить
    if (results.length === 1) {
      highlightOnMap(results[0]);
      if (box) box.style.display = 'none';
    }
  } catch (e) {
    showToast('Ошибка поиска', 'error');
  }
}

export function bindMapSearch() {
  const input = document.getElementById('map-search-input');
  const clearBtn = document.getElementById('map-search-clear');
  const box = document.getElementById('map-search-results');
  if (!input) return;

  input.addEventListener('input', () => {
    const v = input.value;
    if (clearBtn) clearBtn.style.display = v ? 'flex' : 'none';
    clearTimeout(_searchDebounce);
    _searchDebounce = setTimeout(() => doMapSearch(v), 350);
  });
  // Enter — искать сразу (без ожидания дебаунса)
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { clearTimeout(_searchDebounce); doMapSearch(input.value); }
    if (e.key === 'Escape') { box && (box.style.display = 'none'); input.blur(); }
  });
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      input.value = '';
      clearBtn.style.display = 'none';
      if (box) box.style.display = 'none';
      clearSearchHighlight();
      input.focus();
    });
  }
  // Клик вне поиска — скрыть выпадашку
  document.addEventListener('click', (e) => {
    const wrap = document.getElementById('map-search');
    if (wrap && !wrap.contains(e.target) && box) box.style.display = 'none';
  });
}
