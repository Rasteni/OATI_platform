/* ═══════════════════════════════════════════════════════════════
   core/const.js — статусы, цвета, лейблы. Чистые данные.
   ═══════════════════════════════════════════════════════════════ */

export const NORM_STATUS_ORDER = ['violation', 'critical', 'pending', 'closed', 'unknown'];

export const NORM_STATUS_LABELS = {
  violation: 'На устранении',
  critical:  'Критическое',
  closed:    'Снято с контроля',
  pending:   'Новое / в работе',
  unknown:   'Без статуса',
};

export const NORM_STATUS_COLORS = {
  violation: '#ef4444',
  critical:  '#ec4899',
  closed:    '#22c55e',
  pending:   '#3b82f6',
  unknown:   '#9ca3af',
};

export const ROLE_LABELS = {
  admin: 'Администратор',
  user:  'Пользователь',
};

export const AUDIT_ACTION_LABELS = {
  login: '🔓 Вход',
  login_failed: '⛔ Неудачный вход',
  logout: '🔒 Выход',
  import_file: '📥 Импорт файла',
  import_demo: '🧪 Демо-данные',
  import_mos: '🌐 Импорт data.mos',
  delete_all: '🗑 Удаление всех данных',
  recompute_geo: '🗺 Пересчёт геопривязки',
  recompute_clusters: '🔵 Пересчёт кластеров',
  snapshot_create: '📸 Создание снепшота',
  snapshot_revoke: '🚫 Отзыв снепшота',
  user_create: '👤 Создание пользователя',
  user_update: '✏️ Изменение пользователя',
};
