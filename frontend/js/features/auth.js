/* ═══════════════════════════════════════════════════════════════
   features/auth.js — логин, logout, виджет пользователя в шапке.

   currentUser экспортируется как геттер getCurrentUser() — другие
   модули (share) спрашивают текущего юзера через него.

   Зависимость на reloadEverything разорвана через колбэк
   onAuthChange() — main.js регистрирует перезагрузку данных.
   ═══════════════════════════════════════════════════════════════ */
import { api } from '../core/api.js';
import { showToast } from '../core/toast.js';
import { ROLE_LABELS } from '../core/const.js';

let currentUser = null;

export function getCurrentUser() {
  return currentUser;
}

// Колбэки при смене пользователя (login/logout) — main.js вешает reload
const authChangeCallbacks = [];
export function onAuthChange(cb) {
  authChangeCallbacks.push(cb);
}
function fireAuthChange() {
  for (const cb of authChangeCallbacks) {
    try { cb(currentUser); } catch (e) { /* noop */ }
  }
}

export function showLoginModal(reason) {
  const modal = document.getElementById('login-modal');
  if (!modal) return;
  // При открытии всегда стартуем в режиме входа (если переключатель видим — юзер сможет перейти на регистрацию сам)
  setAuthMode('login');
  modal.style.display = 'flex';
  const err = document.getElementById('login-error');
  if (err) {
    if (reason) {
      err.textContent = reason;
      err.style.display = '';
    } else {
      err.style.display = 'none';
    }
  }
  setTimeout(() => document.getElementById('login-username')?.focus(), 50);
}

export function hideLoginModal() {
  const modal = document.getElementById('login-modal');
  if (modal) modal.style.display = 'none';
}

export function renderUserWidget(user) {
  currentUser = user;
  const btnLogin = document.getElementById('btn-login');
  const btnLogout = document.getElementById('btn-logout');
  const info = document.getElementById('user-info');
  const nameEl = document.getElementById('user-info-name');
  const roleEl = document.getElementById('user-info-role');

  if (!btnLogin || !info) return;

  if (user) {
    btnLogin.style.display = 'none';
    info.style.display = '';
    btnLogout.style.display = '';
    if (nameEl) nameEl.textContent = user.full_name || user.username;
    if (roleEl) {
      roleEl.textContent = ROLE_LABELS[user.role] || user.role;
      roleEl.className = 'user-info-role role-' + user.role;
    }
    // Кнопки журнала и управления пользователями — только админу
    const btnAudit = document.getElementById('btn-audit');
    if (btnAudit) btnAudit.style.display = (user.role === 'admin') ? '' : 'none';
    const btnUsers = document.getElementById('btn-users');
    if (btnUsers) btnUsers.style.display = (user.role === 'admin') ? '' : 'none';
    // Сменить свой пароль — любой залогиненный
    const btnPwd = document.getElementById('btn-change-password');
    if (btnPwd) btnPwd.style.display = '';
  } else {
    btnLogin.style.display = '';
    info.style.display = 'none';
    btnLogout.style.display = 'none';
    const btnAudit = document.getElementById('btn-audit');
    if (btnAudit) btnAudit.style.display = 'none';
    const btnUsers = document.getElementById('btn-users');
    if (btnUsers) btnUsers.style.display = 'none';
    const btnPwd = document.getElementById('btn-change-password');
    if (btnPwd) btnPwd.style.display = 'none';
  }
}

export async function loadAuthStatus() {
  try {
    const status = await api('/api/auth/status');
    renderUserWidget(status.user);
    if (status.auth_required && !status.authenticated) {
      showLoginModal();
    }
    return status;
  } catch (e) {
    renderUserWidget(null);
    return null;
  }
}

