/* TG2CLI Log Explorer — client-side app */
/* globals: marked */

'use strict';

// ── State ──────────────────────────────────────────────────────────────────

const state = {
  currentView: 'conversations',
  currentSession: null,
  sessions: [],
  errors: [],
  liveConnected: false,
  liveEs: null,
  users: {},  // telegram_user_id → display name string
};

// ── Utilities ─────────────────────────────────────────────────────────────

function localTs(utcStr) {
  if (!utcStr) return '—';
  // SQLite returns "YYYY-MM-DD HH:MM:SS" without Z; append Z for UTC
  const d = new Date(utcStr.replace(' ', 'T') + 'Z');
  if (isNaN(d)) return utcStr;
  return d.toLocaleString(undefined, {
    month: 'short', day: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
}

function localDate(utcStr) {
  if (!utcStr) return '—';
  const d = new Date(utcStr.replace(' ', 'T') + 'Z');
  if (isNaN(d)) return utcStr;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function timeAgo(utcStr) {
  if (!utcStr) return '—';
  const d = new Date(utcStr.replace(' ', 'T') + 'Z');
  const secs = Math.floor((Date.now() - d) / 1000);
  if (secs < 60)  return `${secs}s ago`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
  return `${Math.floor(secs / 86400)}d ago`;
}

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`API ${path} → ${r.status}`);
  return r.json();
}

function el(id) { return document.getElementById(id); }

function userDisplay(row) {
  // row has first_name, last_name, username fields (may be null/undefined)
  const parts = [row.first_name, row.last_name].filter(Boolean);
  const name = parts.join(' ');
  if (row.username) return name ? `${name} (@${row.username})` : `@${row.username}`;
  return name || '';
}

// ── View switching ─────────────────────────────────────────────────────────

function showView(name) {
  state.currentView = name;
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));

  const view = el(`view-${name}`);
  if (view) view.classList.add('active');

  const btn = document.querySelector(`[data-view="${name}"]`);
  if (btn) btn.classList.add('active');

  if (name === 'errors')    loadErrors();
  if (name === 'live')      startLive();
  if (name === 'security')  loadSecurity();
}

// ── Stats strip ────────────────────────────────────────────────────────────

async function loadStats() {
  try {
    const s = await api('/api/stats');
    el('stat-sessions').textContent = `${s.total_sessions} session${s.total_sessions !== 1 ? 's' : ''}`;
    el('stat-today').textContent    = `${s.messages_today} msg${s.messages_today !== 1 ? 's' : ''} today`;
    el('stat-active').textContent   = `last active ${timeAgo(s.last_active)}`;

    const errEl = el('stat-errors');
    errEl.textContent = `${s.error_count} error${s.error_count !== 1 ? 's' : ''}`;
    errEl.classList.toggle('stat-chip-error', s.error_count > 0);

    const rejEl = el('stat-rejected');
    rejEl.textContent = `${s.rejected_count} blocked`;
    rejEl.classList.toggle('stat-chip-warn', s.rejected_count > 0);

    // Nav badges
    const errBadge = el('nav-badge-errors');
    errBadge.textContent = s.error_count || '';
    errBadge.classList.toggle('hidden', s.error_count === 0);

    const secBadge = el('nav-badge-security');
    secBadge.textContent = s.rejected_count || '';
    secBadge.classList.toggle('hidden', s.rejected_count === 0);
  } catch (e) {
    console.warn('stats load failed', e);
  }
}

// ── Users ──────────────────────────────────────────────────────────────────

async function loadUsers() {
  try {
    const users = await api('/api/users');
    state.users = {};
    users.forEach(u => {
      state.users[u.telegram_user_id] = userDisplay(u) || u.telegram_user_id;
    });
  } catch (_) {}
}

// ── Sessions sidebar ───────────────────────────────────────────────────────

async function loadSessions() {
  try {
    state.sessions = await api('/api/sessions');
    renderSessions();
  } catch (e) {
    el('session-list').innerHTML = '<div class="sidebar-empty">Failed to load sessions.</div>';
  }
}

