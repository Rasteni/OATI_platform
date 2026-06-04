/* ═══════════════════════════════════════════════════════════════
   features/users.js — управление пользователями (только админ)
   и смена собственного пароля (любой пользователь).
   ═══════════════════════════════════════════════════════════════ */
import { api } from '../core/api.js';
import { esc, formatDate, formatDateTime } from '../core/utils.js';
import { showToast } from '../core/toast.js';
import { ROLE_LABELS } from '../core/const.js';
import { getCurrentUser } from './auth.js';

// ── Список пользователей (модалка) ──
async function openUsersModal() {
  const modal = document.getElementById('users-modal');
  const list = document.getElementById('users-list');
  if (!modal || !list) return;
  modal.style.display = 'flex';
  list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-faint)">Загрузка…</div>';
  try {
    const data = await api('/api/users');
    renderUsersList(data.users || []);
  } catch (e) {
    list.innerHTML = `<div style="padding:20px;color:var(--status-violation)">Ошибка: ${esc(e.message)}</div>`;
  }
}

function hideUsersModal() {
  document.getElementById('users-modal').style.display = 'none';
}

function renderUsersList(users) {
  const list = document.getElementById('users-list');
  if (!users.length) {
    list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-faint)">Пользователей нет</div>';
    return;
  }
  const me = getCurrentUser();
  let html = '<table class="data-table"><thead><tr>';
  html += '<th>Логин</th><th>Имя</th><th>Роль</th><th>Активен</th><th>Последний вход</th><th></th>';
  html += '</tr></thead><tbody>';
  for (const u of users) {
    const isSelf = me && u.id === me.id;
    const lastLogin = u.last_login_at ? formatDateTime(u.last_login_at) : '—';
    html += `<tr${u.is_active ? '' : ' style="opacity:0.55"'}>
      <td><strong>${esc(u.username)}</strong>${isSelf ? ' <span style="color:var(--accent);font-size:10px">(вы)</span>' : ''}</td>
      <td>${esc(u.full_name || '—')}</td>
      <td>${esc(ROLE_LABELS[u.role] || u.role)}</td>
      <td>${u.is_active ? '✓' : '—'}</td>
      <td style="font-family:var(--mono);font-size:10.5px;color:var(--text-muted)">${esc(lastLogin)}</td>
      <td style="white-space:nowrap">
        <button class="btn" data-user-edit="${u.id}" style="padding:4px 8px;font-size:11px">✎</button>
        ${isSelf ? '' : `<button class="btn" data-user-delete="${u.id}" data-username="${esc(u.username)}" style="padding:4px 8px;font-size:11px;color:var(--status-violation)">×</button>`}
      </td>
    </tr>`;
  }
  html += '</tbody></table>';
  list.innerHTML = html;

  // Делегирование событий
  list.querySelectorAll('[data-user-edit]').forEach(btn => {
    btn.addEventListener('click', () => {
      const id = +btn.dataset.userEdit;
      const u = users.find(x => x.id === id);
      if (u) openUserForm(u);
    });
  });
  list.querySelectorAll('[data-user-delete]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const id = +btn.dataset.userDelete;
      const username = btn.dataset.username;
      if (!confirm(`Удалить пользователя ${username}? Это действие необратимо.`)) return;
      try {
        await api(`/api/users/${id}`, { method: 'DELETE' });
        showToast(`Пользователь ${username} удалён`, 'success');
        openUsersModal();  // перерисовать
      } catch (e) {
        showToast('Ошибка: ' + e.message, 'err');
      }
    });
  });
}

// ── Форма создания/редактирования ──
function openUserForm(user = null) {
  const isEdit = user !== null;
  document.getElementById('user-form-title').textContent =
    isEdit ? `Редактировать: ${user.username}` : 'Новый пользователь';
  document.getElementById('user-form-id').value = isEdit ? user.id : '';
  const usernameField = document.getElementById('user-form-username');
  usernameField.value = isEdit ? user.username : '';
  usernameField.disabled = isEdit;  // логин не меняем
  document.getElementById('user-form-fullname').value = isEdit ? (user.full_name || '') : '';
  document.getElementById('user-form-email').value = isEdit ? (user.email || '') : '';
  document.getElementById('user-form-password').value = '';
  document.getElementById('user-form-password').required = !isEdit;
  document.getElementById('user-form-password-required').style.display = isEdit ? 'none' : '';
  document.getElementById('user-form-password-hint').style.display = isEdit ? '' : 'none';
  document.getElementById('user-form-role').value = isEdit ? user.role : 'user';
  document.getElementById('user-form-active-row').style.display = isEdit ? '' : 'none';
  document.getElementById('user-form-active').checked = isEdit ? user.is_active : true;
  document.getElementById('user-form-error').style.display = 'none';
  document.getElementById('user-form-modal').style.display = 'flex';
  setTimeout(() => {
    if (!isEdit) usernameField.focus();
    else document.getElementById('user-form-fullname').focus();
  }, 50);
}

