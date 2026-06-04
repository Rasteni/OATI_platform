/* ═══════════════════════════════════════════════════════════════
   palette.js — центральные цветовые палитры для всех виджетов и карты.

   Две схемы интенсивности (low → high):
   1. 'green-red'  — от зелёного к красному (классический heat)
   2. 'purple'     — от светло-фиолетового (50) к тёмному (800)

   Выбранная палитра хранится в localStorage. Все цветовые функции
   (карта, heatmap, хороплет, миникарта, бары) берут цвет отсюда —
   меняешь палитру в одном месте, меняется везде.
   ═══════════════════════════════════════════════════════════════ */

const PALETTE_KEY = 'oati_palette';

// Контрольные точки (low→high) как RGB. Интерполяция между ними даёт градиент.
const PALETTES = {
  'green-red': {
    label: 'Зелёный → Красный',
    // зелёный (мало) → жёлтый → оранжевый → красный (много)
    stops: [
      [22, 163, 74],   // green-600
      [132, 204, 22],  // lime-500
      [234, 179, 8],   // yellow-500
      [234, 88, 12],   // orange-600
      [185, 28, 28],   // red-700
    ],
    // 5 ступеней для CSS-классов heat-0..heat-4 (фон карточек)
    classColors: ['#16a34a', '#84cc16', '#eab308', '#ea580c', '#b91c1c'],
  },
  'purple': {
    // Палитра из ТЗ: от светлой (50) к тёмной (800)
    label: 'Светло-фиолетовый → Тёмный',
    stops: [
      [246, 205, 224], // 100 #F6CDE0
      [238, 162, 197], // 200 #EEA2C5
      [223, 75, 144],  // 400 #DF4B90
      [166, 30, 93],   // 600 #A61E5D
      [80, 14, 45],    // 800 #500E2D
    ],
    classColors: ['#F6CDE0', '#EEA2C5', '#DF4B90', '#A61E5D', '#500E2D'],
  },
};

let _current = null;

export function getPaletteName() {
  if (_current) return _current;
  const saved = localStorage.getItem(PALETTE_KEY);
  _current = (saved && PALETTES[saved]) ? saved : 'green-red';
  return _current;
}

export function setPalette(name) {
  if (!PALETTES[name]) return;
  _current = name;
  localStorage.setItem(PALETTE_KEY, name);
  for (const cb of paletteChangeCallbacks) {
    try { cb(name); } catch (e) { /* noop */ }
  }
}

export function listPalettes() {
  return Object.entries(PALETTES).map(([key, p]) => ({ key, label: p.label }));
}

// Колбэки при смене палитры — main.js перерисовывает карту и дашборд
const paletteChangeCallbacks = [];
export function onPaletteChange(cb) {
  paletteChangeCallbacks.push(cb);
}

// Главная функция: ratio 0..1 → CSS rgb() строка по текущей палитре.
export function scaleColor(ratio) {
  const r = Math.max(0, Math.min(1, ratio || 0));
  const stops = PALETTES[getPaletteName()].stops;
  const idx = Math.min(stops.length - 2, Math.floor(r * (stops.length - 1)));
  const t = r * (stops.length - 1) - idx;
  const a = stops[idx], b = stops[idx + 1];
  return `rgb(${Math.round(a[0] + (b[0] - a[0]) * t)},${Math.round(a[1] + (b[1] - a[1]) * t)},${Math.round(a[2] + (b[2] - a[2]) * t)})`;
}

// CSS linear-gradient из текущей палитры — для легенд карты под графиками.
// Берёт 5 stops палитры и строит горизонтальный градиент.
export function legendGradient() {
  const stops = PALETTES[getPaletteName()].stops;
  const parts = stops.map((s, i) => {
    const pct = Math.round((i / (stops.length - 1)) * 100);
    return `rgb(${s[0]},${s[1]},${s[2]}) ${pct}%`;
  });
  return `linear-gradient(90deg, ${parts.join(', ')})`;
}

// Ступенчатый класс heat-0..heat-4 для CSS-раскраски карточек.
export function scaleClass(ratio) {
  const r = Math.max(0, Math.min(1, ratio || 0));
  if (r < 0.15) return 'heat-0';
  if (r < 0.35) return 'heat-1';
  if (r < 0.6)  return 'heat-2';
  if (r < 0.82) return 'heat-3';
  return 'heat-4';
}

// Прямой доступ к 5 цветам текущей палитры (для CSS-переменных heat-0..4).
export function classColors() {
  return PALETTES[getPaletteName()].classColors;
}

// Применяет цвета текущей палитры в CSS-переменные --heat-0..--heat-4,
// чтобы карточки районов (которые используют классы heat-N) перекрашивались.
export function applyPaletteCssVars() {
  const colors = classColors();
  const root = document.documentElement;
  colors.forEach((c, i) => root.style.setProperty(`--heat-${i}`, c));
}
