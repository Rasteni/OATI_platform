/* ═══════════════════════════════════════════════════════════════
   state.js — глобальное состояние приложения + сборка query-строки.
   Единственный источник правды о текущих фильтрах.
   ═══════════════════════════════════════════════════════════════ */
import { NORM_STATUS_ORDER } from './core/const.js';

export const state = {
  modes: new Set(['points']),  // активные режимы карты (можно комбинировать)
  statusFilter: new Set(NORM_STATUS_ORDER),
  districtFilter: new Set(),
  raionFilter: new Set(),       // фильтр по районам (Set<int>)
  multiFilters: {
    violation_names: new Set(),
    object_kinds: new Set(),
    departments: new Set(),
    responsibles: new Set(),
    balance_holders: new Set(),
    contractors: new Set(),
  },
  dateFrom: null, dateTo: null,
  onlyOverdue: false, onlyCritical: false,
  choroplethMetric: 'density',
  filterValues: null,           // данные из /api/objects/filters
  h3Level: 'auto',              // 'auto' | 8 | 9 | 10
  showRaions: false,
  linkDashboard: false,         // дашборд по видимой области карты
  currentBbox: null,            // последний bbox от карты
};

// Справочники — заполняются при старте
export const districts = [];   // {id, code, name, full_name}
export const raionsCache = []; // {id, name, district_id}

export function buildQuery(extra = {}, opts = {}) {
  // opts.useViewportBbox: добавить bbox карты для дашборд-запросов
  const p = new URLSearchParams();
  for (const s of state.statusFilter) p.append('statuses', s);
  for (const id of state.districtFilter) p.append('district_ids', id);
  for (const id of state.raionFilter) p.append('raion_ids', id);
  for (const v of state.multiFilters.violation_names) p.append('violation_names', v);
  for (const v of state.multiFilters.object_kinds) p.append('object_kinds', v);
  for (const v of state.multiFilters.departments) p.append('departments', v);
  for (const v of state.multiFilters.responsibles) p.append('responsibles', v);
  for (const v of state.multiFilters.balance_holders) p.append('balance_holders', v);
  for (const v of state.multiFilters.contractors) p.append('contractors', v);
  if (state.dateFrom) p.set('date_from', state.dateFrom);
  if (state.dateTo) p.set('date_to', state.dateTo);
  if (state.onlyOverdue) p.set('only_overdue', 'true');
  if (state.onlyCritical) p.set('criticality', 'Да');
  if (opts.useViewportBbox && state.linkDashboard && state.currentBbox) {
    p.set('bbox', state.currentBbox);
  }
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  return p.toString();
}