async function doLogin(username, password) {
  const submitBtn = document.getElementById('login-submit');
  const err = document.getElementById('login-error');
  if (submitBtn) submitBtn.disabled = true;
  if (err) err.style.display = 'none';
  try {
    const user = await api('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    renderUserWidget(user);
    hideLoginModal();
    showToast(`Добро пожаловать, ${user.full_name || user.username}!`, 'success');
    fireAuthChange();
  } catch (e) {
    if (err) {
      err.textContent = e.message || 'Ошибка входа';
      err.style.display = '';
    }
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

async function doLogout() {
  try {
    await api('/api/auth/logout', { method: 'POST' });
  } catch (e) { /* logout всё равно идёт */ }
  // Жёсткая перезагрузка страницы — гарантированно сбрасывает всё состояние
  // (данные дашборда, карту, фильтры) и показывает экран входа.
  window.location.reload();
}

// ── Регистрация: переключение режима модалки ──
let authMode = 'login';  // 'login' | 'register'

function setAuthMode(mode) {
  authMode = mode;
  const isReg = mode === 'register';
  document.getElementById('login-title').textContent =
    isReg ? 'Регистрация' : 'Вход в систему';
  document.getElementById('login-submit').textContent =
    isReg ? 'Создать аккаунт' : 'Войти';
  // Поля регистрации
  document.querySelectorAll('.register-only').forEach(el => {
    el.style.display = isReg ? '' : 'none';
  });
  // autocomplete на пароле меняется (новый ≠ существующий)
  const pwd = document.getElementById('login-password');
  if (pwd) pwd.autocomplete = isReg ? 'new-password' : 'current-password';
  // Подпись переключателя
  const switchText = document.getElementById('login-switch-text');
  const switchLink = document.getElementById('login-switch-link');
  if (switchText && switchLink) {
    if (isReg) {
      switchText.textContent = 'Уже есть аккаунт?';
      switchLink.textContent = 'Войти';
    } else {
      switchText.textContent = 'Ещё нет аккаунта?';
      switchLink.textContent = 'Зарегистрироваться';
    }
  }
  // Сброс ошибки
  const err = document.getElementById('login-error');
  if (err) err.style.display = 'none';
}

async function doRegister(username, password, fullName, email) {
  const submitBtn = document.getElementById('login-submit');
  const err = document.getElementById('login-error');
  if (submitBtn) submitBtn.disabled = true;
  if (err) err.style.display = 'none';
  try {
    await api('/api/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username, password,
        full_name: fullName || null,
        email: email || null,
      }),
    });
    // Сразу логинимся под новым аккаунтом
    showToast('Аккаунт создан, входим…', 'success');
    await doLogin(username, password);
  } catch (e) {
    if (err) {
      err.textContent = e.message || 'Ошибка регистрации';
      err.style.display = '';
    }
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

// Проверяем у сервера разрешена ли регистрация и показываем/прячем переключатель
async function setupRegistrationSwitch() {
  try {
    const res = await api('/api/auth/registration-enabled');
    if (res?.enabled) {
      const row = document.getElementById('login-switch-row');
      if (row) row.style.display = '';
    }
  } catch (e) { /* endpoint может быть недоступен — это ок */ }
}

// Навешивает обработчики формы логина. Вызывается из main.js.
export function initAuth() {
  document.getElementById('btn-login')?.addEventListener('click', () => showLoginModal());
  document.getElementById('btn-logout')?.addEventListener('click', doLogout);
  document.getElementById('login-close')?.addEventListener('click', hideLoginModal);
  document.getElementById('login-modal')?.addEventListener('click', e => {
    if (e.target.id === 'login-modal') hideLoginModal();
  });
  document.getElementById('login-form')?.addEventListener('submit', e => {
    e.preventDefault();
    const u = document.getElementById('login-username').value.trim();
    const p = document.getElementById('login-password').value;
    if (!u || !p) return;
    if (authMode === 'register') {
      const fullName = document.getElementById('login-fullname')?.value.trim();
      const email = document.getElementById('login-email')?.value.trim();
      doRegister(u, p, fullName, email);
    } else {
      doLogin(u, p);
    }
  });
  // Переключение режима
  document.getElementById('login-switch-link')?.addEventListener('click', e => {
    e.preventDefault();
    setAuthMode(authMode === 'login' ? 'register' : 'login');
  });

  // 401 → показываем login
  window.addEventListener('unhandledrejection', e => {
    if (e.reason?.status === 401 && e.reason?.errorCode === 'AUTH_REQUIRED') {
      renderUserWidget(null);
      showLoginModal('Сессия истекла или требуется вход');
    }
  });

  // Проверка флага регистрации (показать/скрыть переключатель)
  setupRegistrationSwitch();

  // Загружаем статус при старте
  loadAuthStatus();
}
