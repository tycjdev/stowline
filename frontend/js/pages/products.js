import { get, patch, post, del } from '../api.js';
import { can, categories, forget, go, taxes, uoms, warehouses } from '../state.js';
import {
  TRACKING_LABEL, alertBox, busy, card, clear, confirmBox, date, dateTime, debounce, expiryBadge, field, h, kindBadge,
  modal, money, pageHead, pager, qty, select, table, toast,
} from '../ui.js';

// ---------------------------------------------------------------- list

export async function list(_p, content, query = {}) {
  const cats = await categories();
  const state = { q: query.q || '', category_id: query.category_id || '', status: 'active', tracking: '', low: query.low || '', page: 1 };
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Search SKU, name, GTIN or barcode', value: state.q });
  const cat = select([{ value: '', label: 'All categories' }, ...cats.map((c) => ({ value: c.id, label: `${c.name} (${c.products})` }))], state.category_id);
  const status = select([{ value: 'active', label: 'Active' }, { value: 'archived', label: 'Archived' }, { value: 'all', label: 'Active and archived' }], 'active');
  const tracking = select([{ value: '', label: 'Any tracking' }, ...Object.entries(TRACKING_LABEL).map(([v, l]) => ({ value: v, label: l }))], '');
  const low = h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!state.low }), 'Only low stock');

  async function load() {
    const data = await get('/products', { ...state, low: state.low ? 'true' : '' });
    const costs = can('costs.view');
    const t = table([
      { label: 'SKU', render: (r) => h('span', { class: 'sku' }, r.sku) },
      { label: 'Product', render: (r) => h('div', r.name, r.is_active ? null : h('span', { class: 'badge' }, ' Archived')) },
      { label: 'Category', render: (r) => r.category || '—' },
      { label: 'Tracking', render: (r) => (r.tracking === 'none' ? h('span', { class: 'muted' }, '—') : h('span', { class: 'badge info' }, r.tracking === 'lot' ? (r.track_expiry ? 'Lot + expiry' : 'Lot') : 'Serial')) },
      { label: 'On hand', num: true, render: (r) => h('span', qty(r.on_hand, r.uom.symbol), r.low ? h('span', { class: 'badge ' + (r.on_hand <= 0 ? 'bad' : 'warn'), style: { marginLeft: '6px' } }, r.on_hand <= 0 ? 'Out' : 'Low') : null) },
      ...(costs ? [{ label: 'Avg cost', num: true, render: (r) => money(r.avg_cost) }, { label: 'Value', num: true, render: (r) => money(r.value) }] : []),
    ], data.items, { onRow: (r) => go(`products/${r.id}`), empty: state.q ? `No products match “${state.q}”.` : 'No products yet.' });
    clear(body, t, data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  const reload = () => { state.page = 1; load(); };
  search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
  cat.addEventListener('change', () => { state.category_id = cat.value; reload(); });
  status.addEventListener('change', () => { state.status = status.value; reload(); });
  tracking.addEventListener('change', () => { state.tracking = tracking.value; reload(); });
  low.querySelector('input').addEventListener('change', (e) => { state.low = e.target.checked; reload(); });

  clear(content,
    pageHead('Products', 'Every item you stock, with its units, barcodes and tracking rules.',
      can('catalog.edit') ? h('a', { class: 'btn primary', href: '#/products/new' }, 'New product') : null),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, cat, status, tracking, low), body));
  await load();
}

// ---------------------------------------------------------------- detail

