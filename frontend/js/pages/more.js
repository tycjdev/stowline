// Returns, stock counts, reports, CSV import and integrations.
import { csvUrl, del, get, patch, post } from '../api.js';
import { app, can, go, partnersOf, warehouses } from '../state.js';
import {
  alertBox, busy, card, clear, confirmBox, dateTime, field, h, money, num, pageHead, qty, select, statusBadge, table, todayISO, toast,
} from '../ui.js';
import { actionButton, pdfButton } from './docs.js';
import { productPicker } from './operations.js';

const DISPOSITION = { restock: 'Back to stock', quarantine: 'To quarantine', scrap: 'Scrap' };

// ---------------------------------------------------------------- returns

export async function returns(_p, content, query = {}) {
  const kind = query.kind || '';
  const rows = await get('/returns', { kind });
  clear(content, pageHead('Returns', 'Customer returns (RMA) booked back in, and goods sent back to suppliers.',
    can('returns.edit') ? h('a', { class: 'btn primary', href: '#/returns/new' }, 'New return') : null),
  h('section', { class: 'card' }, h('div', { class: 'filters' },
    h('a', { class: `btn ${kind === '' ? 'primary' : ''}`, href: '#/returns' }, 'All'),
    h('a', { class: `btn ${kind === 'customer' ? 'primary' : ''}`, href: '#/returns?kind=customer' }, 'From customers'),
    h('a', { class: `btn ${kind === 'supplier' ? 'primary' : ''}`, href: '#/returns?kind=supplier' }, 'To suppliers')),
  table([{ label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number) },
    { label: 'Kind', render: (r) => (r.kind === 'customer' ? 'From customer' : 'To supplier') },
    { label: 'Customer / supplier', key: 'partner' }, { label: 'Warehouse', key: 'warehouse' }, { label: 'Reason', render: (r) => r.reason || '—' },
    { label: 'Status', render: (r) => statusBadge(r.status) }, { label: 'Created', render: (r) => dateTime(r.created_at) }], rows,
  { onRow: (r) => go(`returns/${r.id}`), empty: 'No returns yet.' })));
}

