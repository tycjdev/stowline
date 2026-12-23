// App start-up: session, sign-in, the shell (sidebar + top bar) and a small hash router.
import { api, get, post, setCsrf, whenSignedOut } from './api.js';
import { app, can, go, setSession } from './state.js';
import { ICONS, ROLE_LABEL, alertBox, busy, clear, field, h, select, setFormats, svg, toast, watchTables } from './ui.js';
import * as dashboard from './pages/dashboard.js';
import * as products from './pages/products.js';
import * as places from './pages/places.js';
import * as stock from './pages/stock.js';
import * as ops from './pages/operations.js';
import * as admin from './pages/admin.js';
import * as partners from './pages/partners.js';
import * as docs from './pages/docs.js';
import * as purchasing from './pages/purchasing.js';
import * as sales from './pages/sales.js';
import * as money from './pages/money.js';
import * as more from './pages/more.js';

const root = document.getElementById('root');
watchTables(document.body);

// route pattern -> handler(params, contentEl, query)
const ROUTES = [
  ['', dashboard.show],
  ['products', products.list],
  ['products/new', products.edit],
  ['products/:id', products.detail],
  ['products/:id/edit', products.edit],
  ['categories', products.categories],
  ['warehouses', places.list],
  ['warehouses/:id', places.detail],
  ['stock', stock.onHand],
  ['low-stock', stock.lowStock],
  ['lots', stock.lots],
  ['ledger', stock.ledger],
  ['valuation', stock.valuation],
  ['operations', ops.list],
  ['operations/new/:kind', ops.form],
  ['operations/:id', ops.detail],
  ['transit', ops.transit],
  ['partners', partners.list],
  ['partners/new', partners.edit],
  ['partners/:id', partners.detail],
  ['partners/:id/edit', partners.edit],
  ['purchase-orders', docs.list('po')],
  ['purchase-orders/new', docs.edit('po')],
  ['purchase-orders/:id', purchasing.poDetail],
  ['purchase-orders/:id/edit', docs.edit('po')],
  ['bills', docs.list('bill')],
  ['bills/new', docs.edit('bill')],
  ['bills/:id', purchasing.billDetail],
  ['bills/:id/edit', docs.edit('bill')],
  ['sales-orders', docs.list('so')],
  ['sales-orders/new', docs.edit('so')],
  ['sales-orders/:id', sales.soDetail],
  ['sales-orders/:id/edit', docs.edit('so')],
  ['waves', sales.waves],
  ['waves/:id', sales.waveDetail],
  ['shipments', sales.shipments],
  ['shipments/:id', sales.shipmentDetail],
  ['invoices', docs.list('invoice')],
  ['invoices/new', docs.edit('invoice')],
  ['invoices/:id', money.invoiceDetail],
  ['invoices/:id/edit', docs.edit('invoice')],
  ['payments', money.payments],
  ['aging', money.aging],
  ['returns', more.returns],
  ['returns/new', more.returnForm],
  ['returns/:id', more.returnDetail],
  ['counts', more.counts],
  ['counts/:id', more.countDetail],
  ['reports', more.reports],
  ['import', more.importPage],
  ['integrations', more.integrations],
  ['users', admin.users],
  ['settings', admin.settings],
  ['audit', admin.audit],
  ['account', admin.account],
];

const NAV = [
  { group: null, items: [['', 'Dashboard', 'dash']] },
  { group: 'Sales', items: [
    ['sales-orders', 'Sales orders', 'cart'], ['shipments', 'Shipments', 'truck'], ['invoices', 'Invoices', 'invoice', 'finance.view'],
    ['returns', 'Returns', 'undo'], ['partners?role=customer', 'Customers', 'users'],
  ] },
  { group: 'Purchasing', items: [
    ['purchase-orders', 'Purchase orders', 'clipboard'], ['bills', 'Supplier bills', 'bill', 'finance.view'],
    ['partners?role=supplier', 'Suppliers', 'factory'],
  ] },
  { group: 'Warehouse', items: [
    ['stock', 'Stock on hand', 'stack'], ['waves', 'Pick waves', 'route'], ['operations/new/receipt', 'Receive goods', 'inbox', 'stock.receive'],
    ['operations/new/transfer', 'Move stock', 'move', 'stock.move'], ['transit', 'In transit', 'transit'],
    ['counts', 'Stock counts', 'count'], ['operations/new/adjustment', 'Adjust stock', 'sliders', 'stock.adjust'],
    ['operations', 'All operations', 'list'],
    ['low-stock', 'Low stock', 'alert', null, 'low'], ['lots', 'Lots and expiry', 'calendar'], ['ledger', 'Stock ledger', 'book'],
  ] },
  { group: 'Money', items: [['payments', 'Payments', 'card', 'finance.view'], ['aging', 'Aging', 'clock', 'finance.view'],
    ['valuation', 'Stock valuation', 'coins', 'costs.view'], ['reports', 'Reports', 'chart']] },
  { group: 'Catalogue', items: [['products', 'Products', 'box'], ['categories', 'Categories', 'tag'], ['warehouses', 'Warehouses', 'wh']] },
  { group: 'Admin', items: [['users', 'People', 'people', 'users.manage'], ['settings', 'Settings', 'gear', 'settings.edit'],
    ['import', 'Import CSV', 'upload', 'import'], ['integrations', 'API and webhooks', 'plug', 'integrations'], ['audit', 'Audit log', 'audit', 'audit.view']] },
];

