/* ═══════════════════════════════════════════════════════════════
   features/audit.js — просмотр журнала действий (только админ).
   ═══════════════════════════════════════════════════════════════ */
import { api } from '../core/api.js';
import { esc } from '../core/utils.js';
import { AUDIT_ACTION_LABELS } from '../core/const.js';

async function openAuditModal() {
  const modal = document.getElementById('audit-modal');
  const body = document.getElementById('audit-body');
  if (!modal || !body) return;
  modal.style.display = 'flex';
  body.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text-faint)">Загрузка…</div>';

  try {
    const data = await api('/api/audit?limit=100');
    renderAuditTable(data);
  } catch (e) {
    body.innerHTML = `<div style="padding:40px;text-align:center;color:var(--status-violation)">Ошибка: ${esc(e.message)}</div>`;
  }
}

function renderAuditTable(data) {
  const body = document.getElementById('audit-body');
  if (!data.items?.length) {
    body.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text-faint)">Журнал пуст</div>';
    return;
  }

  let html = `<div style="font-size:11px;color:var(--text-faint);margin-bottom:10px">Всего записей: ${data.total} · показаны последние ${data.items.length}</div>`;
  html += '<table class="data-table"><thead><tr>';
  html += '<th>Время</th><th>Пользователь</th><th>Действие</th><th>Детали</th><th>IP</th>';
  html += '</tr></thead><tbody>';

  for (const item of data.items) {
    const dt = item.created_at ? new Date(item.created_at).toLocaleString('ru-RU') : '';
    const actionLabel = AUDIT_ACTION_LABELS[item.action] || item.action;
    const failed = item.status === 'failure';
    const desc = item.description || '';
    html += `<tr${failed ? ' style="opacity:0.7"' : ''}>
      <td class="col-name" style="font-family:var(--mono);font-size:10.5px;white-space:nowrap">${esc(dt)}</td>
      <td>${esc(item.username || '—')}</td>
      <td style="white-space:nowrap">${esc(actionLabel)}</td>
      <td style="font-size:11px;color:var(--text-muted)">${esc(desc)}</td>
      <td style="font-family:var(--mono);font-size:10px;color:var(--text-faint)">${esc(item.ip_address || '—')}</td>
    </tr>`;
  }
  html += '</tbody></table>';
  body.innerHTML = html;
}

export function initAudit() {
  document.getElementById('btn-audit')?.addEventListener('click', openAuditModal);
  document.getElementById('audit-close')?.addEventListener('click', () => {
    const m = document.getElementById('audit-modal');
    if (m) m.style.display = 'none';
  });
  document.getElementById('audit-modal')?.addEventListener('click', e => {
    if (e.target.id === 'audit-modal') e.currentTarget.style.display = 'none';
  });
}