export async function returnForm(_p, content, query = {}) {
  const whs = await warehouses();
  const kind = select([{ value: 'customer', label: 'From a customer' }, { value: 'supplier', label: 'To a supplier' }], query.kind || 'customer');
  const orderNo = h('input', { class: 'mono', placeholder: 'SO-… or PO-… (optional)' });
  const partner = h('select');
  const wh = select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), whs[0]?.id);
  const reason = h('input', { placeholder: 'Damaged, wrong item, not needed…' });
  const notes = h('textarea', { rows: 2 });
  const linesBox = h('div');
  const state = { order: null, lines: [] };
  async function fillPartners() {
    const list = await partnersOf(kind.value === 'customer' ? 'customer' : 'supplier');
    clear(partner, list.map((p) => h('option', { value: p.id }, p.name)));
  }
  async function findOrder() {
    state.order = null;
    const v = orderNo.value.trim();
    if (!v) { draw(); return; }
    const api = kind.value === 'customer' ? '/sales-orders' : '/purchase-orders';
    const hit = (await get(api, { q: v })).items.find((o) => o.number.toLowerCase() === v.toLowerCase());
    if (!hit) { toast(`No ${kind.value === 'customer' ? 'sales' : 'purchase'} order ${v}.`, true); draw(); return; }
    state.order = await get(`${api}/${hit.id}`);
    partner.value = state.order.customer_id || state.order.supplier_id;
    wh.value = state.order.warehouse_id;
    state.lines = state.order.lines.map((l) => ({ product_id: l.product_id, sku: l.sku, description: l.description, uom: l.uom, tracking: l.tracking,
      max: kind.value === 'customer' ? l.qty_shipped - l.qty_returned : l.qty_received - l.qty_returned,
      so_line_id: kind.value === 'customer' ? l.id : null, po_line_id: kind.value === 'supplier' ? l.id : null, qty: 0, lot_code: '', disposition: 'restock' }))
      .filter((l) => l.max > 0);
    draw();
  }
  function draw() {
    const rows = state.lines.map((l, i) => {
      const q = h('input', { type: 'number', min: 0, step: 'any', value: l.qty, style: { width: '90px' }, oninput: (e) => { l.qty = Number(e.target.value); } });
      const lot = h('input', { class: 'mono', value: l.lot_code, placeholder: l.tracking === 'serial' ? 'Serials, one per line or comma' : l.tracking === 'lot' ? 'Lot' : '—',
        disabled: l.tracking === 'none', oninput: (e) => { l.lot_code = e.target.value; } });
      const disp = select(Object.entries(DISPOSITION).map(([value, label]) => ({ value, label })), l.disposition);
      disp.addEventListener('change', () => { l.disposition = disp.value; });
      return h('tr', h('td', h('b', l.sku), h('div', { class: 'muted small' }, l.description)),
        h('td', { class: 'num muted' }, l.max != null ? `up to ${qty(l.max)} ${l.uom}` : l.uom), h('td', q), h('td', lot),
        kind.value === 'customer' ? h('td', disp) : null,
        h('td', h('button', { type: 'button', class: 'ghost del', onclick: () => { state.lines.splice(i, 1); draw(); } }, '✕')));
    });
    clear(linesBox, h('table', { class: 't lines' }, h('thead', h('tr', ['Product', '', 'Qty', 'Lot / serials', kind.value === 'customer' ? 'Goes to' : null, ''].filter((x) => x !== null).map((x) => h('th', x)))),
      h('tbody', rows.length ? rows : h('tr', h('td', { colspan: 6, class: 'muted' }, 'Enter an order number above, or add products below.')))),
    h('div', { style: { marginTop: '8px', maxWidth: '420px' } }, productPicker((p) => {
      state.lines.push({ product_id: p.id, sku: p.sku, description: p.name, uom: p.uom.symbol, tracking: p.tracking, max: null, qty: 1, lot_code: '', disposition: 'restock' });
      draw();
    }, 'Add a product…')));
  }
  kind.addEventListener('change', async () => { state.order = null; state.lines = []; orderNo.value = ''; await fillPartners(); draw(); });
  orderNo.addEventListener('change', findOrder);
  await fillPartners();
  draw();
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary' }, 'Create return');
  save.addEventListener('click', () => busy(save, async () => {
    const lines = state.lines.filter((l) => l.qty > 0).map((l) => ({ product_id: l.product_id, qty: l.qty, lot_code: l.lot_code || null,
      disposition: kind.value === 'customer' ? l.disposition : 'restock', so_line_id: l.so_line_id || null, po_line_id: l.po_line_id || null }));
    if (!lines.length) throw new Error('Enter what is coming back.');
    const r = await post('/returns', { kind: kind.value, partner_id: Number(partner.value), warehouse_id: Number(wh.value),
      sales_order_id: kind.value === 'customer' ? state.order?.id || null : null, purchase_order_id: kind.value === 'supplier' ? state.order?.id || null : null,
      reason: reason.value, notes: notes.value, lines });
    go(`returns/${r.id}`);
  }, err));
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/returns' }, 'Returns'), ' / New'), pageHead('New return', 'Nothing moves until you process it.'),
    h('div', { class: 'stack' }, err, card('Return', h('div', { class: 'form-grid' }, field('Kind', kind), field('Order', orderNo, 'Fills in the lines that can come back'),
      field('Customer / supplier', partner), field('Warehouse', wh), field('Reason', reason), field('Notes', notes))),
    card('Lines', linesBox), h('div', { class: 'row' }, h('span', { class: 'grow' }), save)));
}