function hideUserForm() {
  document.getElementById('user-form-modal').style.display = 'none';
}

async function submitUserForm(e) {
  e.preventDefault();
  const id = document.getElementById('user-form-id').value;
  const isEdit = !!id;
  const errEl = document.getElementById('user-form-error');
  const submitBtn = document.getElementById('user-form-submit');
  errEl.style.display = 'none';
  submitBtn.disabled = true;

  const body = {
    full_name: document.getElementById('user-form-fullname').value.trim() || null,
    email: document.getElementById('user-form-email').value.trim() || null,
    role: document.getElementById('user-form-role').value,
  };
  const password = document.getElementById('user-form-password').value;
  if (password) body.password = password;
  if (isEdit) {
    body.is_active = document.getElementById('user-form-active').checked;
  } else {
    body.username = document.getElementById('user-form-username').value.trim();
    if (!body.password) {
      errEl.textContent = 'Пароль обязателен для нового пользователя';
      errEl.style.display = '';
      submitBtn.disabled = false;
      return;
    }
  }

  try {
    const url = isEdit ? `/api/users/${id}` : '/api/users';
    const method = isEdit ? 'PATCH' : 'POST';
    await api(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    hideUserForm();
    showToast(isEdit ? 'Изменения сохранены' : 'Пользователь создан', 'success');
    openUsersModal();  // обновить список
  } catch (e) {
    errEl.textContent = e.message || 'Ошибка';
    errEl.style.display = '';
  } finally {
    submitBtn.disabled = false;
  }
}

// ── Смена своего пароля ──
function openPasswordModal() {
  const modal = document.getElementById('password-modal');
  if (!modal) return;
  document.getElementById('password-form').reset();
  document.getElementById('password-error').style.display = 'none';
  modal.style.display = 'flex';
  setTimeout(() => document.getElementById('password-old')?.focus(), 50);
}

function hidePasswordModal() {
  document.getElementById('password-modal').style.display = 'none';
}

async function submitPasswordForm(e) {
  e.preventDefault();
  const errEl = document.getElementById('password-error');
  const submitBtn = document.getElementById('password-submit');
  const oldPwd = document.getElementById('password-old').value;
  const newPwd = document.getElementById('password-new').value;
  const confirmPwd = document.getElementById('password-confirm').value;
  errEl.style.display = 'none';

  if (newPwd !== confirmPwd) {
    errEl.textContent = 'Новые пароли не совпадают';
    errEl.style.display = '';
    return;
  }
  if (newPwd === oldPwd) {
    errEl.textContent = 'Новый пароль должен отличаться от старого';
    errEl.style.display = '';
    return;
  }

  submitBtn.disabled = true;
  try {
    await api('/api/users/me/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }),
    });
    hidePasswordModal();
    showToast('Пароль изменён', 'success');
  } catch (e) {
    errEl.textContent = e.message || 'Ошибка';
    errEl.style.display = '';
  } finally {
    submitBtn.disabled = false;
  }
}

// ── Init ──
export function initUsers() {
  // Управление пользователями (админ)
  document.getElementById('btn-users')?.addEventListener('click', openUsersModal);
  document.getElementById('users-close')?.addEventListener('click', hideUsersModal);
  document.getElementById('users-modal')?.addEventListener('click', e => {
    if (e.target.id === 'users-modal') hideUsersModal();
  });
  document.getElementById('btn-user-new')?.addEventListener('click', () => openUserForm(null));
  document.getElementById('user-form-close')?.addEventListener('click', hideUserForm);
  document.getElementById('user-form-modal')?.addEventListener('click', e => {
    if (e.target.id === 'user-form-modal') hideUserForm();
  });
  document.getElementById('user-form')?.addEventListener('submit', submitUserForm);

  // Смена своего пароля (все)
  document.getElementById('btn-change-password')?.addEventListener('click', openPasswordModal);
  document.getElementById('password-close')?.addEventListener('click', hidePasswordModal);
  document.getElementById('password-modal')?.addEventListener('click', e => {
    if (e.target.id === 'password-modal') hidePasswordModal();
  });
  document.getElementById('password-form')?.addEventListener('submit', submitPasswordForm);
}
