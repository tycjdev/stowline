import { get, post } from '../api.js';
import { app, can, forget, go, locationOptions, locations, warehouses } from '../state.js';
import {
  ICONS, KIND_LABEL, alertBox, busy, card, clear, date, dateTime, debounce, field, h, kindBadge, modal, money, pageHead, pager, qty,
  select, statusBadge, svg, table, toast, todayISO,
} from '../ui.js';
import { refreshBadges } from '../main.js';

// ---------------------------------------------------------------- list

export async function list(_p, content, query = {}) {
  const state = { kind: query.kind || '', warehouse_id: '', q: '', date_from: '', date_to: '', page: 1 };
  const body = h('div');
  const whs = await warehouses();
  const kind = select([{ value: '', label: 'All types' }, ...['receipt', 'transfer', 'issue', 'adjustment', 'scrap'].map((k) => ({ value: k, label: KIND_LABEL[k] }))], state.kind);
  const wh = select([{ value: '', label: 'All warehouses' }, ...whs.map((w) => ({ value: w.id, label: w.code }))], '');
  const search = h('input', { type: 'search', placeholder: 'Number, partner, reference or note' });
  const from = h('input', { type: 'date', 'aria-label': 'From date' });
  const to = h('input', { type: 'date', 'aria-label': 'To date' });
  async function load() {
    const data = await get('/operations', state);
    clear(body, table([
      { label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number) },
      { label: 'Type', render: (r) => kindBadge(r.kind) },
      { label: 'Partner', render: (r) => r.partner || (r.reason_label ? h('span', { class: 'muted' }, r.reason_label) : '—') },
      { label: 'Reference', render: (r) => r.reference || '—' },
      { label: 'Lines', num: true, key: 'lines' },
      { label: 'Units', num: true, render: (r) => qty(r.units) },
      { label: 'By', render: (r) => r.by || '—' },
      { label: 'Done', render: (r) => dateTime(r.done_at), cls: 'nowrap' },
    ], data.items, { onRow: (r) => go(`operations/${r.id}`), empty: 'No operations match.' }), data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  const reload = () => { state.page = 1; load(); };
  kind.addEventListener('change', () => { state.kind = kind.value; reload(); });
  wh.addEventListener('change', () => { state.warehouse_id = wh.value; reload(); });
  search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
  from.addEventListener('change', () => { state.date_from = from.value; reload(); });
  to.addEventListener('change', () => { state.date_to = to.value; reload(); });
  const newBtns = [['receipt', 'stock.receive', 'Receive'], ['transfer', 'stock.move', 'Move'], ['issue', 'stock.issue', 'Issue'], ['adjustment', 'stock.adjust', 'Adjust']]
    .filter(([, perm]) => can(perm)).map(([k, , l]) => h('a', { class: 'btn', href: `#/operations/new/${k}` }, l));
  clear(content, pageHead('Stock operations', 'Receipts, moves, goods issues and adjustments. Each one is numbered per warehouse.', ...newBtns),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, kind, wh, from, to), body));
  await load();
}

// ---------------------------------------------------------------- detail