export async function returnDetail({ id }, content) {
  const r = await get(`/returns/${id}`);
  const btns = [];
  if (r.status === 'open' && can('returns.edit')) {
    btns.push(actionButton(r.kind === 'customer' ? 'Book goods in' : 'Send goods back', async () => {
      if (!(await confirmBox('Process this return?', r.kind === 'customer' ? 'The goods are booked into stock, quarantine or scrap as each line says.' : 'The goods are taken out of stock and sent to the supplier.', 'Process'))) return;
      await post(`/returns/${r.id}/process`); toast(`${r.number} processed.`); returnDetail({ id }, content);
    }, 'primary'), actionButton('Cancel return', async () => {
      if (!(await confirmBox('Cancel this return?', 'Nothing has moved yet, so nothing changes in stock.', 'Cancel return', true))) return;
      await post(`/returns/${r.id}/cancel`); toast(`${r.number} cancelled.`); returnDetail({ id }, content);
    }, 'danger'));
  }
  if (r.status === 'done' && r.kind === 'customer' && !r.credit_note_id && r.sales_order_id && can('invoice.edit')) {
    btns.push(h('a', { class: 'btn', href: `#/sales-orders/${r.sales_order_id}` }, 'Open the order to credit it'));
  }
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/returns' }, 'Returns'), ' / ', r.number),
    pageHead(r.number, h('span', statusBadge(r.status), ` ${r.kind === 'customer' ? 'From' : 'To'} ${r.partner} · ${r.warehouse}`), ...btns),
    h('div', { class: 'grid split' },
      card('Lines', table([{ label: 'SKU', key: 'sku' }, { label: 'Product', key: 'product' }, { label: 'Lot / serials', render: (l) => l.lot_code || '—' },
        { label: 'Qty', num: true, render: (l) => `${qty(l.qty)} ${l.uom}` },
        r.kind === 'customer' ? { label: 'Goes to', render: (l) => DISPOSITION[l.disposition] } : null].filter(Boolean), r.lines)),
      card('Details', h('dl', { class: 'facts' }, h('dt', 'Reason'), h('dd', r.reason || '—'), h('dt', 'Notes'), h('dd', r.notes || '—'),
        h('dt', 'Created'), h('dd', dateTime(r.created_at)), h('dt', 'Processed'), h('dd', r.done_at ? dateTime(r.done_at) : '—'),
        r.operation_id ? [h('dt', 'Stock operation'), h('dd', h('a', { href: `#/operations/${r.operation_id}` }, 'View'))] : null,
        r.credit_note_id ? [h('dt', 'Credit note'), h('dd', h('a', { href: `#/invoices/${r.credit_note_id}` }, 'View'))] : null))));
}

// ---------------------------------------------------------------- counts

export async function counts(_p, content) {
  const [rows, whs] = await Promise.all([get('/counts'), warehouses()]);
  const wh = select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), whs[0]?.id);
  const scope = select([{ value: 'all', label: 'Every location' }, { value: 'zone', label: 'One zone' }, { value: 'A', label: 'Class A products (cycle count)' },
    { value: 'B', label: 'Class B products' }, { value: 'C', label: 'Class C products' }], 'all');
  const zone = h('input', { placeholder: 'Zone, like A', style: { width: '90px' } });
  const blind = h('input', { type: 'checkbox', checked: true });
  const zoneField = field('Zone', zone);
  const sync = () => { zoneField.hidden = scope.value !== 'zone'; };
  scope.addEventListener('change', sync); sync();
  const start = h('button', { class: 'primary' }, 'Start count');
  const err = alertBox('bad'); err.hidden = true;
  start.addEventListener('click', () => busy(start, async () => {
    const body = { warehouse_id: Number(wh.value), blind: blind.checked };
    if (scope.value === 'zone') body.zone = zone.value;
    if ('ABC'.includes(scope.value) && scope.value.length === 1) body.abc_class = scope.value;
    const c = await post('/counts', body);
    go(`counts/${c.id}`);
  }, err));
  clear(content, pageHead('Stock counts', 'Full or cycle counts. Counters can count blind, and differences post as one adjustment after review.'),
    h('div', { class: 'grid split' },
      card('Counts', table([{ label: 'Count', render: (c) => h('span', { class: 'mono' }, c.number) }, { label: 'Warehouse', key: 'warehouse' },
        { label: 'Scope', key: 'scope' }, { label: 'Progress', num: true, render: (c) => `${c.lines_counted} / ${c.lines_total}` },
        { label: 'Status', render: (c) => statusBadge(c.status) }, { label: 'Started', render: (c) => dateTime(c.created_at) }], rows,
      { onRow: (c) => go(`counts/${c.id}`), empty: 'No counts yet.' })),
      can('stock.adjust') ? card('New count', h('div', { class: 'stack' }, err, field('Warehouse', wh), field('What to count', scope), zoneField,
        h('label', { class: 'check' }, blind, ' Blind count (counters don\'t see the expected quantity)'), h('div', start))) : null));
}