function match(path) {
  const parts = path.split('/').filter(Boolean);
  for (const [pattern, fn] of ROUTES) {
    const pp = pattern.split('/').filter(Boolean);
    if (pp.length !== parts.length) continue;
    const params = {};
    if (pp.every((p, i) => (p.startsWith(':') ? (params[p.slice(1)] = decodeURIComponent(parts[i]), true) : p === parts[i]))) return [fn, params];
  }
  return [null, {}];
}

function currentPath() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  return { path, query: Object.fromEntries(new URLSearchParams(qs || '')) };
}

let shell = null;

function buildShell() {
  const nav = h('nav', { class: 'nav', 'aria-label': 'Main' });
  for (const g of NAV) {
    const items = g.items.filter(([, , , perm]) => !perm || can(perm));
    if (!items.length) continue;
    if (g.group) nav.append(h('div', { class: 'group' }, g.group));
    for (const [path, label, icon, , badge] of items) {
      const a = h('a', { href: '#/' + path, 'data-path': path }, svg(ICONS[icon]), label);
      if (badge) a.append(h('span', { class: 'count', hidden: true, 'data-badge': badge }));
      nav.append(a);
    }
  }
  const scanInput = h('input', { type: 'search', placeholder: 'Scan or search', 'aria-label': 'Scan or search' });
  scanInput.addEventListener('keydown', async (e) => {
    if (e.key !== 'Enter' || !scanInput.value.trim()) return;
    const code = scanInput.value;
    try {
      const r = await get('/scan', { code });
      scanInput.value = '';
      if (r.location) go(`stock?location_id=${r.location.id}`);
      else if (r.product) go(`products/${r.product.id}`);
      else if (r.lots.length) go(`lots?q=${encodeURIComponent(r.lots[0].code)}`);
      else go(`products?q=${encodeURIComponent(code.trim())}`);
    } catch (err) { toast(err.message, true); }
  });
  const content = h('main', { class: 'content', id: 'content', tabindex: '-1' });
  const u = app.user;
  const menuBtn = h('button', { type: 'button', class: 'menu', 'aria-label': 'Menu', 'aria-expanded': 'false', onclick: () => openMenu(true) }, svg(ICONS.menu));
  shell = h('div', { class: 'app' },
    h('aside', { class: 'side', id: 'side' },
      h('div', { class: 'brand' }, svg(ICONS.logo), h('div', 'Stowline', h('small', app.settings.company_name))),
      nav,
      h('div', { class: 'me' }, h('b', u.name), ROLE_LABEL[u.role], ' · ', h('a', { href: '#/account' }, 'My account'), ' · ',
        h('a', { href: '#', onclick: (e) => { e.preventDefault(); signOut(); } }, 'Sign out'))),
    h('div', { class: 'scrim', onclick: () => openMenu(false) }),
    h('div', { class: 'main' },
      h('header', { class: 'top' }, menuBtn, h('div', { class: 'scan' }, svg(ICONS.scan), scanInput), h('div', { class: 'grow' }),
        can('sales.edit') ? h('a', { class: 'btn small', href: '#/sales-orders/new' }, svg(ICONS.plus), 'Sales order') : null,
        can('purchase.edit') ? h('a', { class: 'btn small', href: '#/purchase-orders/new' }, svg(ICONS.plus), 'Purchase order') : null,
        can('stock.receive') ? h('a', { class: 'btn small', href: '#/operations/new/receipt' }, svg(ICONS.plus), 'Receive') : null),
      content));
  clear(root, shell);
  refreshBadges();
}

