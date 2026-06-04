/* ═══════════════════════════════════════════════════════════════
   Снепшот-вьюер — рендерит застывшие данные дашборда из payload.
   Не обращается к живой БД, работает только с тем что заморожено.
   ═══════════════════════════════════════════════════════════════ */

// Применяем тему из localStorage (как на основной странице)
(function applyTheme() {
  const saved = localStorage.getItem('oati_theme');
  const theme = (saved === 'light' || saved === 'dark') ? saved
    : (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
  document.documentElement.setAttribute('data-theme', theme);
})();

const NORM_STATUS_LABELS = {
  violation: 'На устранении', critical: 'Критическое',
  closed: 'Снято с контроля', pending: 'Новое / в работе', unknown: 'Без статуса',
};
const NORM_STATUS_COLORS = {
  violation: '#ef4444', critical: '#ec4899', closed: '#22c55e',
  pending: '#3b82f6', unknown: '#9ca3af',
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function getToken() {
  const m = window.location.pathname.match(/\/s\/([^/?#]+)/);
  return m ? m[1] : null;
}

async function loadSnapshot() {
  const token = getToken();
  const content = document.getElementById('snap-content');
  if (!token) {
    content.innerHTML = '<div class="snap-error">Неверная ссылка</div>';
    return;
  }

  try {
    const res = await fetch(`/api/snapshots/${token}`);
    if (!res.ok) {
      let msg = 'Снепшот не найден';
      if (res.status === 410) msg = 'Срок действия ссылки истёк';
      try { const j = await res.json(); msg = j.message || msg; } catch {}
      content.innerHTML = `<div class="snap-error"><div style="font-size:32px">⏳</div><div>${esc(msg)}</div></div>`;
      return;
    }
    const data = await res.json();
    renderSnapshot(data);
  } catch (e) {
    content.innerHTML = `<div class="snap-error">Ошибка загрузки: ${esc(e.message)}</div>`;
  }
}

function renderSnapshot(data) {
  // Шапка
  document.getElementById('snap-title').textContent = data.title || 'Снепшот дашборда';
  const created = data.created_at ? new Date(data.created_at).toLocaleString('ru-RU') : '';
  const parts = [];
  if (data.created_by_name) parts.push(`автор: ${data.created_by_name}`);
  if (created) parts.push(`создан: ${created}`);
  if (data.filters_summary) parts.push(data.filters_summary);
  document.getElementById('snap-meta').textContent = parts.join(' · ');

  const p = data.payload || {};
  const content = document.getElementById('snap-content');
  content.innerHTML = '';

  // KPI плитки
  if (p.stats) {
    content.appendChild(renderKpis(p.stats));
  }

  // Индекс благополучия (если сохранён)
  if (p.wellbeing && p.wellbeing.composite != null) {
    content.appendChild(renderSnapWellbeing(p.wellbeing));
  }

  // Карта с точками + границами округов/районов (полноценный снепшот)
  if ((p.geojson && p.geojson.features && p.geojson.features.length) ||
      (p.districts_geojson && p.districts_geojson.features)) {
    const mapWrap = document.createElement('div');
    mapWrap.innerHTML = '<div id="snap-map"></div>';
    content.appendChild(mapWrap);
    setTimeout(() => renderMap(p.geojson, p.districts_geojson, p.raions_geojson), 50);
  }

  // Простые виджеты-таблицы из payload
  if (p.widgets) {
    const grid = document.createElement('div');
    grid.className = 'dashboard-grid';
    for (const w of p.widgets) {
      grid.appendChild(renderWidget(w));
    }
    content.appendChild(grid);
  }
}

function renderKpis(stats) {
  const wrap = document.createElement('div');
  wrap.className = 'dashboard-grid';
  wrap.style.marginBottom = '16px';

  const total = stats.total || 0;
  const by = stats.by_status || {};
  const kpis = [
    { label: 'Всего', value: total, color: 'var(--text)' },
    { label: 'На устранении', value: by.violation || 0, color: NORM_STATUS_COLORS.violation },
    { label: 'Критических', value: by.critical || 0, color: NORM_STATUS_COLORS.critical },
    { label: 'Просрочено', value: stats.overdue_count || 0, color: '#f59e0b' },
    { label: 'Снято', value: by.closed || 0, color: NORM_STATUS_COLORS.closed },
  ];
  for (const k of kpis) {
    const card = document.createElement('div');
    card.className = 'widget kpi-card col-2';
    card.innerHTML = `
      <div class="kpi-label">${esc(k.label)}</div>
      <div class="kpi-value" style="color:${k.color}">${k.value.toLocaleString('ru')}</div>
    `;
    wrap.appendChild(card);
  }
  return wrap;
}

function renderSnapWellbeing(wb) {
  const card = document.createElement('div');
  card.className = 'widget';
  card.style.marginBottom = '16px';
  const composite = wb.composite || 0;
  const ringColor = composite >= 80 ? '#2dba6e' : composite >= 60 ? '#7dd13f'
    : composite >= 40 ? '#f0a83a' : '#e84040';
  const subs = (wb.indices || []).map(ix => {
    const col = ix.value >= 70 ? '#2dba6e' : ix.value >= 45 ? '#f0a83a' : '#e84040';
    return `<div style="padding:8px 10px;background:var(--bg-elev);border:1px solid var(--border);border-radius:8px">
      <div style="display:flex;justify-content:space-between"><span style="font-size:12px">${esc(ix.label)}</span>
      <b style="font-family:var(--mono);color:${col}">${ix.value}</b></div>
      <div style="font-size:10px;color:var(--text-muted);font-family:var(--mono);margin-top:3px">вес ${ix.weight}% · ${esc(ix.formula)} = ${esc(ix.detail)}</div>
    </div>`;
  }).join('');
  card.innerHTML = `
    <div class="widget-title">Индекс благополучия города</div>
    <div class="widget-subtitle">Сводный коэффициент · ${esc(wb.grade || '')}</div>
    <div style="display:flex;align-items:center;gap:20px;margin:14px 0">
      <div style="font-family:var(--mono);font-size:48px;font-weight:800;color:${ringColor}">${composite}</div>
      <div style="font-size:12px;color:var(--text-muted);line-height:1.5">
        W = 0.40·Устранение + 0.25·Оперативность + 0.20·Безопасность + 0.15·Покрытие
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">${subs}</div>`;
  return card;
}

function renderMap(geojson, districtsGeo, raionsGeo) {
  const theme = document.documentElement.getAttribute('data-theme');
  const map = L.map('snap-map', { scrollWheelZoom: true, preferCanvas: true }).setView([55.75, 37.62], 10);
  // Убираем флаг и дефолтный prefix Leaflet
  map.attributionControl.setPrefix(false);
  const tileUrl = theme === 'light'
    ? 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png'
    : 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png';
  L.tileLayer(tileUrl, { maxZoom: 19, attribution: '© OSM, © CARTO' }).addTo(map);

  // Границы районов (тонкие, под округами)
  if (raionsGeo && raionsGeo.features && raionsGeo.features.length) {
    L.geoJSON(raionsGeo, {
      style: { color: '#5a6378', weight: 0.6, fillColor: '#4e9eff', fillOpacity: 0.04 },
      onEachFeature: (f, layer) => {
        const pr = f.properties || {};
        layer.bindTooltip(`${pr.name || ''} · нарушений: ${pr.count || 0}`, { sticky: true });
      },
    }).addTo(map);
  }
  // Границы округов (заметнее, поверх районов)
  if (districtsGeo && districtsGeo.features && districtsGeo.features.length) {
    L.geoJSON(districtsGeo, {
      style: { color: '#4e9eff', weight: 1.5, fillColor: '#4e9eff', fillOpacity: 0.05 },
      onEachFeature: (f, layer) => {
        const pr = f.properties || {};
        layer.bindTooltip(`<b>${pr.code || ''}</b> · ${pr.name || ''}<br>нарушений: ${pr.count || 0}`, { sticky: true });
      },
    }).addTo(map);
  }

  const markers = [];
  if (geojson && geojson.features) {
    for (const f of geojson.features) {
      const c = f.geometry?.coordinates;
      if (!c || c[0] == null || c[1] == null) continue;
      const props = f.properties || {};
      const color = NORM_STATUS_COLORS[props.norm_status] || '#888';
      const m = L.circleMarker([c[1], c[0]], {
        radius: 5, fillColor: color, color: '#fff',
        weight: 1, fillOpacity: 0.8,
      });
      const label = props.violation_name || props.status || 'Нарушение';
      m.bindPopup(`<b>${esc(label)}</b><br>${esc(props.address || '')}`);
      markers.push(m);
    }
  }
  if (markers.length) {
    const group = L.featureGroup(markers).addTo(map);
    try { map.fitBounds(group.getBounds().pad(0.1)); } catch {}
  } else if (districtsGeo && districtsGeo.features && districtsGeo.features.length) {
    // Если точек нет — центрируем по границам округов
    try {
      const dl = L.geoJSON(districtsGeo);
      map.fitBounds(dl.getBounds().pad(0.05));
    } catch {}
  }
}

function renderWidget(w) {
  const card = document.createElement('div');
  card.className = 'widget ' + (w.col || 'col-6');
  let html = `<div class="widget-header"><div><div class="widget-title">${esc(w.title || '')}</div>`;
  if (w.subtitle) html += `<div class="widget-subtitle">${esc(w.subtitle)}</div>`;
  html += `</div></div>`;

  if (w.type === 'table' && w.rows) {
    html += '<table class="data-table"><thead><tr>';
    for (const h of (w.headers || [])) html += `<th>${esc(h)}</th>`;
    html += '</tr></thead><tbody>';
    for (const row of w.rows) {
      html += '<tr>';
      row.forEach((cell, i) => {
        const cls = i === 0 ? 'col-name' : 'num';
        html += `<td class="${cls}">${esc(cell)}</td>`;
      });
      html += '</tr>';
    }
    html += '</tbody></table>';
  } else if (w.type === 'bars' && w.items) {
    const max = Math.max(...w.items.map(i => i.value), 1);
    html += '<div style="display:flex;flex-direction:column;gap:6px;margin-top:8px">';
    for (const item of w.items) {
      const pct = (item.value / max) * 100;
      html += `
        <div style="display:grid;grid-template-columns:1fr 50px;gap:8px;align-items:center">
          <div style="position:relative;height:22px;background:var(--overlay-subtle);border-radius:4px;overflow:hidden">
            <div style="position:absolute;inset:0;width:${pct}%;background:${item.color || 'var(--accent)'};opacity:0.3"></div>
            <div style="position:absolute;inset:0;padding:0 8px;display:flex;align-items:center;font-size:11px">${esc(item.label)}</div>
          </div>
          <div style="font-family:var(--mono);font-size:12px;text-align:right">${item.value.toLocaleString('ru')}</div>
        </div>`;
    }
    html += '</div>';
  }
  card.innerHTML = html;
  return card;
}

loadSnapshot();