export async function countDetail({ id }, content) {
  const c = await get(`/counts/${id}`);
  const reload = () => countDetail({ id }, content);
  const act = (action, label, cls = '', text = null) => actionButton(label, async () => {
    if (text && !(await confirmBox(label, text, label, cls === 'danger'))) return;
    await post(`/counts/${c.id}/action`, { action }); toast(`${c.number}: ${label.toLowerCase()}.`); reload();
  }, cls);
  const editable = c.status === 'open' && can('stock.adjust');
  const inputs = new Map();
  const btns = [pdfButton(`/api/documents/count-sheet/${c.id}.pdf`, 'Count sheet')];
  if (editable) {
    btns.push(actionButton('Save counts', async () => { await saveCounts(); toast('Counts saved.'); reload(); }),
      actionButton('Send for review', async () => { await saveCounts(); await post(`/counts/${c.id}/action`, { action: 'review' }); reload(); }, 'primary'));
  }
  if (c.status === 'review' && can('stock.adjust')) btns.push(act('reopen', 'Reopen for counting'), act('post', 'Post differences', 'primary', 'Post the differences as one stock adjustment? This changes stock on hand.'));
  if (['open', 'review'].includes(c.status) && can('stock.adjust')) btns.push(act('cancel', 'Cancel count', 'danger', 'Cancel this count? Nothing is posted.'));
  async function saveCounts() {
    const lines = [...inputs].filter(([, i]) => i.value !== '').map(([lid, i]) => ({ id: lid, counted_qty: Number(i.value) }));
    if (lines.length) await post(`/counts/${c.id}/entries`, { lines });
  }
  const hidden = c.lines.length && !('expected_qty' in c.lines[0]);
  const cols = [{ label: 'Location', render: (l) => h('b', { class: 'mono' }, l.location) }, { label: 'SKU', key: 'sku' }, { label: 'Product', key: 'product' },
    { label: 'Lot', render: (l) => l.lot || '—' }];
  if (!hidden) cols.push({ label: 'Expected', num: true, render: (l) => qty(l.expected_qty) });
  cols.push({ label: 'Counted', num: true, render: (l) => {
    if (!editable) return l.counted_qty != null ? qty(l.counted_qty) : h('span', { class: 'muted' }, 'not counted');
    const i = h('input', { type: 'number', min: 0, step: 'any', value: l.counted_qty ?? '', style: { width: '90px' } });
    inputs.set(l.id, i);
    return i;
  } });
  if (!hidden) cols.push({ label: 'Difference', num: true, render: (l) => (l.difference == null ? '' : h('span', { class: `badge ${Number(l.difference) === 0 ? 'ok' : 'bad'}` }, (l.difference > 0 ? '+' : '') + qty(l.difference))) });
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/counts' }, 'Stock counts'), ' / ', c.number),
    pageHead(c.number, h('span', statusBadge(c.status), ` ${c.warehouse} · ${c.scope} · ${c.lines_counted} of ${c.lines_total} counted${c.blind ? ' · blind' : ''}`), ...btns),
    h('div', { class: 'stack' },
      hidden ? alertBox('info', 'This is a blind count, so expected quantities are hidden. Count what you see.') : null,
      !hidden && c.blind && c.status === 'open' ? alertBox('info', 'This is a blind count: counters don\'t see the expected quantities. You see them because you are an admin.') : null,
      c.status === 'review' ? alertBox('warn', 'Check the differences. Posting adjusts stock to what was counted.') : null,
      c.operation_id ? alertBox('ok', 'Posted. ', h('a', { href: `#/operations/${c.operation_id}` }, 'See the adjustment')) : null,
      card('Lines', table(cols, c.lines, { empty: 'Nothing in these locations.' }))));
}