export async function detail({ id }, content) {
  const [p, stockRows] = await Promise.all([get(`/products/${id}`), get('/stock', { product_id: id })]);
  const costs = can('costs.view');
  const u = p.uom.symbol;
  const facts = h('dl', { class: 'facts' },
    h('dt', 'SKU'), h('dd', h('span', { class: 'mono' }, p.sku)),
    h('dt', 'Category'), h('dd', p.category || '—'),
    h('dt', 'Base unit'), h('dd', `${p.uom.name} (${u})`),
    h('dt', 'Packagings'), h('dd', p.packagings.length ? p.packagings.map((k) => h('div', `${k.name} = ${qty(k.qty, u)}`, k.gtin ? h('span', { class: 'muted mono small' }, ` · GTIN ${k.gtin}`) : null)) : '—'),
    h('dt', 'GTIN'), h('dd', p.gtin ? h('span', { class: 'mono' }, p.gtin) : '—'),
    h('dt', 'Other barcode'), h('dd', p.barcode ? h('span', { class: 'mono' }, p.barcode) : '—'),
    h('dt', 'Tracking'), h('dd', TRACKING_LABEL[p.tracking], p.track_expiry ? ', with expiry dates' : '', p.shelf_life_days ? ` (shelf life ${p.shelf_life_days} days)` : ''),
    h('dt', 'Costing'), h('dd', p.costing_method === 'fifo' ? 'FIFO (first in, first out)' : 'Weighted average'),
    ...(costs ? [h('dt', 'Average cost'), h('dd', money(p.avg_cost)), h('dt', 'Standard cost'), h('dd', money(p.standard_cost))] : []),
    h('dt', 'Sale price'), h('dd', money(p.sale_price)),
    h('dt', 'Reorder point'), h('dd', p.reorder_point != null ? `${qty(p.reorder_point, u)} company-wide${p.reorder_qty ? `, order ${qty(p.reorder_qty, u)}` : ''}` : '—'),
    h('dt', 'Warehouse min / max'), h('dd', p.reorder_rules.length ? p.reorder_rules.map((r) => h('div', `${r.warehouse}: ${qty(r.min_qty)} – ${qty(r.max_qty, u)}`)) : '—'),
    h('dt', 'Weight / size'), h('dd', [p.weight_kg != null ? `${qty(p.weight_kg)} kg` : null, p.length_cm ? `${qty(p.length_cm)} × ${qty(p.width_cm)} × ${qty(p.height_cm)} cm` : null].filter(Boolean).join(' · ') || '—'),
    h('dt', 'HS code / origin'), h('dd', [p.hs_code, p.country_of_origin].filter(Boolean).join(' · ') || '—'),
  );

  const byWh = h('div', { class: 'grid k3' },
    h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'On hand, all warehouses'), h('div', { class: 'value' }, qty(p.on_hand, u)),
      costs ? h('div', { class: 'note' }, `Value ${money(p.value)}`) : null),
    ...p.by_warehouse.map((w) => h('div', { class: 'card kpi' }, h('div', { class: 'label' }, `${w.code} · ${w.name}`), h('div', { class: 'value' }, qty(w.qty, u)),
      w.reserved ? h('div', { class: 'note' }, `${qty(w.reserved)} reserved`) : null)));

  const where = table([
    { label: 'Location', render: (r) => h('span', { class: 'mono' }, r.location) },
    { label: p.tracking === 'serial' ? 'Serial' : 'Lot', render: (r) => r.lot ? h('span', { class: 'mono' }, r.lot) : '—' },
    { label: 'Expiry', render: (r) => r.expiry ? h('span', date(r.expiry), ' ', expiryBadge(r.days_left)) : '—' },
    { label: 'Received', render: (r) => date(r.in_date) },
    { label: 'Quantity', num: true, render: (r) => qty(r.qty, u) },
  ], stockRows.items, { empty: 'None in stock.' });

  const cardBody = h('div', { class: 'loading' }, 'Loading history…');
  const whSel = select([{ value: '', label: 'All warehouses' }, ...(await warehouses()).map((w) => ({ value: w.id, label: w.code }))], '');
  async function loadCard() {
    const c = await get(`/products/${id}/card`, { warehouse_id: whSel.value });
    clear(cardBody, table([
      { label: 'Date', render: (r) => dateTime(r.at), cls: 'nowrap' },
      { label: 'Operation', render: (r) => h('a', { href: `#/operations/${r.operation_id}`, class: 'mono' }, r.operation) },
      { label: 'Type', render: (r) => kindBadge(r.kind) },
      { label: 'From → to', render: (r) => h('span', { class: 'small' }, `${r.from} → ${r.to}`) },
      { label: 'Lot', render: (r) => r.lot || '—' },
      { label: 'In / out', num: true, render: (r) => (r.change > 0 ? `+${qty(r.change)}` : r.change < 0 ? qty(r.change) : '±0'), cls: (r) => (r.change > 0 ? 'plus' : r.change < 0 ? 'minus' : '') },
      { label: 'Balance', num: true, render: (r) => qty(r.balance) },
      ...(costs ? [{ label: 'Unit cost', num: true, render: (r) => money(r.unit_cost, 2) }] : []),
    ], c.moves, { empty: 'No stock moves yet.' }));
  }
  whSel.addEventListener('change', loadCard);

  clear(content,
    h('div', { class: 'crumbs' }, h('a', { href: '#/products' }, 'Products'), ' / ', p.sku),
    pageHead(p.name, h('span', h('span', { class: 'mono' }, p.sku), p.is_active ? '' : ' · archived'),
      h('a', { class: 'btn', href: `#/ledger?product_id=${p.id}` }, 'Ledger'),
      h('a', { class: 'btn', href: `/api/documents/product-labels.pdf?product_ids=${p.id}&copies=24`, target: '_blank', rel: 'noopener' }, 'Labels'),
      can('stock.receive') ? h('a', { class: 'btn', href: `#/operations/new/receipt?product_id=${p.id}` }, 'Receive') : null,
      can('catalog.edit') ? h('a', { class: 'btn primary', href: `#/products/${p.id}/edit` }, 'Edit') : null),
    h('div', { class: 'stack' }, byWh,
      h('div', { class: 'grid k2' }, card('Details', facts), card('Where it is', where)),
      card('Stock card', cardBody, whSel)));
  await loadCard();
}