function groupByDate(sessions) {
  const now = new Date();
  const todayStart = new Date(now); todayStart.setHours(0, 0, 0, 0);
  const yesterdayStart = new Date(todayStart - 86400000);
  const weekStart = new Date(todayStart - 6 * 86400000);

  const groups = { Today: [], Yesterday: [], 'This week': [], Older: [] };
  const systemItems = [];

  sessions.forEach(s => {
    if (s.session_id === '_system') { systemItems.push(s); return; }
    if (!s.last_ts) { groups.Older.push(s); return; }
    const d = new Date(s.last_ts.replace(' ', 'T') + 'Z');
    const dStart = new Date(d); dStart.setHours(0, 0, 0, 0);
    if (dStart >= todayStart)     groups.Today.push(s);
    else if (dStart >= yesterdayStart) groups.Yesterday.push(s);
    else if (dStart >= weekStart) groups['This week'].push(s);
    else                          groups.Older.push(s);
  });

  return { groups, systemItems };
}

function renderSessionItem(s, isSystem = false) {
  const active = state.currentSession === s.session_id ? 'active' : '';
  const sysCls = isSystem ? 'session-item-system' : '';

  let chips = `<span class="session-chip">${localDate(s.last_ts)}</span>`;
  chips += `<span class="session-chip">${s.message_count} msg${s.message_count !== 1 ? 's' : ''}</span>`;
  if (s.approval_count > 0) {
    chips += `<span class="session-chip session-chip-accent">${s.approval_count} approval${s.approval_count !== 1 ? 's' : ''}</span>`;
  }
  if (s.avg_approval_seconds != null) {
    chips += `<span class="session-chip">⏱ ${s.avg_approval_seconds}s avg</span>`;
  }

  return `
    <div class="session-item ${active} ${sysCls}" data-sid="${esc(s.session_id)}">
      <div class="session-title">${esc(s.title)}</div>
      <div class="session-chips">${chips}</div>
    </div>
  `;
}

function renderSessions() {
  const list = el('session-list');
  if (!state.sessions.length) {
    list.innerHTML = '<div class="sidebar-empty">No sessions yet.</div>';
    return;
  }

  const { groups, systemItems } = groupByDate(state.sessions);

  let html = '';
  for (const [label, sessions] of Object.entries(groups)) {
    if (!sessions.length) continue;
    html += `<div class="session-group-label">${esc(label)}</div>`;
    html += sessions.map(s => renderSessionItem(s)).join('');
  }

  // _system pinned at bottom
  if (systemItems.length) {
    html += `<div class="session-group-label">System</div>`;
    html += systemItems.map(s => renderSessionItem(s, true)).join('');
  }

  list.innerHTML = `<div class="sidebar-inner">${html}</div>`;

  list.querySelectorAll('.session-item').forEach(item => {
    item.addEventListener('click', () => loadSession(item.dataset.sid));
  });
}

// ── Conversation thread ────────────────────────────────────────────────────

async function loadSession(sessionId) {
  state.currentSession = sessionId;
  renderSessions(); // update active state

  const sess = state.sessions.find(s => s.session_id === sessionId);
  const header = el('thread-header');
  const thread = el('thread');

  if (sess) {
    header.classList.remove('hidden');
    let chips = `<span class="thread-chip">${localTs(sess.started)}</span>`;
    chips += `<span class="thread-chip">${localTs(sess.last_ts)}</span>`;
    chips += `<span class="thread-chip">${sess.message_count} messages</span>`;
    if (sess.approval_count > 0) {
      chips += `<span class="thread-chip">${sess.approval_count} approval${sess.approval_count !== 1 ? 's' : ''}</span>`;
    }
    if (sess.avg_approval_seconds != null) {
      chips += `<span class="thread-chip">avg ${sess.avg_approval_seconds}s response</span>`;
    }
    header.innerHTML = `
      <div class="thread-header-title">${esc(sess.title)}</div>
      <div class="thread-header-chips">${chips}</div>
    `;
  }

  thread.innerHTML = '<div class="thread-empty">Loading…</div>';

  try {
    const rows = await api(`/api/messages?session_id=${encodeURIComponent(sessionId)}&limit=200`);
    renderThread(rows);
  } catch (e) {
    thread.innerHTML = '<div class="thread-empty">Failed to load messages.</div>';
  }
}

function parseApprovalContent(content) {
  // content: "tool=Bash id=uuid" or legacy bare uuid
  const toolMatch = content.match(/tool=(\S+)/);
  const tool = toolMatch ? toolMatch[1] : 'unknown';
  return tool;
}