// ---------------------------------------------------------------- reports

const REPORTS = {
  sales: { title: 'Sales', perm: 'finance.view', api: '/reports/sales', sub: 'Invoiced, net of credit notes, before tax.', group: ['customer', 'product', 'month'] },
  purchases: { title: 'Purchases', perm: 'finance.view', api: '/reports/purchases', sub: 'Supplier bills before tax.', group: ['supplier', 'product', 'month'] },
  movements: { title: 'Stock movements', perm: null, api: '/reports/movements', sub: 'In, out and adjusted per product for the period.' },
  slow: { title: 'Slow movers', perm: null, api: '/reports/slow-movers', sub: 'Stock with little or nothing going out in the last 90 days.' },
  turnover: { title: 'Turnover', perm: 'costs.view', api: '/reports/turnover', sub: 'Cost of goods out against average stock value.' },
  ageing: { title: 'Stock ageing', perm: 'costs.view', api: '/reports/ageing', sub: 'How long stock has been here, from its cost layers.' },
  abc: { title: 'ABC analysis', perm: 'costs.view', api: '/reports/abc', sub: 'A = the products making 80% of outgoing value, B the next 15%, C the rest.' },
};
const LABELS = { sku: 'SKU', product: 'Product', name: 'Name', net: 'Net', tax: 'Tax', documents: 'Documents', uom: 'Unit', on_hand: 'On hand',
  out_qty: 'Out', days_of_cover: 'Days of cover', days_since_out: 'Days since last out', value: 'Value', opening_value: 'Opening value',
  closing_value: 'Closing value', cost_of_goods_out: 'Cost of goods out', turns: 'Turns', days_on_hand: 'Days on hand', class: 'Class',
  out_value: 'Out value', share_pct: 'Share %', total_value: 'Total value', opening: 'Opening', received: 'Received', issued: 'Issued', returned: 'Returned', adjusted: 'Adjusted', transferred: 'Transferred', closing: 'Closing' };
const MONEY_KEYS = new Set(['net', 'tax', 'value', 'opening_value', 'closing_value', 'cost_of_goods_out', 'out_value', 'total_value']);