function openMenu(on) {
  if (!shell) return;
  shell.classList.toggle('menu-open', on);
  const b = shell.querySelector('.top .menu');
  b.setAttribute('aria-expanded', String(on));
  if (on) (shell.querySelector('.nav a.active') || shell.querySelector('.nav a')).focus();
}
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && shell?.classList.contains('menu-open')) { openMenu(false); shell.querySelector('.top .menu').focus(); } });

export async function refreshBadges() {
  try {
    const rows = await get('/low-stock');
    const b = shell?.querySelector('[data-badge=low]');
    if (b) { b.textContent = rows.length; b.hidden = !rows.length; }
  } catch { /* not important */ }
}

async function route() {
  if (!app.user) return;
  if (app.user.must_change_password) return admin.forcePassword(root, start);
  if (!shell || !document.body.contains(shell)) buildShell();
  openMenu(false);
  const { path, query } = currentPath();
  const [fn, params] = match(path);
  const full = location.hash.replace(/^#\/?/, '');
  for (const a of shell.querySelectorAll('.nav a')) {
    const p = a.dataset.path;
    const exact = NAV.some((g) => g.items.some(([x]) => x === full));
    a.classList.toggle('active', exact ? p === full : (p === path || (p && path.startsWith(p.split('?')[0] + '/'))));
  }
  // Each visit renders into its own box, so a slow page that finishes late can't cover the page you went to next.
  const content = h('div', { class: 'view' }, h('div', { class: 'loading' }, 'Loading…'));
  clear(shell.querySelector('#content'), content);
  window.scrollTo(0, 0);
  if (!fn) { clear(content, h('div', { class: 'empty' }, "That page doesn't exist. ", h('a', { href: '#/' }, 'Go to the dashboard'))); return; }
  try {
    await fn(params, content, query);
  } catch (e) {
    clear(content, alertBox('bad', e.message));
  }
}

async function signOut() {
  try { await post('/auth/logout', {}); } catch { /* signed out anyway */ }
  setSession({ user: null });
  shell = null;
  location.hash = '#/';
  signIn();
}

// The picture on the sign-in page: a rack with parcels, drawn from the same shapes as the logo.
function rack() {
  const cols = 5, rows = 4, w = 132, hgt = 92, x0 = 40, y0 = 14;
  const load = ['ab', 'c', 'ba', '', 'c', 'c', 'ab', '', 'b', 'aa', 'ba', 'a', 'c', 'ab', 'b', 'aa', 'ba', 'c', 'c', 'ba'];
  const tone = ['#33446f', '#3f5285', '#2f5bea', '#33446f', '#f2b544', '#3f5285', '#4a5f97'];
  let s = '', n = 0;
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    let x = x0 + c * w + 14;
    const floor = y0 + (r + 1) * hgt;
    for (const k of load[r * cols + c]) {
      const [bw, bh] = { a: [44, 38], b: [50, 56], c: [92, 48] }[k];
      s += `<rect x="${x}" y="${floor - bh}" width="${bw}" height="${bh}" rx="3" fill="${tone[(n * 3 + r) % tone.length]}"/><path d="M${x + bw / 2} ${floor - bh}v${Math.round(bh * 0.34)}" stroke="#16213c" stroke-width="7" opacity=".32"/>`;
      x += bw + 8; n++;
    }
  }
  for (let r = 1; r <= rows; r++) s += `<path d="M${x0} ${y0 + r * hgt + 4}H${x0 + cols * w}" stroke="#fff" stroke-width="8"/>`;
  for (let c = 0; c <= cols; c++) s += `<path d="M${x0 + c * w} ${y0 - 14}V${y0 + rows * hgt + 40}" stroke="#fff" stroke-width="8"/>`;
  return svg(`<svg viewBox="0 0 740 408" aria-hidden="true">${s}</svg>`);
}