function renderThread(rows) {
  const thread = el('thread');
  if (!rows.length) {
    thread.innerHTML = '<div class="thread-empty">No messages in this session.</div>';
    return;
  }

  thread.innerHTML = rows.map(row => {
    const ts = localTs(row.ts);

    if (row.kind === 'system') {
      // CSS ::before/::after pseudo-elements create the ruled lines automatically
      return `<div class="system-event">${esc(ts)} — ${esc(row.content)}</div>`;
    }

    if (row.kind === 'approval' || row.kind === 'denial') {
      const tool = parseApprovalContent(row.content || '');
      const cls  = row.kind === 'approval' ? 'approval' : 'denial';
      const icon = row.kind === 'approval' ? '✅' : '❌';
      const label = row.kind === 'approval' ? 'approved' : 'denied';
      return `
        <div class="pill-row">
          <span class="pill ${cls}">
            🔐 ${esc(tool)} &nbsp;${icon} ${label}
          </span>
          <span style="font-size:var(--text-micro);color:var(--muted);font-family:var(--mono)">${ts}</span>
        </div>
      `;
    }

    if (row.kind === 'rejected') {
      const snippet = (row.content || '').slice(0, 120);
      return `
        <div class="pill-row">
          <span class="pill rejected">
            ⛔ ${esc(row.user_id || '?')} &nbsp;·&nbsp; ${esc(snippet)}
          </span>
          <span style="font-size:var(--text-micro);color:var(--muted);font-family:var(--mono)">${ts}</span>
        </div>
      `;
    }

    // Regular message
    const side = row.direction === 'in' ? 'in' : 'out';
    const label = row.direction === 'in'
      ? (state.users[row.user_id] || row.user_id || 'User')
      : 'Claude';

    let contentHtml;
    if (row.direction === 'out' && window.marked) {
      contentHtml = marked.parse(row.content || '');
    } else {
      contentHtml = `<span>${esc(row.content || '')}</span>`;
    }

    return `
      <div class="bubble-row ${side}">
        <div class="bubble-meta">${esc(label)} &nbsp; ${esc(ts)}</div>
        <div class="bubble">${contentHtml}</div>
      </div>
    `;
  }).join('');

  // Scroll to bottom after layout paint
  requestAnimationFrame(() => { thread.scrollTop = thread.scrollHeight; });
}

// ── Errors view ────────────────────────────────────────────────────────────

async function loadErrors() {
  const panel = el('errors-panel');
  panel.innerHTML = '<div class="errors-loading">Loading errors…</div>';

  try {
    state.errors = await api('/api/logs?level=ERROR&limit=200');
    const summary = el('errors-summary');
    if (summary) {
      summary.textContent = state.errors.length
        ? `${state.errors.length} error${state.errors.length !== 1 ? 's' : ''}`
        : 'no errors';
    }
    renderErrors(state.errors, panel);
  } catch (e) {
    panel.innerHTML = '<div class="errors-loading">Failed to load error log.</div>';
  }
}

function renderErrors(errors, container) {
  if (!errors.length) {
    container.innerHTML = '<div class="errors-inner"><div class="errors-empty">No errors found.</div></div>';
    return;
  }

  const inner = errors.map((e, i) => `
    <div class="error-entry" data-idx="${i}">
      <div class="error-entry-header">
        <span class="error-ts">${esc(e.ts)}</span>
        ${e.logger ? `<span class="error-logger">${esc(e.logger)}</span>` : ''}
        <span class="error-msg">${esc(e.message)}</span>
        <span class="error-chevron">▼</span>
      </div>
      ${e.traceback ? `<pre class="error-traceback">${esc(e.traceback)}</pre>` : ''}
    </div>
  `).join('');

  container.innerHTML = `<div class="errors-inner">${inner}</div>`;

  container.querySelectorAll('.error-entry').forEach(entry => {
    entry.querySelector('.error-entry-header').addEventListener('click', () => {
      entry.classList.toggle('expanded');
    });
  });
}

// ── Security view ──────────────────────────────────────────────────────────

async function loadSecurity() {
  const panel = el('security-panel');
  panel.innerHTML = '<div class="security-loading">Loading…</div>';

  try {
    const rows = await api('/api/rejected');
    const summary = el('security-summary');
    if (summary) {
      summary.textContent = rows.length
        ? `${rows.length} blocked user${rows.length !== 1 ? 's' : ''}`
        : 'no blocked contacts';
    }
    renderSecurity(rows, panel);
  } catch (e) {
    panel.innerHTML = '<div class="security-loading">Failed to load rejected contacts.</div>';
  }
}

