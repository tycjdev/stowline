// Small DOM and formatting helpers shared by every page.

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    kids.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'selected' || k === 'hidden' || k === 'required') el[k] = !!v;
    else if (k === 'html') el.innerHTML = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  append(el, kids);
  return el;
}

function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k === null || k === undefined || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export function clear(el, ...kids) {
  el.replaceChildren();
  append(el, kids);
  return el;
}

export function svg(markup, cls = '') {
  const t = document.createElement('template');
  t.innerHTML = markup.trim();
  const s = t.content.firstElementChild;
  if (cls) s.setAttribute('class', cls);
  return s;
}

// ---------- formatting (follows Settings: number format, date format, base currency)
const fmt = { locale: 'en-US', dateFormat: 'YYYY-MM-DD', currency: 'USD', decimals: { USD: 2 } };
export function setFormats(s = {}) {
  fmt.locale = s.locale || fmt.locale;
  fmt.dateFormat = s.date_format || fmt.dateFormat;
  fmt.currency = s.currency || fmt.currency;
  for (const c of s.currencies || []) fmt.decimals[c.code] = c.decimals;
}
export function setCurrency(c) { fmt.currency = c || fmt.currency; }
export function getCurrency() { return fmt.currency; }
export function getLocale() { return fmt.locale; }

