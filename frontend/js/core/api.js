/* ═══════════════════════════════════════════════════════════════
   core/api.js — обёртка fetch с единой схемой ошибок.
   ═══════════════════════════════════════════════════════════════ */

export async function api(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    // Новая единая схема ошибок: { ok: false, error_code: '...', message: '...' }
    // Старая: { detail: '...' } — оставим как fallback
    let errorCode = null;
    let msg = `HTTP ${res.status}`;
    try {
      const j = await res.json();
      msg = j.message || j.detail || msg;
      errorCode = j.error_code || null;
    } catch {}
    const err = new Error(msg);
    err.status = res.status;
    err.errorCode = errorCode;
    err.requestId = res.headers.get('X-Request-ID');
    throw err;
  }
  if (res.headers.get('content-type')?.includes('json')) return res.json();
  return res;
}