function renderSecurity(rows, container) {
  if (!rows.length) {
    container.innerHTML = '<div class="security-empty">No blocked contact attempts.</div>';
    return;
  }

  const tbody = rows.map((r, i) => {
    const display = userDisplay(r);
    return `
      <tr class="security-row" data-uid="${esc(r.user_id)}" data-idx="${i}">
        <td class="sec-uid">${esc(r.user_id)}</td>
        <td class="sec-name">${esc(display)}</td>
        <td class="sec-count">${r.attempt_count}</td>
        <td class="sec-ts">${localTs(r.first_seen)}</td>
        <td class="sec-ts">${localTs(r.last_seen)}</td>
        <td class="sec-last">${esc((r.last_content || '').slice(0, 80))}</td>
      </tr>
      <tr class="security-detail" id="sec-detail-${i}">
        <td colspan="6">
          <div class="security-attempts-inner" id="sec-attempts-${i}"></div>
        </td>
      </tr>
    `;
  }).join('');

  container.innerHTML = `
    <table class="security-table">
      <thead>
        <tr>
          <th>User ID</th>
          <th>Name</th>
          <th style="text-align:center">Attempts</th>
          <th>First seen</th>
          <th>Last seen</th>
          <th>Last message</th>
        </tr>
      </thead>
      <tbody>${tbody}</tbody>
    </table>
  `;

  container.querySelectorAll('.security-row').forEach(row => {
    row.addEventListener('click', async () => {
      const idx = row.dataset.idx;
      const uid = row.dataset.uid;
      const detail = el(`sec-detail-${idx}`);
      const wasExpanded = row.classList.contains('expanded');

      row.classList.toggle('expanded');
      detail.classList.toggle('visible');

      if (!wasExpanded) {
        await loadSecurityDetail(uid, idx);
      }
    });
  });
}

async function loadSecurityDetail(uid, idx) {
  const container = el(`sec-attempts-${idx}`);
  if (!container) return;
  container.innerHTML = `
    <div class="security-attempt-item">
      <span class="security-attempt-content" style="color:var(--muted)">Loading…</span>
    </div>
  `;
  try {
    const attempts = await api(`/api/rejected?user_id=${encodeURIComponent(uid)}`);
    if (!attempts.length) {
      container.innerHTML = `
        <div class="security-attempt-item">
          <span class="security-attempt-content" style="color:var(--muted)">No records.</span>
        </div>
      `;
      return;
    }
    container.innerHTML = attempts.map(a => `
      <div class="security-attempt-item">
        <span class="security-attempt-ts">${esc(localTs(a.ts))}</span>
        <span class="security-attempt-content">${esc(a.content || '')}</span>
      </div>
    `).join('');
  } catch (e) {
    container.innerHTML = `
      <div class="security-attempt-item">
        <span class="security-attempt-content" style="color:var(--error)">Failed to load.</span>
      </div>
    `;
  }
}

// ── Live view / SSE ────────────────────────────────────────────────────────

function startLive() {
  if (state.liveConnected) return;

  const feed = el('live-feed');
  feed.innerHTML = '';
  state.liveConnected = true;

  const es = new EventSource('/api/stream');
  state.liveEs = es;

  es.addEventListener('log_entry', e => {
    const row = JSON.parse(e.data);
    prependLiveRow(feed, buildLiveDbRow(row));
  });

  es.addEventListener('app_log', e => {
    const entry = JSON.parse(e.data);
    prependLiveRow(feed, buildLiveLogRow(entry));
  });

  es.addEventListener('heartbeat', () => {
    // keep alive — no UI action needed
  });

  es.onerror = () => {
    state.liveConnected = false;
    // Browser will auto-reconnect for EventSource
  };
}

function prependLiveRow(feed, html) {
  const empty = feed.querySelector('.live-empty');
  if (empty) empty.remove();

  const div = document.createElement('div');
  div.innerHTML = html;
  feed.insertBefore(div.firstElementChild, feed.firstChild);
}