// ---------------------------------------------------------------- edit / create

export async function edit({ id }, content) {
  if (!can('catalog.edit')) { clear(content, alertBox('bad', "Your role can't change products.")); return; }
  const [units, cats, whs, p, taxList] = await Promise.all([uoms(), categories(), warehouses(), id ? get(`/products/${id}`) : null, taxes()]);
  const v = p || { tracking: 'none', track_expiry: false, costing_method: null, packagings: [], reorder_rules: [], uom: units.find((x) => x.code === 'H87') };
  const locked = !!p?.has_moves;
  const inp = (name, attrs = {}) => h('input', { name, value: v[name] ?? '', ...attrs });
  const f = {
    sku: inp('sku', { class: 'mono', required: true, maxlength: 40 }),
    name: inp('name', { required: true, maxlength: 200 }),
    description: h('textarea', { name: 'description', value: v.description || '' }),
    category_id: select([{ value: '', label: 'No category' }, ...cats.map((c) => ({ value: c.id, label: c.name }))], v.category_id ?? ''),
    uom_id: select(units.map((x) => ({ value: x.id, label: `${x.name} (${x.symbol})` })), v.uom?.id, { disabled: locked }),
    gtin: inp('gtin', { class: 'mono', inputmode: 'numeric', maxlength: 14, placeholder: '8, 12, 13 or 14 digits' }),
    barcode: inp('barcode', { class: 'mono' }),
    tracking: select(Object.entries(TRACKING_LABEL).map(([value, label]) => ({ value, label })), v.tracking, { disabled: locked }),
    track_expiry: h('input', { type: 'checkbox', checked: v.track_expiry }),
    shelf_life_days: inp('shelf_life_days', { type: 'number', min: 1, step: 1 }),
    costing_method: select([{ value: '', label: 'Company default' }, { value: 'fifo', label: 'FIFO' }, { value: 'average', label: 'Weighted average' }], v.costing_method ?? ''),
    standard_cost: inp('standard_cost', { type: 'number', min: 0, step: 'any' }),
    sale_price: inp('sale_price', { type: 'number', min: 0, step: 'any' }),
    sales_tax_id: select([{ value: '', label: 'Company default' }, ...taxList.filter((t) => t.is_active && t.applies_to !== 'purchases').map((t) => ({ value: t.id, label: t.name }))], v.sales_tax_id ?? ''),
    purchase_tax_id: select([{ value: '', label: 'Company default' }, ...taxList.filter((t) => t.is_active && t.applies_to !== 'sales').map((t) => ({ value: t.id, label: t.name }))], v.purchase_tax_id ?? ''),
    reorder_point: inp('reorder_point', { type: 'number', min: 0, step: 'any' }),
    reorder_qty: inp('reorder_qty', { type: 'number', min: 0, step: 'any' }),
    weight_kg: inp('weight_kg', { type: 'number', min: 0, step: 'any' }),
    length_cm: inp('length_cm', { type: 'number', min: 0, step: 'any' }),
    width_cm: inp('width_cm', { type: 'number', min: 0, step: 'any' }),
    height_cm: inp('height_cm', { type: 'number', min: 0, step: 'any' }),
    hs_code: inp('hs_code', { maxlength: 12 }),
    country_of_origin: inp('country_of_origin', { maxlength: 2, placeholder: 'PH' }),
  };
  if (p) f.costing_method.querySelector('option[value=""]').remove();
  const expiryRow = h('label', { class: 'check' }, f.track_expiry, 'Track expiry dates (first expiring, first out)');
  const syncTracking = () => { const on = f.tracking.value === 'lot'; expiryRow.hidden = !on; f.shelf_life_days.disabled = !on || !f.track_expiry.checked; };
  f.tracking.addEventListener('change', syncTracking);
  f.track_expiry.addEventListener('change', syncTracking);
  syncTracking();

  // packagings
  const packRows = h('tbody');
  const addPack = (k = {}) => {
    const tr = h('tr', { 'data-id': k.id || '' },
      h('td', h('input', { value: k.name || '', placeholder: 'Box of 12', 'data-k': 'name' })),
      h('td', h('input', { type: 'number', min: 0, step: 'any', value: k.qty ?? '', 'data-k': 'qty' })),
      h('td', h('input', { class: 'mono', value: k.gtin || '', placeholder: 'GTIN-14 (optional)', 'data-k': 'gtin' })),
      h('td', h('button', { type: 'button', class: 'ghost del', title: 'Remove', onclick: () => tr.remove() }, '✕')));
    packRows.append(tr);
  };
  v.packagings.forEach(addPack);
  // reorder rules
  const ruleRows = h('tbody');
  const addRule = (r = {}) => {
    const tr = h('tr',
      h('td', select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), r.warehouse_id, { 'data-k': 'warehouse_id' })),
      h('td', h('input', { type: 'number', min: 0, step: 'any', value: r.min_qty ?? '', 'data-k': 'min_qty' })),
      h('td', h('input', { type: 'number', min: 0, step: 'any', value: r.max_qty ?? '', 'data-k': 'max_qty' })),
      h('td', h('button', { type: 'button', class: 'ghost del', title: 'Remove', onclick: () => tr.remove() }, '✕')));
    ruleRows.append(tr);
  };
  v.reorder_rules.forEach(addRule);

  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary', type: 'submit' }, p ? 'Save changes' : 'Create product');
  const numOrNull = (el) => (el.value === '' ? null : Number(el.value));
  const form = h('form', { class: 'stack' }, err,
    card('Identity', h('div', { class: 'form-grid' },
      field('SKU', f.sku), h('div', { class: 'wide', style: { gridColumn: 'span 2' } }, field('Name', f.name)),
      field('Category', f.category_id), field('Base unit', f.uom_id, locked ? 'fixed: has stock history' : 'what you count in'),
      field('GTIN (GS1)', f.gtin, 'of one unit'), field('Other barcode', f.barcode),
      h('div', { class: 'wide' }, field('Description', f.description)))),
    card('Tracking and costing', h('div', { class: 'form-grid' },
      field('Tracking', f.tracking, locked ? 'fixed: has stock history' : null), h('div', { style: { alignSelf: 'end', paddingBottom: '8px' } }, expiryRow),
      field('Shelf life (days)', f.shelf_life_days, 'fills expiry when not given'),
      field('Costing method', f.costing_method), field('Standard cost', f.standard_cost, 'used when no cost is given'),
      field('Sale price', f.sale_price), field('Tax on sales', f.sales_tax_id), field('Tax on purchases', f.purchase_tax_id))),
    card('Packagings', h('div', { class: 'stack' },
      h('p', { class: 'muted small', style: { margin: 0 } }, 'Packs you buy, store or sell in, and how many base units each holds. Each can have its own GTIN, so scanning a case barcode counts the whole case.'),
      h('table', { class: 't lines' }, h('thead', h('tr', h('th', 'Name'), h('th', 'Units per pack'), h('th', 'GTIN'), h('th', ''))), packRows),
      h('div', h('button', { type: 'button', class: 'small', onclick: () => addPack() }, '+ Add packaging')))),
    card('Replenishment', h('div', { class: 'stack' },
      h('div', { class: 'form-grid' }, field('Reorder point', f.reorder_point, 'company-wide'), field('Reorder quantity', f.reorder_qty)),
      h('p', { class: 'muted small', style: { margin: 0 } }, 'Per-warehouse minimum and maximum. When stock in a warehouse falls below the minimum, Stowline suggests ordering up to the maximum.'),
      h('table', { class: 't lines' }, h('thead', h('tr', h('th', 'Warehouse'), h('th', 'Minimum'), h('th', 'Maximum'), h('th', ''))), ruleRows),
      h('div', h('button', { type: 'button', class: 'small', onclick: () => addRule() }, '+ Add warehouse rule')))),
    card('Shipping and customs', h('div', { class: 'form-grid' },
      field('Weight (kg)', f.weight_kg), field('Length (cm)', f.length_cm), field('Width (cm)', f.width_cm), field('Height (cm)', f.height_cm),
      field('HS code', f.hs_code), field('Country of origin', f.country_of_origin, '2 letters'))),
    h('div', { class: 'actions' },
      p ? h('button', { type: 'button', class: p.is_active ? 'danger' : '', onclick: () => toggleArchive(p) }, p.is_active ? 'Archive' : 'Restore') : null,
      h('span', { class: 'grow' }),
      h('a', { class: 'btn', href: p ? `#/products/${p.id}` : '#/products' }, 'Cancel'), save));

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(save, async () => {
      const body = {
        sku: f.sku.value, name: f.name.value, description: f.description.value,
        category_id: f.category_id.value ? Number(f.category_id.value) : null, gtin: f.gtin.value, barcode: f.barcode.value,
        track_expiry: f.tracking.value === 'lot' && f.track_expiry.checked,
        shelf_life_days: f.tracking.value === 'lot' && f.track_expiry.checked ? numOrNull(f.shelf_life_days) : null,
        standard_cost: numOrNull(f.standard_cost), sale_price: numOrNull(f.sale_price),
        sales_tax_id: f.sales_tax_id.value ? Number(f.sales_tax_id.value) : null, purchase_tax_id: f.purchase_tax_id.value ? Number(f.purchase_tax_id.value) : null,
        reorder_point: numOrNull(f.reorder_point), reorder_qty: numOrNull(f.reorder_qty),
        weight_kg: numOrNull(f.weight_kg), length_cm: numOrNull(f.length_cm), width_cm: numOrNull(f.width_cm), height_cm: numOrNull(f.height_cm),
        hs_code: f.hs_code.value, country_of_origin: f.country_of_origin.value,
        packagings: [...packRows.children].map((tr) => ({ id: tr.dataset.id ? Number(tr.dataset.id) : null,
          name: tr.querySelector('[data-k=name]').value, qty: Number(tr.querySelector('[data-k=qty]').value), gtin: tr.querySelector('[data-k=gtin]').value }))
          .filter((k) => k.name || k.qty),
        reorder_rules: [...ruleRows.children].map((tr) => ({ warehouse_id: Number(tr.querySelector('[data-k=warehouse_id]').value),
          min_qty: Number(tr.querySelector('[data-k=min_qty]').value || 0), max_qty: Number(tr.querySelector('[data-k=max_qty]').value || 0) })),
      };
      if (!locked) { body.uom_id = Number(f.uom_id.value); body.tracking = f.tracking.value; }
      if (f.costing_method.value) body.costing_method = f.costing_method.value;
      const saved = p ? await patch(`/products/${p.id}`, body) : await post('/products', body);
      forget('categories');
      toast(p ? 'Product saved.' : `Product ${saved.sku} created.`);
      go(`products/${saved.id}`);
    }, err);
  });

  async function toggleArchive(prod) {
    const archiving = prod.is_active;
    if (archiving && !(await confirmBox('Archive this product?', 'It disappears from pickers and lists but keeps its history. You can restore it later.', 'Archive'))) return;
    try {
      await patch(`/products/${prod.id}`, { is_active: !archiving });
      toast(archiving ? 'Product archived.' : 'Product restored.');
      go(`products/${prod.id}`);
    } catch (e) { toast(e.message, true); }
  }

  clear(content,
    h('div', { class: 'crumbs' }, h('a', { href: '#/products' }, 'Products'), p ? [' / ', h('a', { href: `#/products/${p.id}` }, p.sku)] : null),
    pageHead(p ? `Edit ${p.sku}` : 'New product'), form);
  f[p ? 'name' : 'sku'].focus();
}