export async function reports(_p, content, query = {}) {
  const avail = Object.entries(REPORTS).filter(([, r]) => !r.perm || can(r.perm));
  const key = REPORTS[query.r] && avail.some(([k]) => k === query.r) ? query.r : avail[0][0];
  const R = REPORTS[key];
  const state = { date_from: query.date_from || todayISO(-90), date_to: query.date_to || todayISO(), group: query.group || R.group?.[0] || '' };
  const body = h('div');
  const from = h('input', { type: 'date', value: state.date_from });
  const to = h('input', { type: 'date', value: state.date_to });
  const grp = R.group ? select(R.group.map((g) => ({ value: g, label: `By ${g}` })), state.group) : null;
  const usesDates = ['sales', 'purchases', 'movements', 'turnover'].includes(key);
  const q = () => (usesDates ? { date_from: from.value, date_to: to.value, ...(grp ? { group: grp.value } : {}) } : {});
  async function load() {
    const data = await get(R.api, q());
    let items = data.items;
    if (key === 'ageing') items = items.map((r) => ({ product_id: r.product_id, sku: r.sku, product: r.product, ...Object.fromEntries(r.buckets.map((b) => [`${b.days} days`, b.value])), total_value: r.total_value }));
    const keys = items.length ? Object.keys(items[0]).filter((k) => !['product_id', 'key', 'by_warehouse', 'last_out'].includes(k) && typeof items[0][k] !== 'object') : [];
    const isMoney = (k) => MONEY_KEYS.has(k) || / days$/.test(k);
    const cols = keys.map((k) => ({ label: LABELS[k] || k, num: typeof items[0][k] === 'number' || items[0][k] === null,
      render: (r) => (r[k] == null ? '—' : isMoney(k) ? money(r[k]) : typeof r[k] === 'number' ? num(r[k], k === 'turns' || k === 'share_pct' ? 2 : 0) : r[k]) }));
    if (keys.includes('sku')) cols[keys.indexOf('sku')].render = (r) => h('a', { class: 'sku', href: `#/products/${r.product_id}` }, r.sku);
    const summary = [];
    if (data.total != null && typeof data.total !== 'object') summary.push(['Total', money(data.total)]);
    if (data.total?.turns != null) summary.push(['Turns', num(data.total.turns, 2)], ['Cost of goods out', money(data.total.cost_of_goods_out)]);
    if (data.summary) for (const [c, s] of Object.entries(data.summary)) summary.push([`Class ${c}`, `${s.products} products · ${s.share_pct}%`]);
    clear(body, summary.length ? h('div', { class: 'grid k4', style: { padding: '14px 18px' } }, summary.map(([k, v]) => h('div', { class: 'card kpi' }, h('div', { class: 'label' }, k), h('div', { class: 'value' }, v)))) : null,
      table(cols, items, { empty: 'Nothing for this period.' }));
  }
  const run = h('button', { onclick: () => load() }, 'Show');
  const csv = h('a', { class: 'btn', href: '#', onclick: (e) => { e.currentTarget.href = csvUrl(R.api, q()); } }, 'Download CSV');
  clear(content, pageHead('Reports', `Amounts in ${app.settings.currency}.`),
    h('div', { class: 'stack' }, h('div', { class: 'tabs' }, avail.map(([k, r]) => h('a', { class: `btn ${k === key ? 'primary' : ''}`, href: `#/reports?r=${k}` }, r.title))),
      h('section', { class: 'card' }, h('div', { style: { padding: '14px 18px 0' } }, h('h2', R.title), h('p', { class: 'muted', style: { margin: '2px 0 0' } }, R.sub)),
        h('div', { class: 'filters' }, usesDates ? [field('From', from), field('To', to)] : null, grp ? field('Group', grp) : null, usesDates ? run : null, h('span', { class: 'grow' }), csv), body)));
  await load();
}

// ---------------------------------------------------------------- CSV import

const IMPORTS = [
  ['products', 'Products', 'SKU, name, category, unit, GTIN, tracking, costing, prices, reorder point and more. Existing SKUs are updated.', 'catalog.edit'],
  ['partners', 'Customers and suppliers', 'Name, whether customer and/or supplier, contact, addresses, country, currency and terms.', 'partners.edit'],
  ['locations', 'Locations', 'Warehouse code, location code, role, zone and pick sequence.', 'places.edit'],
  ['opening_stock', 'Opening stock', 'SKU, warehouse, location, quantity, unit cost, lot and expiry. Posts one adjustment.', 'stock.adjust'],
];