function signIn(message) {
  const email = h('input', { type: 'email', autocomplete: 'username', required: true });
  const pw = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const err = alertBox('bad');
  err.hidden = !message;
  if (message) err.textContent = message;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Sign in');
  const form = h('form', { class: 'stack' }, err, field('Email', email), field('Password', pw), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      const s = await post('/auth/login', { email: email.value, password: pw.value });
      begin(s);
    }, err);
  });
  const demo = h('div', { class: 'demo', hidden: !app.demo }, 'This is a demo company. Pick a job to look around as:', h('div', { class: 'who' },
    ...[['admin', 'Stowline-admin-1'], ['warehouse', 'Stowline-warehouse-1'], ['purchasing', 'Stowline-purchasing-1'],
      ['sales', 'Stowline-sales-1'], ['viewer', 'Stowline-viewer-1']].map(([r, p]) =>
      h('button', { type: 'button', class: 'small', onclick: () => { email.value = `${r}@demo.stowline`; pw.value = p; form.requestSubmit(btn); } }, ROLE_LABEL[r]))));
  clear(root, h('div', { class: 'auth' }, h('div', { class: 'scene' },
    h('div', { class: 'say' }, h('h1', 'Everything in its place, and you know where.'),
      h('p', 'Stock, purchasing, orders, shipping and invoices for a warehouse, in one app you run yourself.')), rack()), h('div', { class: 'box' },
    h('div', { class: 'brand' }, svg(ICONS.logo), h('div', 'Stowline', h('small', app.settings?.company_name || ''))),
    form, demo)));
  email.focus();
}

async function setup() {
  const presets = await get('/presets');
  const name = h('input', { required: true, autocomplete: 'name' });
  const company = h('input', { required: true });
  const email = h('input', { type: 'email', required: true, autocomplete: 'username' });
  const pw = h('input', { type: 'password', required: true, autocomplete: 'new-password', minlength: 10 });
  const country = select([{ value: '', label: 'Pick your country…' }, ...presets.countries.map((c) => ({ value: c.code || 'XX', label: c.name }))], '');
  const cur = select(presets.currencies.map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })), 'USD');
  const taxId = h('input', { placeholder: 'Optional' });
  const taxIdLabel = h('span', 'Tax ID');
  const taxInfo = h('p', { class: 'muted small', style: { margin: 0 } });
  country.addEventListener('change', () => {
    const c = presets.countries.find((x) => (x.code || 'XX') === country.value);
    if (!c) return;
    if (c.currency) cur.value = c.currency;
    taxIdLabel.textContent = c.tax_id_label;
    taxInfo.textContent = c.taxes.length
      ? `Starts with these taxes: ${c.taxes.map((t) => t.name).join(', ')}. Prices ${c.prices_include_tax ? 'include' : 'exclude'} tax by default. You can change all of this in Settings, and should check the rates with your accountant.`
      : 'No taxes are set up to start. Add yours in Settings.';
  });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit' }, 'Create admin account');
  const form = h('form', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'Welcome. Set up your company and the first admin account. You can add the rest of your team afterwards.'),
    err, field('Company name', company), field('Country', country), field('Base currency', cur, 'costs and stock value'),
    h('label', { class: 'f' }, taxIdLabel, taxId), taxInfo,
    h('hr', { style: { border: 0, borderTop: '1px solid var(--line)', width: '100%' } }),
    field('Your name', name), field('Email', email), field('Password', pw, 'at least 10 characters'), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      if (!country.value) throw new Error('Pick your country, or Other.');
      begin(await post('/setup', { name: name.value, email: email.value, password: pw.value, company_name: company.value,
        country: country.value === 'XX' ? '' : country.value, currency: cur.value, tax_id: taxId.value }));
    }, err);
  });
  clear(root, h('div', { class: 'auth solo' }, h('div', { class: 'box', style: { width: 'min(480px, calc(100% - 32px))' } }, h('div', { class: 'brand' }, svg(ICONS.logo), 'Stowline'), form)));
  company.focus();
}

function begin(s) {
  setSession(s);
  setCsrf(s.csrf);
  setFormats(s.settings || {});
  if (s.user) { shell = null; route(); } else if (s.needs_setup) setup(); else signIn();
}

async function start() {
  try {
    begin(await api('/session'));
  } catch (e) {
    clear(root, h('div', { class: 'auth solo' }, h('div', { class: 'box' }, alertBox('bad', e.message),
      h('div', { class: 'spacer' }), h('button', { onclick: start }, 'Try again'))));
  }
}

whenSignedOut(() => { if (app.user) { setSession({ user: null }); shell = null; signIn('Your session ended. Please sign in again.'); } });
window.addEventListener('hashchange', route);
export const restart = start;
start();