export async function detail({ id }, content) {
  const op = await get(`/operations/${id}`);
  const costs = can('costs.view');
  const total = op.moves.reduce((s, m) => s + (m.value || 0), 0);
  const landed = h('div');
  const facts = h('dl', { class: 'facts' },
    h('dt', 'Type'), h('dd', kindBadge(op.kind), op.status === 'in_transit' ? [' ', statusBadge('in_transit', 'In transit')] : null),
    h('dt', 'Warehouse'), h('dd', op.warehouse || '—'),
    op.partner ? [h('dt', op.kind === 'receipt' ? 'Supplier' : 'Customer'), h('dd', op.partner)] : null,
    op.reference ? [h('dt', 'Reference'), h('dd', op.reference)] : null,
    op.reason ? [h('dt', 'Reason'), h('dd', op.reason_label)] : null,
    h('dt', 'Done by'), h('dd', op.by || '—'),
    h('dt', 'Done at'), h('dd', dateTime(op.done_at)),
    op.note ? [h('dt', 'Note'), h('dd', op.note)] : null,
    costs && total ? [h('dt', 'Stock value change'), h('dd', money(total))] : null);
  clear(content,
    h('div', { class: 'crumbs no-print' }, h('a', { href: '#/operations' }, 'Operations'), ' / ', op.number),
    pageHead(op.number, `${KIND_LABEL[op.kind]} · ${app.settings.company_name}`, h('button', { onclick: () => window.print() }, 'Print')),
    h('div', { class: 'stack' }, card('Summary', facts),
      card(`Lines (${op.moves.length})`, table([
        { label: 'SKU', render: (m) => h('a', { class: 'sku', href: `#/products/${m.product_id}` }, m.sku) },
        { label: 'Product', key: 'product' },
        { label: 'Lot / serial', render: (m) => (m.lot ? h('span', { class: 'mono' }, m.lot, m.expiry ? h('span', { class: 'muted small' }, ` · exp ${date(m.expiry)}`) : null) : '—') },
        { label: 'From', render: (m) => h('span', { class: 'mono small' }, m.from) },
        { label: 'To', render: (m) => h('span', { class: 'mono small' }, m.to) },
        { label: 'Quantity', num: true, render: (m) => h('span', qty(m.qty, m.uom), m.packaging ? h('div', { class: 'muted small' }, `${qty(m.entered_qty)} × ${m.packaging}`) : null) },
        ...(costs ? [{ label: 'Unit cost', num: true, render: (m) => money(m.unit_cost) }, { label: 'Value', num: true, render: (m) => (m.value ? money(m.value) : '—') }] : []),
        { label: 'Note', render: (m) => m.note || '' },
      ], op.moves)),
      landed,
      h('p', { class: 'muted small' }, 'Posted operations cannot be edited. To correct one, make a new move or adjustment; both stay in the ledger.')));
  if (op.kind === 'receipt' && costs) loadLanded();
  async function loadLanded() {
    const rows = await get('/landed-costs', { operation_id: op.id });
    clear(landed, card('Landed costs', h('div', { class: 'stack' },
      rows.length ? table([
        { label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number) }, { label: 'What', key: 'description' },
        { label: 'Split by', key: 'split_by' }, { label: 'Amount', num: true, render: (r) => money(r.amount, null, r.currency) },
        { label: 'Added to stock', num: true, render: (r) => money(r.allocation.reduce((s, a) => s + a.to_stock, 0)) },
        { label: 'To cost of sales', num: true, render: (r) => money(r.allocation.reduce((s, a) => s + a.to_cost_of_sales, 0)) },
      ], rows) : h('p', { class: 'muted', style: { margin: 0 } }, 'Freight, duty or insurance paid for these goods can be added to their cost.'),
      can('bill.edit') ? h('div', h('button', { onclick: addLanded }, 'Add landed cost')) : null)));
  }
  function addLanded() {
    const desc = h('input', { placeholder: 'Sea freight, customs duty…' });
    const amount = h('input', { type: 'number', min: 0, step: 'any' });
    const cur = h('input', { value: app.settings.currency, maxlength: 3, style: { textTransform: 'uppercase' } });
    const split = select([{ value: 'value', label: 'By value' }, { value: 'qty', label: 'By quantity' }, { value: 'weight', label: 'By weight' }], 'value');
    const e2 = alertBox('bad'); e2.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Add');
    const m = modal('Add a landed cost', h('div', { class: 'stack' }, e2, field('What it is', desc), h('div', { class: 'form-grid' },
      field('Amount', amount), field('Currency', cur), field('Split over the lines', split)),
      h('p', { class: 'muted small', style: { margin: 0 } }, 'Goods still in stock get dearer. The share of goods already sold is shown as cost of sales.')), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      await post('/landed-costs', { operation_id: op.id, description: desc.value, amount: Number(amount.value), currency: cur.value.toUpperCase(), split_by: split.value });
      m.close(); toast('Landed cost added.'); loadLanded();
    }, e2));
  }
}

// ---------------------------------------------------------------- in transit between warehouses

export async function transit(_p, content) {
  const [rows, whs] = await Promise.all([get('/transit'), warehouses()]);
  const send = () => go('operations/new/transfer?transit=1');
  const receive = (op) => {
    const sel = h('select');
    locationOptions(op.dest_warehouse_id).then((groups) => { for (const g of groups) for (const o of g.options) sel.append(h('option', { value: o.value, selected: o.label.includes('(receiving)') }, o.label)); });
    const ok = h('button', { class: 'primary' }, 'Receive');
    const m = modal(`Receive ${op.number} in ${op.dest_warehouse}`, field('Put the goods in', sel), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => { const r = await post(`/transit/${op.id}/receive`, { location_id: Number(sel.value) }); m.close(); toast(`${r.number} posted.`); go(`operations/${r.id}`); }));
  };
  clear(content, pageHead('In transit', 'Stock sent between warehouses that the other side hasn\'t received yet. It stays in your stock value meanwhile.',
    can('stock.move') && whs.length > 1 ? h('button', { class: 'primary', onclick: send }, 'Send to another warehouse') : null),
  card(null, table([
    { label: 'Transfer', render: (o) => h('a', { class: 'mono', href: `#/operations/${o.id}` }, o.number) },
    { label: 'From', key: 'warehouse' }, { label: 'To', key: 'dest_warehouse' },
    { label: 'Lines', num: true, render: (o) => o.moves.length }, { label: 'Units', num: true, render: (o) => qty(o.moves.reduce((s, m) => s + m.qty, 0)) },
    { label: 'Sent', render: (o) => dateTime(o.done_at) },
    { label: '', render: (o) => (can('stock.receive') ? h('button', { class: 'small primary', onclick: () => receive(o) }, 'Receive') : '') },
  ], rows, { empty: 'Nothing is in transit.' })));
}