export async function importPage(_p, content) {
  const cards = IMPORTS.filter(([, , , perm]) => can(perm)).map(([kind, title, text]) => {
    const file = h('input', { type: 'file', accept: '.csv,text/csv' });
    const out = h('div');
    const check = h('button', {}, 'Check file');
    const load = h('button', { class: 'primary', disabled: true }, 'Import');
    let csv = '';
    file.addEventListener('change', async () => { csv = file.files[0] ? await file.files[0].text() : ''; load.disabled = true; clear(out); });
    const run = (dry) => async () => {
      if (!csv) throw new Error('Choose a CSV file first.');
      const r = await post(`/import/${kind}`, { csv, dry_run: dry });
      clear(out, r.errors.length
        ? alertBox('bad', h('b', `${r.errors.length} rows have problems, so nothing was ${dry ? 'checked as ready' : 'imported'}.`),
          h('ul', { style: { margin: '6px 0 0', paddingLeft: '18px' } }, r.errors.slice(0, 20).map((e) => h('li', `Row ${e.row}: ${e.error}`))))
        : alertBox('ok', dry ? `Ready: ${r.created} new and ${r.updated} updated. Press Import to save.` : `Imported: ${r.created} new and ${r.updated} updated.`));
      load.disabled = !dry || !!r.errors.length;
      if (!dry) { csv = ''; file.value = ''; }
    };
    check.addEventListener('click', () => busy(check, run(true)));
    load.addEventListener('click', () => busy(load, run(false)));
    return card(title, h('div', { class: 'stack' }, h('p', { class: 'muted', style: { margin: 0 } }, text),
      h('a', { href: `/api/import/${kind}/template.csv` }, 'Download the template'), file, h('div', { class: 'row', style: { gap: '8px' } }, check, load), out));
  });
  clear(content, pageHead('Import from CSV', 'Check a file first. Imports are all or nothing: if any row has a problem, nothing is saved. Commas, semicolons and tabs all work.'),
    h('div', { class: 'grid k2' }, cards));
}

// ---------------------------------------------------------------- integrations

