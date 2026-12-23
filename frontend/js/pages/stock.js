import { csvUrl, get } from '../api.js';
import { app, can, locationOptions, warehouses } from '../state.js';
import {
  ICONS, KIND_LABEL, card, clear, date, dateTime, debounce, expiryBadge, h, kindBadge, money, pageHead, pager, qty, select, svg, table,
} from '../ui.js';

const whOptions = async (all = 'All warehouses') => [{ value: '', label: all }, ...(await warehouses()).map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` }))];
const csvBtn = (path, query) => h('a', { class: 'btn small', href: csvUrl(path, query()), onclick: (e) => { e.currentTarget.href = csvUrl(path, query()); } }, svg(ICONS.down), 'CSV');

export async function onHand(_p, content, query = {}) {
  const state = { warehouse_id: query.warehouse_id || '', location_id: query.location_id || '', product_id: query.product_id || '', q: '', page: 1 };
  const warn = app.settings.expiry_warning_days ?? 60;
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Search SKU, product, lot or bin' });
  const wh = select(await whOptions(), state.warehouse_id);
  const loc = select([{ value: '', label: 'All locations' }], '');
  async function fillLocations() {
    clear(loc, h('option', { value: '' }, 'All locations'));
    if (!state.warehouse_id && !state.location_id) return;
    for (const g of await locationOptions(state.warehouse_id || undefined)) {
      const og = h('optgroup', { label: g.group });
      for (const o of g.options) og.append(h('option', { value: o.value, selected: String(o.value) === String(state.location_id) }, o.label));
      loc.append(og);
    }
  }
  async function load() {
    const data = await get('/stock', state);
    clear(body, table([
      { label: 'SKU', render: (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku) },
      { label: 'Product', key: 'product' },
      { label: 'Location', render: (r) => h('span', { class: 'mono' }, r.location) },
      { label: 'Lot / serial', render: (r) => (r.lot ? h('a', { class: 'mono', href: `#/ledger?lot_id=${r.lot_id}` }, r.lot) : '—') },
      { label: 'Expiry', render: (r) => (r.expiry ? h('span', { class: 'nowrap' }, date(r.expiry), ' ', expiryBadge(r.days_left, warn)) : '—') },
      { label: 'On hand', num: true, render: (r) => qty(r.qty, r.uom) },
      { label: 'Available', num: true, render: (r) => qty(r.available) },
    ], data.items, { empty: 'No stock matches.' }), data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  const reload = () => { state.page = 1; load(); };
  search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
  wh.addEventListener('change', async () => { state.warehouse_id = wh.value; state.location_id = ''; await fillLocations(); reload(); });
  loc.addEventListener('change', () => { state.location_id = loc.value; reload(); });
  await fillLocations();
  clear(content, pageHead('Stock on hand', 'What is where, by location and lot. Available = on hand minus what is reserved for orders.'),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, wh, loc, h('span', { class: 'grow' }), csvBtn('/stock', () => state)), body));
  await load();
}

export async function lowStock(_p, content) {
  const rows = await get('/low-stock');
  clear(content,
    pageHead('Low stock', 'Products below their reorder point, company-wide or per warehouse, with a suggested order quantity.',
      h('a', { class: 'btn', href: csvUrl('/low-stock') }, svg(ICONS.down), 'Download CSV')),
    card(null, table([
      { label: 'SKU', render: (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku) },
      { label: 'Product', key: 'product' },
      { label: 'Warehouse', render: (r) => (r.rule === 'company' ? h('span', { class: 'muted' }, 'All (company-wide)') : r.warehouse) },
      { label: 'Status', render: (r) => h('span', { class: 'badge ' + (r.out_of_stock ? 'bad' : 'warn') }, r.out_of_stock ? 'Out of stock' : 'Low') },
      { label: 'On hand', num: true, render: (r) => qty(r.on_hand, r.uom) },
      { label: 'Minimum', num: true, render: (r) => qty(r.min) },
      { label: 'Maximum', num: true, render: (r) => qty(r.max) },
      { label: 'Suggested order', num: true, render: (r) => h('b', qty(r.suggested, r.uom)) },
    ], rows, { empty: 'Nothing is below its reorder point. Set reorder points on products to get alerts here.' })));
}

export async function lots(_p, content, query = {}) {
  const warn = app.settings.expiry_warning_days ?? 60;
  const state = { q: query.q || '', expiring: query.expiring || '', all: false };
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Lot or serial number', value: state.q });
  const exp = select([{ value: '', label: 'Any expiry' }, { value: String(warn), label: `Expiring within ${warn} days` }, { value: '0', label: 'Expired' }], state.expiring);
  const all = h('label', { class: 'check' }, h('input', { type: 'checkbox' }), 'Include used-up lots');
  async function load() {
    let rows = await get('/lots', { q: state.q, in_stock: state.all ? 'false' : 'true' });
    const today = new Date(new Date().toDateString());
    rows = rows.map((r) => ({ ...r, days: r.expiry ? Math.round((new Date(r.expiry + 'T00:00:00') - today) / 86400000) : null }));
    if (state.expiring !== '') rows = rows.filter((r) => r.days !== null && (state.expiring === '0' ? r.days < 0 : r.days <= Number(state.expiring)));
    clear(body, table([
      { label: 'Lot / serial', render: (r) => h('a', { class: 'mono', href: `#/ledger?lot_id=${r.id}` }, r.code) },
      { label: 'SKU', render: (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku) },
      { label: 'Product', key: 'product' },
      { label: 'Made', render: (r) => date(r.production_date) },
      { label: 'Expiry', render: (r) => (r.expiry ? h('span', { class: 'nowrap' }, date(r.expiry), ' ', expiryBadge(r.days, warn)) : '—') },
      { label: 'On hand', num: true, render: (r) => qty(r.qty) },
    ], rows, { empty: 'No lots match.' }));
  }
  search.addEventListener('input', debounce(() => { state.q = search.value; load(); }));
  exp.addEventListener('change', () => { state.expiring = exp.value; load(); });
  all.querySelector('input').addEventListener('change', (e) => { state.all = e.target.checked; load(); });
  clear(content, pageHead('Lots and expiry', 'Batches and serial numbers, soonest expiry first. Goods issues pick the first-expiring lot automatically (FEFO).'),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, exp, all), body));
  await load();
}