// ---------------------------------------------------------------- shared form pieces

export function productPicker(onPick, placeholder = 'Type SKU or name…') {
  const input = h('input', { placeholder, autocomplete: 'off', role: 'combobox', 'aria-expanded': 'false' });
  const menu = h('div', { class: 'menu', hidden: true, role: 'listbox' });
  const wrap = h('div', { class: 'picker' }, input, menu);
  let items = [], on = -1;
  const show = () => {
    clear(menu, items.length ? items.map((p, i) => h('div', { class: i === on ? 'on' : '', role: 'option', onmousedown: (e) => { e.preventDefault(); pick(p); } },
      h('span', { class: 'sku' }, p.sku), h('span', p.name), h('span', { class: 'muted small', style: { marginLeft: 'auto' } }, qty(p.on_hand, p.uom.symbol))))
      : h('div', { class: 'muted' }, 'No products match'));
    menu.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  };
  const hide = () => { menu.hidden = true; input.setAttribute('aria-expanded', 'false'); };
  const pick = (p) => { input.value = `${p.sku} · ${p.name}`; hide(); onPick(p); };
  const search = debounce(async () => {
    if (!input.value.trim()) { hide(); return; }
    items = (await get('/products', { q: input.value.trim(), per_page: 8 })).items;
    on = items.length ? 0 : -1;
    show();
  }, 180);
  input.addEventListener('input', search);
  input.addEventListener('keydown', (e) => {
    if (menu.hidden) return;
    if (e.key === 'ArrowDown') { on = Math.min(items.length - 1, on + 1); show(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { on = Math.max(0, on - 1); show(); e.preventDefault(); }
    if (e.key === 'Enter' && items[on]) { pick(items[on]); e.preventDefault(); }
    if (e.key === 'Escape') hide();
  });
  input.addEventListener('blur', () => setTimeout(hide, 120));
  wrap.setLabel = (p) => { input.value = p ? `${p.sku} · ${p.name}` : ''; };
  wrap.focus = () => input.focus();
  return wrap;
}

function unitSelect(p, value) {
  return select([{ value: '', label: p.uom.symbol }, ...p.packagings.map((k) => ({ value: k.id, label: `${k.name} (${qty(k.qty)})` }))], value ?? '');
}

function scanBar(onScan) {
  const input = h('input', { placeholder: 'Scan a barcode here (GS1 labels fill in lot, expiry and quantity), or type and press Enter', 'aria-label': 'Scan' });
  const msg = h('span', { class: 'small muted' });
  input.addEventListener('keydown', async (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const code = input.value;
    if (!code.trim()) return;
    input.value = '';
    try {
      const r = await get('/scan', { code });
      msg.textContent = await onScan(r) || '';
    } catch (err) { msg.textContent = err.message; }
  });
  const bar = h('div', { class: 'scanbar no-print' }, svg(ICONS.scan), input, msg);
  bar.focus = () => input.focus();
  return bar;
}

async function fullProduct(id) { return get(`/products/${id}`); }

async function lotOptionsAt(productId, locationId) {
  if (!productId || !locationId) return [];
  const rows = (await get('/stock', { product_id: productId, location_id: locationId })).items;
  return rows.filter((r) => r.lot_id).map((r) => ({ value: r.lot_id, label: `${r.lot}${r.expiry ? ` · exp ${date(r.expiry)}` : ''} · ${qty(r.available)} avail.` }));
}

// ---------------------------------------------------------------- the four forms

const TITLES = {
  receipt: ['Receive goods', 'Book goods arriving from a supplier into a warehouse. Each line becomes a ledger move from Suppliers into the location.'],
  transfer: ['Move stock', 'Move stock between locations, for example put-away from the receiving dock into bins, or between warehouses.'],
  issue: ['Goods issue', 'Send goods out to a customer, or scrap them. Lots are picked first-expiring-first unless you choose one.'],
  adjustment: ['Adjust or count', 'Set the counted quantity of a location, or add or remove stock with a reason. Every change is kept in the ledger and audit log.'],
};
const PERM = { receipt: 'stock.receive', transfer: 'stock.move', issue: 'stock.issue', adjustment: 'stock.adjust' };

export async function form({ kind }, content, query = {}) {
  if (!TITLES[kind]) { clear(content, alertBox('bad', 'Unknown operation type.')); return; }
  if (!can(PERM[kind])) { clear(content, alertBox('bad', "Your role can't do this. Ask an admin if you need it.")); return; }
  const whs = await warehouses();
  if (!whs.length) { clear(content, pageHead(TITLES[kind][0]), alertBox('warn', 'Create a warehouse first. ', h('a', { href: '#/warehouses' }, 'Go to warehouses'))); return; }
  const costs = can('costs.view');
  const lines = [];
  const tbody = h('tbody');
  const err = alertBox('bad'); err.hidden = true;
  const header = {};
  const hdr = h('div', { class: 'form-grid' });

  // ---- header fields
  const lastWh = localStorage.getItem('stowline.warehouse');
  const whSel = select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })),
    query.warehouse_id || (whs.some((w) => String(w.id) === lastWh) ? lastWh : whs[0].id));
  whSel.addEventListener('change', () => localStorage.setItem('stowline.warehouse', whSel.value));
  if (kind === 'receipt' || kind === 'issue') {
    header.warehouse = whSel;
    hdr.append(field('Warehouse', whSel));
  }
  if (kind === 'receipt') {
    header.location = h('select');
    header.partner = h('input', { placeholder: 'Supplier name' });
    header.reference = h('input', { placeholder: 'Delivery note, invoice or ASN number' });
    hdr.append(field('Receive into', header.location), field('Supplier', header.partner), field('Reference', header.reference));
  }
  if (kind === 'issue') {
    header.kind = select([{ value: 'issue', label: 'Goods issue (customer or use)' }, ...(can('stock.adjust') ? [{ value: 'scrap', label: 'Scrap (write off)' }] : [])], 'issue');
    header.partner = h('input', { placeholder: 'Customer name' });
    header.reference = h('input', { placeholder: 'Sales invoice, DR or order number' });
    hdr.append(field('Type', header.kind), field('Customer', header.partner), field('Reference', header.reference));
  }
  if (kind === 'transfer') {
    header.from = h('select');
    header.to = h('select');
    header.reference = h('input', { placeholder: 'Optional' });
    header.via = h('input', { type: 'checkbox', checked: query.transit === '1' });
    header.destWh = select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), whs[1]?.id ?? whs[0].id);
    const toWrap = h('div', field('To location', header.to));
    const whWrap = h('div', { hidden: true }, field('To warehouse', header.destWh, 'it waits in In transit until received'));
    const syncVia = () => { toWrap.hidden = header.via.checked; whWrap.hidden = !header.via.checked; };
    header.via.addEventListener('change', syncVia);
    hdr.append(field('From location', header.from), toWrap, whWrap, field('Reference', header.reference),
      whs.length > 1 ? h('div', { style: { alignSelf: 'end', paddingBottom: '8px' } }, h('label', { class: 'check' }, header.via, 'Send to another warehouse via In transit')) : null);
    setTimeout(syncVia, 0);
  }
  if (kind === 'adjustment') {
    header.location = h('select');
    header.reason = select([['count', 'Count correction'], ['damaged', 'Damaged (to scrap)'], ['expired', 'Expired (to scrap)'], ['lost', 'Lost or stolen'],
      ['found', 'Found'], ['sample', 'Sample / internal use'], ['other', 'Other (say what in the note)']].map(([value, label]) => ({ value, label })), 'count');
    header.mode = 'set';
    const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'How to enter quantities' });
    const b1 = h('button', { type: 'button', class: 'on' }, 'Set counted qty');
    const b2 = h('button', { type: 'button' }, 'Add / remove');
    b1.onclick = () => { header.mode = 'set'; b1.classList.add('on'); b2.classList.remove('on'); renderLines(); };
    b2.onclick = () => { header.mode = 'delta'; b2.classList.add('on'); b1.classList.remove('on'); renderLines(); };
    seg.append(b1, b2);
    hdr.append(field('Location', header.location), field('Reason', header.reason), field('Enter quantities as', seg));
  }
  header.note = h('textarea', { rows: 2, placeholder: 'Optional' });
  hdr.append(h('div', { class: 'wide' }, field('Note', header.note)));

  async function fillLocations() {
    const all = await locationOptions();
    const fill = (sel, groups, preferRole) => {
      const keep = sel.value;
      clear(sel);
      for (const g of groups) {
        const og = h('optgroup', { label: g.group });
        for (const o of g.options) og.append(h('option', { value: o.value }, o.label));
        sel.append(og);
      }
      if (keep && sel.querySelector(`option[value="${keep}"]`)) sel.value = keep;
      else if (preferRole) {
        const opt = [...sel.options].find((o) => o.textContent.includes(`(${preferRole})`));
        if (opt) sel.value = opt.value;
      }
    };
    if (kind === 'receipt') fill(header.location, await locationOptions(whSel.value), 'receiving');
    if (kind === 'transfer') { fill(header.from, all, 'receiving'); fill(header.to, all); if (header.to.value === header.from.value && header.to.options.length > 1) header.to.selectedIndex = 1; }
    if (kind === 'adjustment') fill(header.location, all, null);
  }
  whSel.addEventListener('change', async () => { await fillLocations(); renderLines(); });
  await fillLocations();
  if (query.location_id && header.location) header.location.value = query.location_id;
  header.from?.addEventListener('change', () => renderLines());
  header.location?.addEventListener('change', () => renderLines());

  // ---- lines
  const blank = () => ({ product: null, qty: '', packaging_id: '', unit_cost: '', lot_code: '', expiry_date: '', serials: '', lot_id: '', from_location_id: '', new_lot: false });
  function addLine(line = blank()) { lines.push(line); renderLines(); return line; }

  const heads = {
    receipt: ['Product', 'Unit', 'Quantity', ...(costs ? ['Cost per unit'] : []), 'Lot / serial numbers', 'Expiry', ''],
    transfer: ['Product', 'Lot', 'Unit', 'Quantity', 'Available here', ''],
    issue: ['Product', 'From location', 'Lot', 'Unit', 'Quantity', ''],
    adjustment: ['Product', 'Lot', 'Now in location', 'Counted', ''],
  };
  const thead = h('thead', h('tr'));
  function renderHead() {
    const hs = [...heads[kind]];
    if (kind === 'adjustment') hs[3] = header.mode === 'set' ? 'Counted quantity' : 'Change (+/−)';
    if (kind === 'adjustment' && costs) hs.splice(4, 0, 'Cost if adding');
    clear(thead.firstChild, hs.map((x) => h('th', x)));
  }

  function renderLines() {
    renderHead();
    clear(tbody);
    lines.forEach((ln, i) => tbody.append(lineRow(ln, i)));
    const lastTr = tbody.lastElementChild;
    if (lastTr && !lines.at(-1).product) setTimeout(() => lastTr.querySelector('.picker input')?.focus(), 0);
  }

  function lineRow(ln, i) {
    const picker = productPicker(async (p) => {
      ln.product = await fullProduct(p.id);
      ln.lot_id = ''; ln.packaging_id = '';
      if (kind === 'receipt' && costs && ln.unit_cost === '') ln.unit_cost = ln.product.standard_cost ?? (ln.product.avg_cost || '');
      if (i === lines.length - 1) addLine(); else renderLines();
    });
    picker.setLabel(ln.product);
    const remove = h('button', { type: 'button', class: 'ghost del', title: 'Remove line', onclick: () => { lines.splice(i, 1); if (!lines.length) lines.push(blank()); renderLines(); } }, '✕');
    const p = ln.product;
    if (!p) {
      const tds = heads[kind].length + (kind === 'adjustment' && costs ? 1 : 0);
      return h('tr', h('td', { style: { minWidth: '280px' } }, picker), h('td', { colspan: tds - 2, class: 'muted small' }, 'Pick a product, or scan one above.'), h('td', remove));
    }
    const bind = (el, key, conv = (v) => v) => { el.value = ln[key] ?? ''; el.addEventListener('input', () => { ln[key] = conv(el.value); }); el.addEventListener('change', () => { ln[key] = conv(el.value); }); return el; };
    const qtyIn = bind(h('input', { type: 'number', min: 0, step: 'any', style: { width: '110px' }, 'aria-label': 'Quantity' }), 'qty');
    const unit = bind(unitSelect(p, ln.packaging_id), 'packaging_id');
    const cells = [h('td', { style: { minWidth: '280px' } }, picker, h('div', { class: 'muted small' }, p.tracking !== 'none' ? (p.tracking === 'serial' ? 'Serial numbers' : 'Lot tracked') + (p.track_expiry ? ', with expiry' : '') : `${qty(p.on_hand, p.uom.symbol)} on hand`))];

    if (kind === 'receipt') {
      cells.push(h('td', unit), h('td', qtyIn));
      if (costs) cells.push(h('td', bind(h('input', { type: 'number', min: 0, step: 'any', style: { width: '120px' }, 'aria-label': 'Cost per unit' }), 'unit_cost')));
      if (p.tracking === 'serial') {
        const ta = bind(h('textarea', { rows: 2, placeholder: 'One serial number per line', class: 'mono', 'aria-label': 'Serial numbers' }), 'serials');
        ta.addEventListener('input', () => { const n = ta.value.split('\n').filter((s) => s.trim()).length; ln.qty = String(n); qtyIn.value = n; });
        cells.push(h('td', ta));
        qtyIn.disabled = true; unit.disabled = true;
      } else if (p.tracking === 'lot') cells.push(h('td', bind(h('input', { class: 'mono', placeholder: 'Lot number', 'aria-label': 'Lot number' }), 'lot_code')));
      else cells.push(h('td', h('span', { class: 'muted' }, '—')));
      cells.push(h('td', p.track_expiry ? bind(h('input', { type: 'date', min: todayISO(-3650), 'aria-label': 'Expiry date' }), 'expiry_date') : h('span', { class: 'muted' }, '—')));
    }

    if (kind === 'transfer' || kind === 'issue') {
      const fromId = kind === 'transfer' ? header.from.value : ln.from_location_id;
      if (kind === 'issue') {
        const fromSel = select([{ value: '', label: 'Any (first expiring first)' }], '');
        locations(whSel.value).then((locs) => {
          for (const l of locs) fromSel.append(h('option', { value: l.id, selected: String(l.id) === String(ln.from_location_id) }, l.full_code));
        });
        fromSel.addEventListener('change', () => { ln.from_location_id = fromSel.value; ln.lot_id = ''; renderLines(); });
        cells.push(h('td', fromSel));
      }
      const lotCell = h('td');
      if (p.tracking !== 'none') {
        const lotSel = select([{ value: '', label: 'First expiring (FEFO)' }], '');
        const loader = kind === 'issue' && !fromId
          ? get('/lots', { product_id: p.id }).then((ls) => ls.map((l) => ({ value: l.id, label: `${l.code}${l.expiry ? ` · exp ${date(l.expiry)}` : ''} · ${qty(l.qty)}` })))
          : lotOptionsAt(p.id, fromId);
        loader.then((opts) => { for (const o of opts) lotSel.append(h('option', { value: o.value, selected: String(o.value) === String(ln.lot_id) }, o.label)); });
        lotSel.addEventListener('change', () => { ln.lot_id = lotSel.value; });
        lotCell.append(lotSel);
      } else lotCell.append(h('span', { class: 'muted' }, '—'));
      if (kind === 'transfer') {
        const avail = h('td', { class: 'num muted' }, '…');
        get('/stock', { product_id: p.id, location_id: fromId }).then((r) => { avail.textContent = qty(r.items.reduce((s, x) => s + x.available, 0), p.uom.symbol); });
        cells.push(lotCell, h('td', unit), h('td', qtyIn), avail);
      } else cells.push(lotCell, h('td', unit), h('td', qtyIn));
    }

    if (kind === 'adjustment') {
      const locId = header.location.value;
      const now = h('td', { class: 'num muted' }, '…');
      const lotCell = h('td');
      const refreshNow = async () => {
        const rows = (await get('/stock', { product_id: p.id, location_id: locId })).items;
        const here = p.tracking === 'none' ? rows : rows.filter((r) => String(r.lot_id) === String(ln.lot_id));
        now.textContent = p.tracking !== 'none' && !ln.lot_id ? '—' : qty(here.reduce((s, x) => s + x.qty, 0), p.uom.symbol);
      };
      if (p.tracking !== 'none') {
        const lotSel = select([{ value: '', label: 'Pick a lot…' }], '');
        lotOptionsAt(p.id, locId).then((opts) => {
          for (const o of opts) lotSel.append(h('option', { value: o.value, selected: String(o.value) === String(ln.lot_id) }, o.label));
          lotSel.append(h('option', { value: 'new', selected: ln.new_lot }, '+ Another lot (type it)'));
        });
        const newCode = bind(h('input', { class: 'mono', placeholder: 'Lot number', hidden: !ln.new_lot }), 'lot_code');
        const newExp = p.track_expiry ? bind(h('input', { type: 'date', hidden: !ln.new_lot, 'aria-label': 'Expiry date' }), 'expiry_date') : null;
        lotSel.addEventListener('change', () => {
          ln.new_lot = lotSel.value === 'new';
          ln.lot_id = ln.new_lot ? '' : lotSel.value;
          newCode.hidden = !ln.new_lot; if (newExp) newExp.hidden = !ln.new_lot;
          refreshNow();
        });
        lotCell.append(lotSel, newCode, newExp);
      } else lotCell.append(h('span', { class: 'muted' }, '—'));
      refreshNow();
      qtyIn.min = header.mode === 'set' ? 0 : null;
      if (header.mode === 'delta') qtyIn.removeAttribute('min');
      cells.push(lotCell, now, h('td', qtyIn));
      if (costs) cells.push(h('td', bind(h('input', { type: 'number', min: 0, step: 'any', style: { width: '110px' }, placeholder: 'avg', 'aria-label': 'Cost' }), 'unit_cost')));
    }
    cells.push(h('td', remove));
    return h('tr', cells);
  }

  // ---- scanning
  const scan = scanBar(async (r) => {
    if (r.location) {
      const target = kind === 'transfer' ? (lines.some((l) => l.product) ? header.to : header.from) : header.location;
      if (!target) return 'Locations are picked per line here.';
      if (![...target.options].some((o) => o.value === String(r.location.id))) return `${r.location.full_code} is not in this list.`;
      target.value = r.location.id;
      target.dispatchEvent(new Event('change'));
      return `Location set to ${r.location.full_code}.`;
    }
    if (!r.product) return r.lots.length > 1 ? 'That lot number exists for several products. Pick the product first.' : `Nothing matches ${r.code}.`;
    const p = await fullProduct(r.product.id);
    const count = r.qty || 1;
    const lotCode = r.lot?.code || '';
    let ln = lines.find((l) => l.product?.id === p.id && (l.lot_code || '') === lotCode && String(l.packaging_id || '') === String(r.packaging?.id || '') && p.tracking !== 'serial');
    if (ln) ln.qty = String(Number(ln.qty || 0) + count);
    else {
      ln = lines.find((l) => !l.product) || addLine();
      Object.assign(ln, { product: p, qty: String(count), packaging_id: r.packaging?.id || '', lot_code: lotCode, expiry_date: r.lot?.expiry || '' });
      if (kind === 'receipt' && p.tracking === 'serial' && lotCode) { ln.serials = lotCode; ln.qty = '1'; }
      if (kind !== 'receipt' && r.lot?.id) ln.lot_id = r.lot.id;
      if (kind === 'receipt' && costs) ln.unit_cost = p.standard_cost ?? (p.avg_cost || '');
      if (!lines.some((l) => !l.product)) lines.push(blank());
    }
    renderLines();
    return `${p.sku}${lotCode ? ` lot ${lotCode}` : ''}${r.packaging ? ` · ${r.packaging.name}` : ''} +${count}`;
  });

  // ---- submit
  const submit = h('button', { class: 'primary', type: 'submit' }, { receipt: 'Receive goods', transfer: 'Move stock', issue: 'Post goods issue', adjustment: 'Post adjustment' }[kind]);
  const preview = kind === 'issue' ? h('button', { type: 'button' }, 'Preview picks') : null;
  const plan = h('div');
  const formEl = h('form', { class: 'stack' }, err, card('Details', hdr),
    card('Lines', h('div', { class: 'stack' }, scan, h('div', { class: 'table-wrap' }, h('table', { class: 't lines' }, thead, tbody)),
      h('div', h('button', { type: 'button', class: 'small', onclick: () => addLine() }, '+ Add line')))),
    plan, h('div', { class: 'actions' }, h('a', { class: 'btn', href: '#/operations' }, 'Cancel'), preview, submit));

  const filled = () => lines.filter((l) => l.product);
  const need = (cond, msg) => { if (!cond) throw new Error(msg); };
  function payload() {
    const ls = filled();
    need(ls.length, 'Add at least one line.');
    const num = (v) => (v === '' || v === null || v === undefined ? null : Number(v));
    ls.forEach((l, i) => need(l.qty !== '' && l.qty !== null || kind === 'adjustment' && l.qty === 0, `Line ${i + 1} (${l.product.sku}): enter a quantity.`));
    if (kind === 'receipt') {
      return { warehouse_id: Number(whSel.value), location_id: Number(header.location.value), partner: header.partner.value, reference: header.reference.value,
        note: header.note.value, lines: ls.map((l) => ({ product_id: l.product.id, qty: num(l.qty), packaging_id: num(l.packaging_id),
          unit_cost: costs ? num(l.unit_cost) : null, lot_code: l.lot_code || null, expiry_date: l.expiry_date || null,
          serials: l.product.tracking === 'serial' ? l.serials.split('\n').map((s) => s.trim()).filter(Boolean) : null })) };
    }
    if (kind === 'transfer' && header.via.checked) {
      return { transit: true, dest_warehouse_id: Number(header.destWh.value), reference: header.reference.value, note: header.note.value,
        lines: ls.map((l) => ({ product_id: l.product.id, qty: num(l.qty) * (l.packaging_id ? l.product.packagings.find((k) => String(k.id) === String(l.packaging_id)).qty : 1),
          lot_id: num(l.lot_id), from_location_id: Number(header.from.value) })) };
    }
    if (kind === 'transfer') {
      need(header.from.value !== header.to.value, 'Pick a different location to move to.');
      return { reference: header.reference.value, note: header.note.value, lines: ls.map((l) => ({ product_id: l.product.id, qty: num(l.qty),
        packaging_id: num(l.packaging_id), lot_id: num(l.lot_id), from_location_id: Number(header.from.value), to_location_id: Number(header.to.value) })) };
    }
    if (kind === 'issue') {
      return { warehouse_id: Number(whSel.value), kind: header.kind.value, partner: header.partner.value, reference: header.reference.value,
        note: header.note.value, lines: ls.map((l) => ({ product_id: l.product.id, qty: num(l.qty), packaging_id: num(l.packaging_id),
          lot_id: num(l.lot_id), from_location_id: num(l.from_location_id) })) };
    }
    ls.forEach((l, i) => need(l.product.tracking === 'none' || l.lot_id || (l.new_lot && l.lot_code), `Line ${i + 1} (${l.product.sku}): pick or type a lot.`));
    return { location_id: Number(header.location.value), reason: header.reason.value, note: header.note.value,
      lines: ls.map((l) => ({ product_id: l.product.id, lot_id: num(l.lot_id), lot_code: l.new_lot ? l.lot_code : null, expiry_date: l.new_lot ? l.expiry_date || null : null,
        [header.mode === 'set' ? 'new_qty' : 'delta']: num(l.qty), unit_cost: costs ? num(l.unit_cost) : null })) };
  }

  preview?.addEventListener('click', () => busy(preview, async () => {
    const body = payload();
    const out = [];
    for (const l of body.lines) {
      const ln = filled().find((x) => x.product.id === l.product_id);
      const mult = l.packaging_id ? ln.product.packagings.find((k) => k.id === l.packaging_id).qty : 1;
      const rows = await get('/allocate', { product_id: l.product_id, qty: l.qty * mult, warehouse_id: body.warehouse_id, location_id: l.from_location_id });
      out.push(...rows.map((r) => ({ ...r, sku: ln.product.sku, uom: ln.product.uom.symbol })));
    }
    clear(plan, card('Pick list (first expiring, first out)', table([
      { label: 'SKU', render: (r) => h('span', { class: 'sku' }, r.sku) }, { label: 'Take from', render: (r) => h('span', { class: 'mono' }, r.location) },
      { label: 'Lot', render: (r) => r.lot || '—' }, { label: 'Expiry', render: (r) => date(r.expiry) }, { label: 'Quantity', num: true, render: (r) => qty(r.qty, r.uom) },
    ], out)));
  }, err));

  formEl.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(submit, async () => {
      const body = payload();
      const op = body.transit ? await post('/transit', body) : await post(`/operations/${kind}`, body);
      forget('locations:all');
      toast(`${op.number} posted: ${op.moves.length} ledger line${op.moves.length === 1 ? '' : 's'}.`);
      refreshBadges();
      go(`operations/${op.id}`);
    }, err);
  });
  // keep Enter in a line from submitting the whole form
  formEl.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') e.preventDefault(); });

  if (query.product_id) {
    const p = await fullProduct(query.product_id);
    addLine({ ...blank(), product: p, unit_cost: costs ? (p.standard_cost ?? (p.avg_cost || '')) : '' });
  }
  addLine();
  clear(content, pageHead(...TITLES[kind]), formEl);
  scan.focus();
}
