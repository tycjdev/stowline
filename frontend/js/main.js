// App start-up: session, sign-in, the shell (sidebar + top bar) and a small hash router.
import { api, get, post, setCsrf, whenSignedOut } from './api.js';
import { app, can, go, setSession } from './state.js';
import { ICONS, ROLE_LABEL, alertBox, busy, clear, field, h, select, setFormats, svg, toast } from './ui.js';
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
    ['sales-orders', 'Sales orders', 'ops'], ['shipments', 'Shipments', 'box'], ['invoices', 'Invoices', 'ledger', 'finance.view'],
    ['returns', 'Returns', 'ops'], ['partners?role=customer', 'Customers', 'users'],
  ] },
  { group: 'Purchasing', items: [
    ['purchase-orders', 'Purchase orders', 'ops'], ['bills', 'Supplier bills', 'ledger', 'finance.view'],
    ['partners?role=supplier', 'Suppliers', 'users'],
  ] },
  { group: 'Warehouse', items: [
    ['stock', 'Stock on hand', 'stack'], ['waves', 'Pick waves', 'box'], ['operations/new/receipt', 'Receive goods', 'down', 'stock.receive'],
    ['operations/new/transfer', 'Move stock', 'ops', 'stock.move'], ['transit', 'In transit', 'ops'],
    ['counts', 'Stock counts', 'stack'], ['operations/new/adjustment', 'Adjust', 'ops', 'stock.adjust'],
    ['operations', 'All operations', 'ledger'],
    ['low-stock', 'Low stock', 'alert', null, 'low'], ['lots', 'Lots & expiry', 'box'], ['ledger', 'Stock ledger', 'ledger'],
  ] },
  { group: 'Money', items: [['payments', 'Payments', 'ledger', 'finance.view'], ['aging', 'Aging', 'alert', 'finance.view'],
    ['valuation', 'Stock valuation', 'ledger', 'costs.view'], ['reports', 'Reports', 'dash']] },
  { group: 'Catalogue', items: [['products', 'Products', 'box'], ['categories', 'Categories', 'stack'], ['warehouses', 'Warehouses', 'wh']] },
  { group: 'Admin', items: [['users', 'People', 'users', 'users.manage'], ['settings', 'Settings', 'gear', 'settings.edit'],
    ['import', 'Import CSV', 'down', 'import'], ['integrations', 'API & webhooks', 'gear', 'integrations'], ['audit', 'Audit log', 'audit', 'audit.view']] },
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
  const scanInput = h('input', { type: 'search', placeholder: 'Scan or type a barcode, SKU, GTIN, lot or bin…', 'aria-label': 'Scan or search' });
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
  shell = h('div', { class: 'app' },
    h('aside', { class: 'side' },
      h('div', { class: 'brand' }, svg(ICONS.logo), h('div', 'Haulbook', h('small', app.settings.company_name))),
      nav,
      h('div', { class: 'me' }, h('b', u.name), ROLE_LABEL[u.role], ' · ', h('a', { href: '#/account' }, 'My account'), ' · ',
        h('a', { href: '#', onclick: (e) => { e.preventDefault(); signOut(); } }, 'Sign out'))),
    h('div', { class: 'main' },
      h('header', { class: 'top' }, h('div', { class: 'scan' }, svg(ICONS.scan), scanInput), h('div', { class: 'grow' }),
        can('sales.edit') ? h('a', { class: 'btn small', href: '#/sales-orders/new' }, svg(ICONS.plus), 'Sales order') : null,
        can('purchase.edit') ? h('a', { class: 'btn small', href: '#/purchase-orders/new' }, svg(ICONS.plus), 'Purchase order') : null,
        can('stock.receive') ? h('a', { class: 'btn small', href: '#/operations/new/receipt' }, svg(ICONS.plus), 'Receive') : null),
      content));
  clear(root, shell);
  refreshBadges();
}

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
  const demo = h('div', { class: 'demo', hidden: true }, 'Demo accounts: ',
    ...[['admin', 'Haulbook-admin-1'], ['warehouse', 'Haulbook-warehouse-1'], ['purchasing', 'Haulbook-purchasing-1'],
      ['sales', 'Haulbook-sales-1'], ['viewer', 'Haulbook-viewer-1']].map(([r, p]) =>
      h('button', { type: 'button', class: 'small', onclick: () => { email.value = `${r}@demo.haulbook`; pw.value = p; } }, ROLE_LABEL[r])));
  if (app.settings?.company_name === 'Bayanihan Distribution Corp.') demo.hidden = false;
  clear(root, h('div', { class: 'auth' }, h('div', { class: 'box' },
    h('div', { class: 'brand' }, svg(ICONS.logo), h('div', 'Haulbook', h('small', { style: { color: 'var(--ink-3)' } }, app.settings?.company_name || ''))),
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
  clear(root, h('div', { class: 'auth' }, h('div', { class: 'box', style: { width: 'min(460px, 100%)' } }, h('div', { class: 'brand' }, svg(ICONS.logo), 'Haulbook'), form)));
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
    clear(root, h('div', { class: 'auth' }, h('div', { class: 'box' }, alertBox('bad', e.message),
      h('div', { class: 'spacer' }), h('button', { onclick: start }, 'Try again'))));
  }
}

whenSignedOut(() => { if (app.user) { setSession({ user: null }); shell = null; signIn('Your session ended. Please sign in again.'); } });
window.addEventListener('hashchange', route);
export const restart = start;
start();