export async function ledger(_p, content, query = {}) {
  const state = { product_id: query.product_id || '', lot_id: query.lot_id || '', warehouse_id: query.warehouse_id || '', kind: '',
    q: '', date_from: '', date_to: '', page: 1 };
  const costs = can('costs.view');
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'SKU, product, operation, reference or partner' });
  const wh = select(await whOptions(), state.warehouse_id);
  const kind = select([{ value: '', label: 'All types' }, ...['receipt', 'pick', 'shipment', 'issue', 'transfer', 'adjustment', 'count', 'return', 'scrap'].map((k) => ({ value: k, label: KIND_LABEL[k] }))], '');
  const from = h('input', { type: 'date', 'aria-label': 'From date' });
  const to = h('input', { type: 'date', 'aria-label': 'To date' });
  const filterNote = h('div', { class: 'alert info', hidden: !(state.product_id || state.lot_id) });
  if (state.product_id || state.lot_id) {
    filterNote.append(`Showing one ${state.product_id ? 'product' : 'lot'} only. `, h('a', { href: '#/ledger' }, 'Show everything'));
  }
  async function load() {
    const data = await get('/moves', state);
    clear(body, table([
      { label: 'Date', render: (r) => dateTime(r.at), cls: 'nowrap small' },
      { label: 'Operation', render: (r) => h('a', { class: 'mono', href: `#/operations/${r.operation_id}` }, r.operation) },
      { label: 'Type', render: (r) => kindBadge(r.kind) },
      { label: 'SKU', render: (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku) },
      { label: 'Lot', render: (r) => r.lot || '—', cls: 'mono small' },
      { label: 'From', render: (r) => h('span', { class: r.from_usage === 'internal' ? 'mono small' : 'muted small' }, r.from) },
      { label: 'To', render: (r) => h('span', { class: r.to_usage === 'internal' ? 'mono small' : 'muted small' }, r.to) },
      { label: 'Qty', num: true, render: (r) => qty(r.qty, r.uom) },
      ...(costs ? [{ label: 'Value', num: true, render: (r) => (r.value ? money(r.value) : '—'), cls: (r) => (r.value > 0 ? 'plus' : r.value < 0 ? 'minus' : '') }] : []),
      { label: 'By', render: (r) => r.by || '—', cls: 'small' },
    ], data.items, { empty: 'No stock moves match.' }), data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  const reload = () => { state.page = 1; load(); };
  search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
  wh.addEventListener('change', () => { state.warehouse_id = wh.value; reload(); });
  kind.addEventListener('change', () => { state.kind = kind.value; reload(); });
  from.addEventListener('change', () => { state.date_from = from.value; reload(); });
  to.addEventListener('change', () => { state.date_to = to.value; reload(); });
  clear(content, pageHead('Stock ledger', 'Every stock move, newest first. Moves are never edited or deleted; corrections are new moves.'),
    h('div', { class: 'stack' }, filterNote,
      h('section', { class: 'card' }, h('div', { class: 'filters' }, search, wh, kind, from, to, h('span', { class: 'grow' }), csvBtn('/moves', () => state)), body)));
  await load();
}

export async function valuation(_p, content) {
  if (!can('costs.view')) { clear(content, h('div', { class: 'alert bad' }, "Your role can't see costs.")); return; }
  const state = { warehouse_id: '' };
  const wh = select(await whOptions(), '');
  const body = h('div');
  const total = h('div', { class: 'card kpi' });
  async function load() {
    const data = await get('/reports/valuation', state);
    clear(total, h('div', { class: 'label' }, 'Total stock value'), h('div', { class: 'value' }, money(data.total)),
      h('div', { class: 'note' }, `${data.items.length} products in stock · FIFO products at their remaining layer costs, average-cost products at quantity × average cost`));
    clear(body, table([
      { label: 'SKU', render: (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku) },
      { label: 'Product', key: 'product' },
      { label: 'Category', render: (r) => r.category || '—' },
      { label: 'Costing', render: (r) => (r.costing === 'fifo' ? 'FIFO' : 'Average') },
      { label: 'Quantity', num: true, render: (r) => qty(r.qty, r.uom) },
      { label: 'Unit cost', num: true, render: (r) => money(r.unit_cost, 2) },
      { label: 'Value', num: true, render: (r) => h('b', money(r.value)) },
    ], data.items, { empty: 'Nothing in stock.' }));
  }
  wh.addEventListener('change', () => { state.warehouse_id = wh.value; load(); });
  clear(content, pageHead('Stock valuation', `In ${app.settings.currency}. Warehouse figures share a product's value by quantity.`),
    h('div', { class: 'stack' }, total, h('section', { class: 'card' }, h('div', { class: 'filters' }, wh, h('span', { class: 'grow' }), csvBtn('/reports/valuation', () => state)), body)));
  await load();
}
