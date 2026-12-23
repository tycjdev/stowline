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

export function modal(title, body, { wide = false, actions = [], onClose = null } = {}) {
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); onClose?.(); };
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
    const ok = h('button', { class: danger ? 'danger' : 'primary', onclick: () => { resolve(true); m.close(); } }, okLabel);
    const cancel = h('button', { onclick: () => m.close() }, 'Cancel');
    m = modal(title, h('p', { style: { margin: 0 } }, text), { actions: [cancel, ok], onClose: () => resolve(false) });
  });
}

export function alertBox(kind, ...kids) { return h('div', { class: `alert ${kind}` }, ...kids); }

// Asks for one line of text. Resolves to the text, or null when cancelled.
export function askText(title, label, { okLabel = 'Continue', text = '', placeholder = '', required = true } = {}) {
  return new Promise((resolve) => {
    let m;
    const input = h('input', { placeholder });
    const send = () => { if (required && !input.value.trim()) { input.focus(); return; } resolve(input.value.trim()); m.close(); };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
    m = modal(title, h('div', { class: 'stack' }, text ? h('p', { style: { margin: 0 } }, text) : null, field(label, input)),
      { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), h('button', { class: 'primary', onclick: send }, okLabel)], onClose: () => resolve(null) });
  });
}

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

// On phones each table row becomes a card, and every value needs its column name next to it.
function labelRow(tr, names) {
  let at = 0;
  [...tr.children].forEach((td, i) => {
    const name = td.colSpan > 1 ? '' : names[at];
    at += td.colSpan;
    if (name) td.dataset.label = name; else delete td.dataset.label;
    td.classList.toggle('none', !td.children.length && ['', '—'].includes(td.textContent.trim()));
    td.classList.toggle('span', i > 0 && (td.colSpan > 1 || name === 'Product' || name === ''));
    if (td.querySelector('textarea, .picker') && i) td.classList.add('stackcell');
  });
}
export function watchTables(rootEl) {
  const seen = (el) => {
    const t = el.closest?.('table.t');
    for (const tb of t ? [t] : el.querySelectorAll?.('table.t') || []) {
      const names = [...tb.querySelectorAll(':scope > thead th')].map((x) => x.textContent);
      for (const tr of tb.querySelectorAll(':scope > tbody > tr')) labelRow(tr, names);
    }
  };
  new MutationObserver((list) => { for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1) seen(n); })
    .observe(rootEl, { childList: true, subtree: true });
}

export const plural = (n, one, many = `${one}s`) => `${int(n)} ${Number(n) === 1 ? one : many}`;

