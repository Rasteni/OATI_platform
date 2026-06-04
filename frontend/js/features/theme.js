/* ═══════════════════════════════════════════════════════════════
   features/theme.js — переключение тёмной / светлой темы.
   Сохраняется в localStorage, по умолчанию — системные предпочтения.

   Чтобы не создавать цикл theme→map, map-слой регистрирует свой
   колбэк через onThemeChange(). theme.js не импортирует map.
   ═══════════════════════════════════════════════════════════════ */

const THEME_KEY = 'oati_theme';

// Колбэки которые вызываются при смене темы (например смена tile карты)
const themeChangeCallbacks = [];

export function onThemeChange(cb) {
  themeChangeCallbacks.push(cb);
}

export function getTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === 'light' || saved === 'dark') return saved;
  if (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) {
    return 'light';
  }
  return 'dark';
}

export function setTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem(THEME_KEY, theme);
  for (const cb of themeChangeCallbacks) {
    try { cb(theme); } catch (e) { /* карта может быть ещё не готова */ }
  }
}

export function toggleTheme() {
  const current = document.documentElement.getAttribute('data-theme') || getTheme();
  setTheme(current === 'light' ? 'dark' : 'light');
}

// Инициализация — вызывается из main.js (или сразу при импорте для anti-flash)
export function initTheme() {
  // Применяем тему как можно раньше, чтобы не было вспышки
  setTheme(getTheme());

  // Следим за системными настройками если пользователь не зафиксировал выбор
  if (window.matchMedia) {
    window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', e => {
      if (!localStorage.getItem(THEME_KEY + '_explicit')) {
        setTheme(e.matches ? 'light' : 'dark');
      }
    });
  }

  // Кнопка переключения в шапке
  const btn = document.getElementById('btn-theme-toggle');
  if (btn) {
    btn.addEventListener('click', () => {
      toggleTheme();
      localStorage.setItem(THEME_KEY + '_explicit', '1');
    });
  }
}

// Применяем тему немедленно при импорте модуля (anti-flash),
// до того как main.js дойдёт до initTheme — дублирование безопасно.
setTheme(getTheme());