function buildLiveDbRow(row) {
  const isRejected = row.kind === 'rejected';
  let borderCls = '';
  let rowCls = '';

  if (isRejected) {
    rowCls = 'warn-row';
    borderCls = 'border-warn';
  } else if (row.direction === 'in') {
    borderCls = 'border-in';
  } else {
    borderCls = 'border-out';
  }

  const kindLabel = isRejected ? '⛔ blocked'
    : (row.kind || row.direction || '');

  const content = row.kind === 'approval' || row.kind === 'denial'
    ? `🔐 ${esc(row.kind)}: ${esc(row.content || '')}`
    : isRejected
      ? `${esc(row.user_id || '?')} · ${esc((row.content || '').slice(0, 200))}`
      : esc((row.content || '').slice(0, 200));

  return `
    <div class="live-row ${rowCls} ${borderCls}">
      <span class="live-row-ts">${esc(localTs(row.ts))}</span>
      <span class="live-row-kind">${esc(kindLabel)}</span>
      <span class="live-row-content">${content}</span>
    </div>
  `;
}

function buildLiveLogRow(entry) {
  const level = entry.level || 'INFO';
  let borderCls = '';
  let rowCls = '';

  if (level === 'ERROR') {
    rowCls = 'error-row';
    borderCls = 'border-err';
  } else if (level === 'WARNING') {
    borderCls = 'border-warn';
  }

  return `
    <div class="live-row ${rowCls} ${borderCls}">
      <span class="live-row-ts">${esc(entry.ts || '')}</span>
      <span class="live-row-kind">${esc(level)}</span>
      <span class="live-row-content">${esc((entry.message || '').slice(0, 300))}</span>
    </div>
  `;
}

// ── Search ─────────────────────────────────────────────────────────────────

function initSearch() {
  const input = el('search-input');
  let debounce = null;

  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      input.value = '';
      showView(state.currentView === 'search' ? 'conversations' : state.currentView);
    }
    if (e.key === 'Enter') {
      clearTimeout(debounce);
      runSearch(input.value.trim());
    }
  });

  input.addEventListener('input', () => {
    clearTimeout(debounce);
    const q = input.value.trim();
    if (!q) {
      if (state.currentView === 'search') showView('conversations');
      return;
    }
    debounce = setTimeout(() => runSearch(q), 400);
  });

  el('search-close').addEventListener('click', () => {
    input.value = '';
    showView('conversations');
  });
}

async function runSearch(q) {
  if (!q) return;
  showView('search');
  el('search-query-label').textContent = `Results for "${q}"`;
  el('search-results').innerHTML = '<div style="color:var(--muted);padding:16px 0">Searching…</div>';

  try {
    const results = await api(`/api/search?q=${encodeURIComponent(q)}&limit=50`);
    renderSearchResults(results);
  } catch (e) {
    el('search-results').innerHTML = '<div style="color:var(--error);padding:16px 0">Search failed.</div>';
  }
}

function renderSearchResults(results) {
  const container = el('search-results');
  if (!results.length) {
    container.innerHTML = '<div style="color:var(--muted);padding:16px 0">No results found.</div>';
    return;
  }

  container.innerHTML = results.map(r => `
    <div class="search-result-item" data-sid="${esc(r.session_id)}">
      <div class="search-result-session">${esc(r.session_title || r.session_id)}</div>
      <div class="search-result-content">${esc((r.content || '').slice(0, 300))}</div>
      <div class="search-result-ts">${localTs(r.ts)}</div>
    </div>
  `).join('');

  container.querySelectorAll('.search-result-item').forEach(item => {
    item.addEventListener('click', () => {
      el('search-input').value = '';
      showView('conversations');
      loadSession(item.dataset.sid);
    });
  });
}

// ── Nav buttons ────────────────────────────────────────────────────────────

function initNav() {
  document.querySelectorAll('.nav-btn').forEach(btn => {
    btn.addEventListener('click', () => showView(btn.dataset.view));
  });
}

// ── Boot ───────────────────────────────────────────────────────────────────

async function init() {
  initNav();
  initSearch();

  await Promise.all([loadStats(), loadSessions(), loadUsers()]);

  // Stat chip nav click handlers
  document.querySelectorAll('.stat-chip[data-nav]').forEach(chip => {
    chip.addEventListener('click', () => showView(chip.dataset.nav));
  });

  // Auto-refresh stats every 30s
  setInterval(loadStats, 30_000);
}

document.addEventListener('DOMContentLoaded', init);