// ---------------------------------------------------------------- categories

export { categoriesPage as categories };

async function categoriesPage(_params, content) {
  forget('categories');
  const cats = await categories();
  const editing = can('catalog.edit');
  const name = h('input', { placeholder: 'New category name' });
  const add = h('button', { class: 'primary' }, 'Add');
  add.addEventListener('click', () => busy(add, async () => { await post('/categories', { name: name.value }); toast('Category added.'); categoriesPage(null, content); }));
  const rename = (c) => {
    const inp = h('input', { value: c.name });
    const ok = h('button', { class: 'primary' }, 'Save');
    const m = modal('Rename category', field('Name', inp), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => { await patch(`/categories/${c.id}`, { name: inp.value }); m.close(); categoriesPage(null, content); }));
  };
  const remove = async (c) => {
    if (!(await confirmBox('Remove category?', `Remove “${c.name}”?`, 'Remove', true))) return;
    try { await del(`/categories/${c.id}`); categoriesPage(null, content); } catch (e) { toast(e.message, true); }
  };
  clear(content, pageHead('Categories', 'Group products for filtering and reports.'),
    h('div', { class: 'stack' },
      editing ? h('div', { class: 'row', style: { maxWidth: '480px' } }, h('div', { class: 'grow' }, name), add) : null,
      card(null, table([
        { label: 'Category', key: 'name' },
        { label: 'Active products', num: true, render: (c) => h('a', { href: `#/products?category_id=${c.id}` }, String(c.products)) },
        { label: '', render: (c) => (editing ? h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
          h('button', { class: 'small', onclick: () => rename(c) }, 'Rename'), h('button', { class: 'small danger', onclick: () => remove(c) }, 'Remove')) : '') },
      ], cats, { empty: 'No categories yet.' }))));
}