// money(value) in the base currency; money(value, digits); money(value, null, 'USD') in another currency
export function money(v, digits = null, cur = null) {
  if (v === null || v === undefined || v === '') return '—';
  const c = cur || fmt.currency;
  const d = digits ?? fmt.decimals[c] ?? 2;
  try {
    return new Intl.NumberFormat(fmt.locale, { style: 'currency', currency: c, currencyDisplay: 'narrowSymbol', minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  } catch {
    return `${c} ${num(v, d)}`;
  }
}

export function num(v, d = 2) {
  if (v === null || v === undefined || v === '') return '—';
  return new Intl.NumberFormat(fmt.locale, { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
}

export function qty(v, unit) {
  if (v === null || v === undefined || v === '') return '—';
  const s = new Intl.NumberFormat(fmt.locale, { maximumFractionDigits: 3 }).format(v);
  return unit ? `${s} ${unit}` : s;
}

export function int(v) {
  return new Intl.NumberFormat(fmt.locale).format(v || 0);
}

function asDate(v) {
  if (!v) return null;
  return new Date(v.length === 10 ? v + 'T00:00:00' : v);
}

export function date(v) {
  const d = asDate(v);
  if (!d || Number.isNaN(d.getTime())) return '—';
  const p = (n, w = 2) => String(n).padStart(w, '0');
  return fmt.dateFormat.replace('YYYY', p(d.getFullYear(), 4)).replace('MM', p(d.getMonth() + 1)).replace('DD', p(d.getDate()));
}

export function dateTime(v) {
  const d = asDate(v);
  if (!d) return '—';
  return `${date(v)} ${d.toLocaleTimeString(fmt.locale, { hour: 'numeric', minute: '2-digit' })}`;
}

export function ago(v) {
  if (!v) return 'never';
  const s = (Date.now() - new Date(v).getTime()) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.round(s / 86400)} days ago`;
  return date(v);
}

export function todayISO(offsetDays = 0) {
  const d = new Date(Date.now() + offsetDays * 86400000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export const STATUS_TONE = {
  draft: '', to_approve: 'warn', approved: 'info', sent: 'info', partial: 'warn', received: 'ok', closed: '', cancelled: '',
  confirmed: 'info', picking: 'warn', packed: 'info', shipped: 'ok', delivered: 'ok', ready: 'info', in_transit: 'info',
  failed: 'bad', returned: 'warn', posted: 'info', paid: 'ok', open: 'info', done: 'ok', review: 'warn', matched: 'ok',
  variance: 'bad', no_po: '', packing: 'warn',
};
export function statusBadge(st, label) {
  return h('span', { class: `badge ${STATUS_TONE[st] ?? ''}` }, label || String(st || '').replaceAll('_', ' ').replace(/^./, (c) => c.toUpperCase()));
}

export const KIND_LABEL = {
  receipt: 'Receipt', transfer: 'Transfer', adjustment: 'Adjustment', issue: 'Goods issue', scrap: 'Scrap',
  count: 'Count', pick: 'Pick', pack: 'Pack', shipment: 'Shipment', return: 'Return',
};
export const ROLE_LABEL = {
  admin: 'Admin', warehouse: 'Warehouse staff', purchasing: 'Purchasing', sales: 'Sales / dispatch', viewer: 'Read-only',
};
export const TRACKING_LABEL = { none: 'Not tracked', lot: 'Lot / batch', serial: 'Serial number' };

export function kindBadge(kind) {
  return h('span', { class: `badge k-${kind}` }, KIND_LABEL[kind] || kind);
}

export function expiryBadge(days, warnDays = 60) {
  if (days === null || days === undefined) return null;
  if (days < 0) return h('span', { class: 'badge bad' }, `Expired ${-days} d ago`);
  if (days <= warnDays) return h('span', { class: 'badge warn' }, `${days} d left`);
  return null;
}

// ---------- feedback
export function toast(msg, bad = false) {
  let host = document.querySelector('.toast-host');
  if (!host) document.body.append(host = h('div', { class: 'toast-host', role: 'status', 'aria-live': 'polite' }));
  const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, msg);
  host.append(t);
  setTimeout(() => t.remove(), bad ? 7000 : 3500);
}

export function modal(title, body, { wide = false, actions = [] } = {}) {
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const ft = h('div', { class: 'ft' });
  const back = h('div', { class: 'modal-back', onmousedown: (e) => { if (e.target === back) close(); } },
    h('div', { class: 'modal' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'hd' }, h('h2', title), h('button', { class: 'ghost', 'aria-label': 'Close', onclick: close }, '✕')),
      h('div', { class: 'bd' }, body), ft));
  for (const a of actions) ft.append(a);
  if (!actions.length) ft.hidden = true;
  document.addEventListener('keydown', onKey);
  document.body.append(back);
  setTimeout(() => back.querySelector('input,select,textarea')?.focus(), 30);
  return { close, el: back };
}

export function confirmBox(title, text, okLabel = 'Confirm', danger = false) {
  return new Promise((resolve) => {
    let m;
    const ok = h('button', { class: danger ? 'danger' : 'primary', onclick: () => { m.close(); resolve(true); } }, okLabel);
    const cancel = h('button', { onclick: () => { m.close(); resolve(false); } }, 'Cancel');
    m = modal(title, h('p', text), { actions: [cancel, ok] });
  });
}

export function alertBox(kind, ...kids) { return h('div', { class: `alert ${kind}` }, ...kids); }

// Runs an async action with the button disabled; shows the error as a toast or in `errorEl`.
export async function busy(btn, fn, errorEl) {
  const label = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = 'Working…'; }
  if (errorEl) errorEl.hidden = true;
  try {
    return await fn();
  } catch (e) {
    if (errorEl) { clear(errorEl, e.message); errorEl.hidden = false; errorEl.scrollIntoView({ block: 'nearest' }); }
    else toast(e.message, true);
    return undefined;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = label; }
  }
}

// ---------- building blocks
export function field(label, input, hint) {
  return h('label', { class: 'f' }, h('span', label, hint ? h('span', { class: 'hint' }, ` · ${hint}`) : null), input);
}

export function select(options, value, attrs = {}) {
  const s = h('select', attrs);
  for (const o of options) {
    if (o.group) {
      const g = h('optgroup', { label: o.group });
      for (const x of o.options) g.append(h('option', { value: x.value, selected: String(x.value) === String(value) }, x.label));
      s.append(g);
    } else {
      s.append(h('option', { value: o.value, selected: String(o.value) === String(value ?? '') }, o.label));
    }
  }
  return s;
}

export function table(columns, rows, { onRow, empty = 'Nothing here yet.', rowClass } = {}) {
  if (!rows.length) return h('div', { class: 'empty' }, empty);
  const thead = h('thead', h('tr', columns.map((c) => h('th', { class: c.num ? 'num' : '' }, c.label))));
  const tbody = h('tbody');
  for (const r of rows) {
    const tr = h('tr', { class: [onRow ? 'link' : '', rowClass ? rowClass(r) : ''].join(' ').trim() || null });
    if (onRow) tr.addEventListener('click', (e) => { if (!e.target.closest('a,button,input,select')) onRow(r); });
    for (const c of columns) {
      const v = c.render ? c.render(r) : r[c.key];
      tr.append(h('td', { class: [c.num ? 'num' : '', c.cls ? (typeof c.cls === 'function' ? c.cls(r) : c.cls) : ''].join(' ').trim() || null }, v ?? '—'));
    }
    tbody.append(tr);
  }
  return h('div', { class: 'table-wrap' }, h('table', { class: 't' }, thead, tbody));
}

export function pager(data, onPage) {
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  const from = data.total ? (data.page - 1) * data.per_page + 1 : 0;
  const to = Math.min(data.total, data.page * data.per_page);
  return h('div', { class: 'pager' }, `${int(from)}–${int(to)} of ${int(data.total)}`,
    h('button', { class: 'small', disabled: data.page <= 1, onclick: () => onPage(data.page - 1) }, '‹ Previous'),
    h('button', { class: 'small', disabled: data.page >= pages, onclick: () => onPage(data.page + 1) }, 'Next ›'));
}

export function card(title, body, ...tools) {
  return h('section', { class: 'card' },
    title ? h('div', { class: 'hd' }, h('h2', title), ...tools) : null,
    h('div', { class: 'bd' + (body?.classList?.contains?.('table-wrap') || body?.classList?.contains?.('empty') || body?.dataset?.flush ? ' flush' : '') }, body));
}

export function pageHead(title, sub, ...tools) {
  return h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', title), sub ? h('div', { class: 'sub' }, sub) : null),
    h('div', { class: 'row' }, ...tools));
}

export function debounce(fn, ms = 250) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export const ICONS = {
  scan: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M7 8v8M10 8v8M13 8v8M17 8v8"/></svg>',
  dash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/></svg>',
  box: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/></svg>',
  stack: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/></svg>',
  wh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 21V9l9-5 9 5v12"/><path d="M7 21v-8h10v8M7 17h10"/></svg>',
  ops: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h13l-3-3M20 17H7l3 3"/></svg>',
  ledger: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 3h12a1 1 0 0 1 1 1v17l-3-2-3 2-3-2-3 2-2-1.4V4a1 1 0 0 1 1-1z"/><path d="M9 8h7M9 12h7"/></svg>',
  alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17v.5"/></svg>',
  users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5M16 4.5a3.5 3.5 0 0 1 0 7M18 14.6c1.8.7 3 2.6 3.5 5.4"/></svg>',
  gear: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>',
  audit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/><path d="m9 12 2 2 4-4"/></svg>',
  down: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 4v12M7 11l5 5 5-5M5 20h14"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  logo: '<svg width="30" height="30" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#0b6e8a"/><path d="M7 21.5V12l9-4.5 9 4.5v9.5" fill="none" stroke="#fff" stroke-width="2.2" stroke-linejoin="round"/><path d="M11.5 21.5v-5h9v5" fill="none" stroke="#9fe0f0" stroke-width="2.2" stroke-linejoin="round"/><path d="M5 24.5h22" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/></svg>',
};