export async function integrations(_p, content) {
  const [keys, hooks] = await Promise.all([get('/api-keys'), get('/webhooks')]);
  const reload = () => integrations(_p, content);
  const keyName = h('input', { placeholder: 'Shopify sync, BI tool…' });
  const keyRole = select([['viewer', 'Read-only'], ['sales', 'Sales / dispatch'], ['purchasing', 'Purchasing'], ['warehouse', 'Warehouse staff'], ['admin', 'Admin']].map(([value, label]) => ({ value, label })), 'viewer');
  const newKey = h('div');
  const makeKey = h('button', { class: 'primary' }, 'Create key');
  makeKey.addEventListener('click', () => busy(makeKey, async () => {
    const k = await post('/api-keys', { name: keyName.value, role: keyRole.value });
    keyName.value = '';
    const keyText = h('code', { class: 'mono', style: { wordBreak: 'break-all' } }, k.key);
    clear(newKey, alertBox('warn', h('div', h('b', 'Copy this key now. It is shown only once.')), h('div', { style: { margin: '6px 0' } }, keyText),
      h('button', { onclick: async () => { try { await navigator.clipboard.writeText(k.key); toast('Copied.'); } catch { toast('Select the key and copy it.', true); } } }, 'Copy')));
    clear(keyList, keyTable(await get('/api-keys')));
  }));
  const keyTable = (list) => table([{ label: 'Name', key: 'name' }, { label: 'Key starts', render: (k) => h('span', { class: 'mono' }, `sl_${k.prefix}_…`) },
    { label: 'Role', key: 'role' }, { label: 'Last used', render: (k) => (k.last_used_at ? dateTime(k.last_used_at) : 'Never') },
    { label: '', render: (k) => (k.revoked_at ? h('span', { class: 'badge' }, 'Revoked') : h('button', { class: 'danger', onclick: async () => {
      if (await confirmBox(`Revoke ${k.name}?`, 'Anything using this key stops working at once.', 'Revoke', true)) { await del(`/api-keys/${k.id}`); reload(); }
    } }, 'Revoke')) }], list, { empty: 'No API keys yet.' });
  const keyList = h('div', keyTable(keys));

  const url = h('input', { type: 'url', placeholder: 'https://example.com/stowline-hook' });
  const evBoxes = hooks.events.map((e) => [e, h('input', { type: 'checkbox' })]);
  const secretBox = h('div');
  const makeHook = h('button', { class: 'primary' }, 'Add webhook');
  makeHook.addEventListener('click', () => busy(makeHook, async () => {
    const evs = evBoxes.filter(([, b]) => b.checked).map(([e]) => e);
    const w = await post('/webhooks', { url: url.value, events: evs.length ? evs : ['*'] });
    clear(secretBox, alertBox('warn', h('b', 'Signing secret, shown only once: '), h('code', { class: 'mono', style: { wordBreak: 'break-all' } }, w.secret),
      h('div', { class: 'small' }, 'Each delivery has an X-Stowline-Signature header: sha256= and the HMAC-SHA256 of the body with this secret.')));
    url.value = '';
    clear(hookList, hookCards((await get('/webhooks')).items));
  }));
  const hookCards = (items) => (items.length ? items.map((w) => h('div', { class: 'card', style: { padding: '12px' } },
    h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap' } }, h('b', { class: 'mono grow' }, w.url), statusBadge(w.is_active ? 'open' : 'closed', w.is_active ? 'Active' : 'Paused'),
      actionButton('Send test', async () => { await post(`/webhooks/${w.id}/test`); toast('Test queued.'); setTimeout(reload, 1500); }),
      actionButton(w.is_active ? 'Pause' : 'Resume', async () => { await patch(`/webhooks/${w.id}`, { is_active: !w.is_active }); reload(); }),
      actionButton('Delete', async () => { if (await confirmBox('Delete this webhook?', 'Stowline stops sending events to it.', 'Delete', true)) { await del(`/webhooks/${w.id}`); reload(); } }, 'danger')),
    h('div', { class: 'muted small', style: { margin: '6px 0' } }, `Events: ${w.events.join(', ') || 'every event'}`),
    table([{ label: 'Event', key: 'event' }, { label: 'Status', render: (d) => statusBadge(d.status === 'sent' ? 'done' : d.status === 'failed' ? 'failed' : 'open', d.status) },
      { label: 'Tries', num: true, key: 'attempts' }, { label: 'Response', render: (d) => d.last_status_code || d.last_error || '—' },
      { label: 'When', render: (d) => dateTime(d.sent_at || d.created_at) },
      { label: '', render: (d) => (d.status === 'failed' ? actionButton('Send again', async () => { await post(`/webhooks/${w.id}/deliveries/${d.id}/resend`); toast('Queued again.'); reload(); }) : '') }], w.deliveries, { empty: 'Nothing sent yet.' })))
    : h('p', { class: 'muted' }, 'No webhooks yet.'));
  const hookList = h('div', { class: 'stack' }, hookCards(hooks.items));

  clear(content, pageHead('API and webhooks', 'Connect a shop, ERP or BI tool. The API is documented at /api/docs on this server.'),
    h('div', { class: 'stack' },
      card('API keys', h('div', { class: 'stack' }, h('p', { class: 'muted', style: { margin: 0 } }, 'Send the key as "Authorization: Bearer sl_…". A key acts with the permissions of its role.'),
        h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap', alignItems: 'flex-end' } }, field('Name', keyName), field('Role', keyRole), makeKey), newKey, keyList)),
      card('Webhooks', h('div', { class: 'stack' }, h('p', { class: 'muted', style: { margin: 0 } }, 'Stowline posts JSON to your URL when these happen, and retries failed deliveries with a growing wait.'),
        field('URL', url), h('div', { class: 'checks' }, evBoxes.map(([e, b]) => h('label', { class: 'check' }, b, ' ', h('span', { class: 'mono small' }, e)))),
        h('p', { class: 'muted small', style: { margin: 0 } }, 'Tick none to get every event.'), h('div', makeHook), secretBox, hookList))));
}