// Facts laid out across the page: pairs of name and value side by side.
export function factsWide(dl) {
  const kids = [...dl.children];
  const out = h('dl', { class: 'facts wide' });
  for (let i = 0; i < kids.length; i += 2) if (kids[i + 1]?.textContent.trim() !== '—') out.append(h('div', kids[i], kids[i + 1]));
  return out;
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

const icon = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

export const ICONS = {
  menu: icon('<path d="M4 7h16M4 12h16M4 17h16"/>'),
  scan: icon('<path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2M7 8v8M10.3 8v8M13.7 8v8M17 8v8"/>'),
  plus: icon('<path d="M12 5v14M5 12h14"/>'),
  down: icon('<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 20h14"/>'),
  dash: icon('<rect x="3" y="3" width="7.5" height="9" rx="1.5"/><rect x="13.5" y="3" width="7.5" height="5" rx="1.5"/><rect x="13.5" y="12" width="7.5" height="9" rx="1.5"/><rect x="3" y="16" width="7.5" height="5" rx="1.5"/>'),
  cart: icon('<path d="M3 4h2.2l2.3 11h10.2L20 7.5H6"/><circle cx="8.8" cy="19" r="1.4"/><circle cx="16.4" cy="19" r="1.4"/>'),
  truck: icon('<path d="M2.5 6h11v10h-11zM13.5 9.5h4l3.5 3.5v3h-7.5"/><circle cx="7" cy="17.5" r="1.9"/><circle cx="17" cy="17.5" r="1.9"/>'),
  invoice: icon('<path d="M6 3h8.5L19 7.5V21H6z"/><path d="M14 3v5h5M9.5 12.5h6M9.5 16h6"/>'),
  undo: icon('<path d="M8 5 4 9l4 4"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11H8"/>'),
  users: icon('<circle cx="9" cy="8" r="3.4"/><path d="M2.8 20c.7-3.5 3.2-5.4 6.2-5.4s5.5 1.9 6.2 5.4M16 4.8a3.4 3.4 0 0 1 0 6.5M18 15c1.7.8 2.8 2.5 3.2 5"/>'),
  clipboard: icon('<rect x="5" y="4.5" width="14" height="16.5" rx="2"/><path d="M9 4.5V3h6v1.5M8.8 11h6.4M8.8 15h4"/>'),
  bill: icon('<path d="M5.5 3h13v18l-2.6-1.8-2.6 1.8-2.6-1.8L8.1 21l-2.6-1.8z"/><path d="M9 8h6M9 12h6"/>'),
  factory: icon('<path d="M3 21V10l5.5 3.5V10l5.5 3.5V4h4.5L21 21z"/><path d="M8 17.5h1M13 17.5h1"/>'),
  stack: icon('<path d="m12 3 9 4.8-9 4.8-9-4.8z"/><path d="m3 12.2 9 4.8 9-4.8M3 16.6l9 4.4 9-4.4"/>'),
  route: icon('<circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="5.5" r="2.5"/><path d="M8 18.5h7.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-6H16"/>'),
  inbox: icon('<path d="M12 3v9M8.5 8.5 12 12l3.5-3.5"/><path d="M5.5 9H4v11h16V9h-1.500M4 15h4.500l1.500 2.500h4l1.500-2.500H20"/>'),
  move: icon('<path d="M4 8h15M15.500 4.500 19 8l-3.500 3.500M20 16H5M8.500 12.500 5 16l3.500 3.500"/>'),
  transit: icon('<rect x="2.500" y="8.500" width="5" height="7" rx="1"/><rect x="16.500" y="8.500" width="5" height="7" rx="1"/><path d="M10 12h.01M12 12h.01M14 12h.01"/>'),
  count: icon('<path d="M5 5v14M9 5v14M13 5v14M17 5v14M2.500 16 20.500 8"/>'),
  sliders: icon('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>'),
  list: icon('<path d="M8.500 6H20M8.500 12H20M8.500 18H20M4 6h.01M4 12h.01M4 18h.01"/>'),
  alert: icon('<path d="M12 4 2.800 20h18.400z"/><path d="M12 10v4.500M12 17.200v.1"/>'),
  calendar: icon('<rect x="3.500" y="5" width="17" height="15.500" rx="2"/><path d="M3.500 10h17M8 3v4M16 3v4"/>'),
  book: icon('<path d="M5 4.500A1.500 1.500 0 0 1 6.500 3H19v15H6.500A1.500 1.500 0 0 0 5 19.500 1.500 1.500 0 0 0 6.500 21H19v-3"/><path d="M5 19.500v-15M9 7.500h6"/>'),
  card: icon('<rect x="2.500" y="5" width="19" height="14" rx="2"/><path d="M2.500 10h19M6 15h4"/>'),
  clock: icon('<circle cx="12" cy="12" r="8.800"/><path d="M12 7v5l3.300 2"/>'),
  coins: icon('<ellipse cx="9" cy="6.500" rx="5.500" ry="2.800"/><path d="M3.500 6.500v5c0 1.500 2.500 2.800 5.500 2.800M3.500 11.500v5c0 1.500 2.500 2.800 5.500 2.800M14.500 6.500V9"/><ellipse cx="15.500" cy="12.500" rx="5" ry="2.600"/><path d="M10.500 12.500V18c0 1.500 2.200 2.600 5 2.600s5-1.100 5-2.600v-5.500"/>'),
  chart: icon('<path d="M4 4v16h16"/><path d="M8.500 16v-4M12.500 16V8M16.500 16v-6"/>'),
  box: icon('<path d="M20.500 8 12 3.200 3.500 8v8.200L12 21l8.500-4.800z"/><path d="m3.500 8 8.500 4.800L20.500 8M12 12.800V21M7.800 5.600l8.500 4.800"/>'),
  tag: icon('<path d="M3.500 4.500v7L12.500 20.500l8-8-9-9h-7z"/><path d="M8 8h.01"/>'),
  wh: icon('<path d="M3 21V9.500L12 4l9 5.500V21"/><path d="M7 21v-8.500h10V21M7 16.800h10"/>'),
  people: icon('<circle cx="12" cy="8" r="3.800"/><path d="M4.500 20.500c.9-4 3.900-6 7.500-6s6.600 2 7.500 6"/>'),
  gear: icon('<circle cx="12" cy="12" r="3.200"/><path d="M12 2.800v3M12 18.200v3M2.800 12h3M18.200 12h3M5.500 5.500l2.100 2.100M16.400 16.400l2.100 2.100M5.500 18.500l2.100-2.100M16.400 7.600l2.100-2.100"/>'),
  upload: icon('<path d="M12 16V5M7.500 9.500 12 5l4.500 4.500M5 20h14"/>'),
  plug: icon('<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>'),
  audit: icon('<path d="M12 3 4.500 6v5.500c0 4.600 3.200 8.200 7.500 9.500 4.300-1.300 7.500-4.900 7.500-9.500V6z"/><path d="m8.800 12 2.300 2.300 4.300-4.500"/>'),
  // The S is a rack seen from the front, with a parcel stowed on each shelf.
  logo: '<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7.5" fill="#16213c"/><path d="M23.5 7H8.5v9h15v9h-15" fill="none" stroke="#fff" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/><rect x="14.6" y="9.6" width="5.6" height="5" rx=".9" fill="#f2b544"/><rect x="11.8" y="18.6" width="5.6" height="5" rx=".9" fill="#6f93ff"/></svg>',
};
