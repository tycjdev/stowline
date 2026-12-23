import { get, post } from '../api.js';
import { app, can, carriers, go, warehouses } from '../state.js';
import {
  alertBox, busy, card, clear, confirmBox, date, dateTime, debounce, factsWide, field, h, modal, money, pageHead, pager, plural, qty, select, statusBadge, table, toast,
} from '../ui.js';
import { KINDS, actionButton, moneyLines, pdfButton, totalsBox } from './docs.js';

const SO_STATUS = Object.fromEntries(KINDS.so.statuses);
const SHIP_LABEL = { packing: 'Packing', ready: 'Ready to ship', shipped: 'Shipped', in_transit: 'In transit', delivered: 'Delivered',
  failed: 'Delivery failed', returned: 'Returned', cancelled: 'Cancelled' };
const NEXT_STATUS = { ready: ['shipped', 'cancelled'], shipped: ['in_transit', 'delivered', 'failed', 'returned'],
  in_transit: ['delivered', 'failed', 'returned'], failed: ['in_transit', 'delivered', 'returned'] };

export async function soDetail({ id }, content) {
  const so = await get(`/sales-orders/${id}`);
  const reload = () => soDetail({ id }, content);
  const act = (action, label, cls = '', confirmText = null) => actionButton(label, async () => {
    if (confirmText && !(await confirmBox(label, confirmText, label, cls === 'danger'))) return;
    let out;
    try {
      out = await post(`/sales-orders/${so.id}/action`, { action });
    } catch (e) {
      if (action === 'confirm' && e.status === 409 && app.user.role === 'admin' && /credit limit/.test(e.message)
        && await confirmBox('Over the credit limit', `${e.message} Confirm it anyway?`, 'Confirm anyway', true)) {
        out = await post(`/sales-orders/${so.id}/action`, { action, force: true });
      } else throw e;
    }
    if (out.put_back?.length) carryBack(so.number, out.put_back);
    toast(out.warnings?.length ? `Done. Not enough stock for: ${out.warnings.join('; ')}` : `${so.number}: ${label.toLowerCase()} done.`, !!out.warnings?.length);
    reload();
  }, cls);
  const shipped = so.lines.some((l) => l.qty_shipped > 0);
  const working = ['confirmed', 'picking', 'packed', 'partial'].includes(so.status);
  const toPick = so.reservations.filter((r) => !r.picked);
  const packable = so.reservations.filter((r) => r.picked);
  const backorder = so.lines.some((l) => l.qty_backorder > 0);
  const btns = [];
  if (so.status === 'draft' && can('sales.edit')) btns.push(h('a', { class: 'btn', href: `#/sales-orders/${so.id}/edit` }, 'Edit'), act('confirm', 'Confirm order', 'primary'));
  if (working && backorder && can('sales.edit')) btns.push(act('reserve', 'Reserve again'));
  if (toPick.length) {
    btns.push(pdfButton(`/api/documents/pick-list.pdf?order_id=${so.id}`, 'Pick list'));
    if (can('fulfil')) btns.push(act2('Pick everything', async () => { await post(`/sales-orders/${so.id}/pick`, {}); toast('Picked to the packing area.'); reload(); }, 'primary'));
  }
  const atDock = so.shipments.some((s) => s.status === 'ready');
  if (packable.length && can('fulfil')) {
    btns.push(h('button', { class: 'primary', onclick: () => packDialog(so, reload) }, 'Pack and ship'), actionButton('Undo picking', async () => {
      if (!(await confirmBox('Undo picking?', `The picked goods go back to the bins they came from and stay reserved for this order.${atDock ? ' The packed shipment is cancelled.' : ''}`, 'Undo picking'))) return;
      const out = await post(`/sales-orders/${so.id}/unpick`);
      carryBack(so.number, out.put_back); reload();
    }));
  }
  if (!['draft', 'cancelled'].includes(so.status) && can('invoice.edit') && so.invoiced_pct < 100) btns.push(h('button', { onclick: () => invoiceDialog(so) }, 'Create invoice'));
  if (working && !shipped && !packable.length && can('sales.edit')) btns.push(act('to_draft', 'Back to draft'));
  if ((so.status === 'draft' || working) && !shipped && can('sales.edit')) btns.push(act('cancel', 'Cancel order', 'danger', packable.length ? 'Cancel this order? Its picked goods go back to their bins and are free to sell again.' : 'Cancel this order? Reserved stock is released.'));
  if ((working || so.status === 'shipped') && shipped && can('sales.edit')) btns.push(act('close', 'Close order', '', 'Close this order? What has not shipped is dropped, and its goods are free to sell again.'));

  const facts = h('dl', { class: 'facts' },
    h('dt', 'Customer'), h('dd', h('a', { href: `#/partners/${so.customer_id}` }, so.customer)),
    h('dt', 'Ships from'), h('dd', so.warehouse),
    h('dt', 'Order date'), h('dd', date(so.order_date)), h('dt', 'Requested'), h('dd', date(so.requested_date)),
    h('dt', 'Customer PO'), h('dd', so.customer_ref || '—'),
    h('dt', 'Ship to'), h('dd', { style: { whiteSpace: 'pre-line' } }, so.ship_to || '—'),
    h('dt', 'Carrier'), h('dd', so.carrier || '—'),
    h('dt', 'Incoterm'), h('dd', [so.incoterm, so.incoterm_place].filter(Boolean).join(' ') || '—'),
    h('dt', 'Wave'), h('dd', so.wave_id ? h('a', { href: `#/waves/${so.wave_id}` }, 'Open wave') : '—'),
    so.notes ? [h('dt', 'Notes'), h('dd', so.notes)] : null);
  const lines = moneyLines(so, [
    { label: 'Reserved', num: true, render: (l) => qty(l.qty_reserved) },
    { label: 'Picked', num: true, render: (l) => qty(l.qty_picked) },
    { label: 'Shipped', num: true, render: (l) => `${qty(l.qty_shipped)} / ${qty(l.qty_base)} ${l.uom}` },
    { label: 'Back order', num: true, render: (l) => (l.qty_backorder > 0 ? h('span', { class: 'badge warn' }, qty(l.qty_backorder)) : '') },
  ]);
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/sales-orders' }, 'Sales orders'), ' / ', so.number),
    pageHead(so.number, h('span', statusBadge(so.status, SO_STATUS[so.status]), ' ', so.customer), ...btns),
    h('div', { class: 'stack' },
      backorder && so.status !== 'draft' && so.status !== 'closed' ? alertBox('warn', 'Part of this order has no stock to reserve yet. Receive more, then press Reserve again.') : null,
      card('Lines', h('div', { class: 'stack' }, lines, totalsBox(so))), card('Details', factsWide(facts)),
      so.reservations.length ? card('Reserved stock', table([
        { label: 'SKU', key: 'sku' }, { label: 'Location', render: (r) => h('span', { class: 'mono' }, r.location) },
        { label: 'Lot', render: (r) => r.lot || '—' }, { label: 'Expiry', render: (r) => date(r.expiry) },
        { label: 'Qty', num: true, render: (r) => `${qty(r.qty)} ${r.uom}` },
        { label: 'State', render: (r) => statusBadge(r.picked ? 'packed' : 'confirmed', r.picked ? 'Picked, in packing' : 'To pick') }], so.reservations)) : null,
      h('div', { class: 'grid k2' },
        card('Shipments', table([{ label: 'Shipment', render: (s) => h('a', { class: 'mono', href: `#/shipments/${s.id}` }, s.number) },
          { label: 'Status', render: (s) => statusBadge(s.status, SHIP_LABEL[s.status]) },
          { label: 'Carrier', render: (s) => [s.carrier, s.tracking_number].filter(Boolean).join(' · ') || '—' },
          { label: 'Packages', num: true, key: 'packages' }], so.shipments, { empty: 'Nothing packed yet.' })),
        card('Invoices', table([{ label: 'Invoice', render: (i) => h('a', { class: 'mono', href: `#/invoices/${i.id}` }, i.number || 'Draft') },
          { label: 'Kind', render: (i) => (i.kind === 'credit_note' ? 'Credit note' : 'Invoice') },
          { label: 'Status', render: (i) => statusBadge(i.status) }, { label: 'Total', num: true, render: (i) => money(i.total, null, so.currency) }],
        so.invoices, { empty: 'Not invoiced yet.' })))));
}

const act2 = actionButton;

// After goods are put back in the system, somebody has to carry them. Say what goes where.
function carryBack(number, list) {
  if (!list?.length) return;
  let m;
  const ok = h('button', { class: 'primary', onclick: () => m.close() }, 'Done');
  m = modal(`${number}: carry these back`, h('div', 'Stock is updated. Take the goods from the packing area to:', h('ul', { class: 'carry' }, list.map((x) => h('li', x)))), { actions: [ok] });
}

function invoiceDialog(so) {
  const basis = select([{ value: 'shipped', label: 'What has shipped and isn\'t invoiced yet' }, { value: 'ordered', label: 'The whole order (invoice before shipping)' }], so.shipped_pct > 0 ? 'shipped' : 'ordered');
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Create draft');
  const m = modal(`Invoice ${so.number}`, h('div', { class: 'stack' }, err, field('Invoice', basis),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'You get a draft to check. It gets its number when you post it.')), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const inv = await post('/invoices/from-order', { sales_order_id: so.id, basis: basis.value });
    m.close();
    go(`invoices/${inv.id}`);
  }, err));
}

async function packDialog(so, after) {
  const cs = await carriers();
  const items = {};
  for (const r of so.reservations.filter((x) => x.picked)) {
    items[r.so_line_id] ??= { sku: r.sku, product: r.product, uom: r.uom, qty: 0 };
    items[r.so_line_id].qty += Number(r.qty);
  }
  const lineIds = Object.keys(items);
  const packages = [];
  const pkBox = h('div', { class: 'stack' });
  function addPackage(fill) {
    const p = { kind: select(['carton', 'pallet', 'envelope', 'crate', 'bag'].map((x) => ({ value: x, label: x[0].toUpperCase() + x.slice(1) })), 'carton'),
      weight: h('input', { type: 'number', min: 0, step: 'any', placeholder: 'kg', style: { width: '90px' } }),
      dims: ['L', 'W', 'H'].map((x) => h('input', { type: 'number', min: 0, step: 'any', placeholder: `${x} cm`, style: { width: '70px' } })),
      qtys: Object.fromEntries(lineIds.map((lid) => [lid, h('input', { type: 'number', min: 0, step: 'any', value: fill ? items[lid].qty : 0, style: { width: '90px' } })])) };
    packages.push(p);
    const n = packages.length;
    pkBox.append(h('div', { class: 'card', style: { padding: '10px' } },
      h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap' } }, h('b', `Package ${n}`), p.kind, p.weight, ...p.dims),
      h('table', { class: 't lines', style: { marginTop: '8px' } }, h('tbody', lineIds.map((lid) => h('tr',
        h('td', h('b', items[lid].sku), ' ', h('span', { class: 'muted small' }, items[lid].product)),
        h('td', { class: 'num muted' }, `picked ${qty(items[lid].qty)} ${items[lid].uom}`), h('td', p.qtys[lid])))))));
  }
  addPackage(true);
  const carrier = select([{ value: '', label: 'No carrier / own delivery' }, ...cs.filter((c) => c.is_active).map((c) => ({ value: c.id, label: c.name }))], so.carrier_id || '');
  const service = h('input', { placeholder: 'Express, economy…' });
  const tracking = h('input', { class: 'mono', placeholder: 'Can be added later' });
  const cost = h('input', { type: 'number', min: 0, step: 'any' });
  const shipNow = h('input', { type: 'checkbox', checked: true });
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Pack');
  const m = modal(`Pack ${so.number}`, h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, field('Carrier', carrier), field('Service', service), field('Tracking number', tracking), field(`Shipping cost (${app.settings.currency})`, cost)),
    pkBox, h('div', h('button', { type: 'button', onclick: () => addPackage(false) }, 'Add another package')),
    h('label', { class: 'check' }, shipNow, ' Hand to the carrier now (posts the stock out)'),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'Each package gets an SSCC for its shipping label. Quantities are in the base unit.')), { wide: true, actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = { carrier_id: carrier.value ? Number(carrier.value) : null, service: service.value, tracking_number: tracking.value,
      shipping_cost: cost.value ? Number(cost.value) : null,
      packages: packages.map((p) => ({ kind: p.kind.value, weight_kg: p.weight.value ? Number(p.weight.value) : null,
        length_cm: p.dims[0].value ? Number(p.dims[0].value) : null, width_cm: p.dims[1].value ? Number(p.dims[1].value) : null,
        height_cm: p.dims[2].value ? Number(p.dims[2].value) : null,
        lines: lineIds.filter((lid) => Number(p.qtys[lid].value) > 0).map((lid) => ({ so_line_id: Number(lid), qty: Number(p.qtys[lid].value) })) }))
        .filter((p) => p.lines.length) };
    if (!body.packages.length) throw new Error('Put something in at least one package.');
    let sh = await post(`/sales-orders/${so.id}/shipments`, body);
    if (shipNow.checked) sh = await post(`/shipments/${sh.id}/status`, { status: 'shipped' });
    m.close();
    toast(`${sh.number} ${shipNow.checked ? 'shipped' : 'packed'}.`);
    after();
  }, err));
}

// ---------------------------------------------------------------- waves

export async function waves(_p, content) {
  const [list, open, whs] = await Promise.all([get('/waves'), get('/sales-orders', { status: 'to_pick', wave: 'none' }), warehouses()]);
  const loose = open.items.filter((o) => !o.wave_id);
  const wh = select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), loose[0]?.warehouse_id || whs[0]?.id);
  const picks = h('div', { class: 'stack' });
  const boxes = new Map();
  function drawOrders() {
    boxes.clear();
    const rows = loose.filter((o) => String(o.warehouse_id) === wh.value);
    clear(picks, rows.length ? rows.map((o) => {
      const b = h('input', { type: 'checkbox', checked: true });
      boxes.set(o.id, b);
      return h('label', { class: 'check' }, b, ' ', h('b', { class: 'mono' }, o.number), ` ${o.customer} · requested ${date(o.requested_date)}`);
    }) : h('p', { class: 'muted' }, 'No confirmed orders from this warehouse are waiting outside a wave.'));
  }
  wh.addEventListener('change', drawOrders);
  drawOrders();
  const make = h('button', { class: 'primary' }, 'Start wave');
  make.addEventListener('click', () => busy(make, async () => {
    const ids = [...boxes].filter(([, b]) => b.checked).map(([i]) => i);
    if (!ids.length) throw new Error('Tick at least one order.');
    const w = await post('/waves', { warehouse_id: Number(wh.value), order_ids: ids });
    go(`waves/${w.id}`);
  }));
  clear(content, pageHead('Pick waves', 'Pick several orders in one walk through the warehouse, sorted by pick sequence.'),
    h('div', { class: 'grid split' },
      card('Waves', table([{ label: 'Wave', render: (w) => h('span', { class: 'mono' }, w.number) }, { label: 'Warehouse', key: 'warehouse' },
        { label: 'Orders', num: true, render: (w) => w.orders.length }, { label: 'Status', render: (w) => statusBadge(w.status) },
        { label: 'Started', render: (w) => dateTime(w.created_at) }], list, { onRow: (w) => go(`waves/${w.id}`), empty: 'No waves yet.' })),
      can('fulfil') ? card('New wave', h('div', { class: 'stack' }, field('Warehouse', wh), picks, h('div', make))) : null));
}

export async function waveDetail({ id }, content) {
  const w = await get(`/waves/${id}`);
  const btns = [pdfButton(`/api/documents/pick-list.pdf?wave_id=${w.id}`, 'Pick list')];
  if (w.status === 'open' && can('fulfil') && w.to_pick) btns.push(actionButton('Mark all picked', async () => { await post(`/waves/${w.id}/pick`); toast(`${w.number} picked.`); waveDetail({ id }, content); }, 'primary'));
  if (w.status === 'open' && can('fulfil')) btns.push(actionButton('Cancel wave', async () => {
    if (!(await confirmBox('Cancel this wave?', 'Its orders keep their stock and can go into another wave.', 'Cancel wave', true))) return;
    await post(`/waves/${w.id}/cancel`); toast(`${w.number} cancelled.`); go('waves');
  }, 'danger'));
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/waves' }, 'Pick waves'), ' / ', w.number),
    pageHead(w.number, h('span', statusBadge(w.status), ` ${w.warehouse} · ${plural(w.orders.length, 'order')}`), ...btns),
    h('div', { class: 'stack' },
      card('Pick list, in walking order', table([
        { label: 'Location', render: (r) => h('b', { class: 'mono' }, r.location) }, { label: 'SKU', key: 'sku' }, { label: 'Product', key: 'product' },
        { label: 'Lot', render: (r) => r.lot || '—' }, { label: 'Qty', num: true, render: (r) => `${qty(r.qty)} ${r.uom}` },
        { label: 'Order', render: (r) => h('a', { href: `#/sales-orders/${r.order_id}` }, r.order) },
        { label: '', render: (r) => (r.picked ? h('span', { class: 'badge ok' }, 'Picked') : '') }], w.pick_list, { empty: 'Nothing reserved for these orders.' })),
      card('Orders', table([{ label: 'Order', render: (o) => h('a', { class: 'mono', href: `#/sales-orders/${o.id}` }, o.number) }, { label: 'Customer', key: 'customer' },
        { label: 'Status', render: (o) => statusBadge(o.status, SO_STATUS[o.status]) }], w.orders))));
}

// ---------------------------------------------------------------- shipments

export async function shipments(_p, content, query = {}) {
  const state = { q: '', status: query.status || '', page: 1 };
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Shipment, order, customer or tracking number' });
  const st = select([{ value: '', label: 'Any status' }, ...Object.entries(SHIP_LABEL).map(([value, label]) => ({ value, label }))], state.status);
  async function load() {
    const data = await get('/shipments', state);
    clear(body, table([
      { label: 'Shipment', render: (s) => h('span', { class: 'mono' }, s.number) }, { label: 'Order', key: 'order' }, { label: 'Customer', key: 'customer' },
      { label: 'Status', render: (s) => statusBadge(s.status, SHIP_LABEL[s.status]) },
      { label: 'Carrier', render: (s) => [s.carrier, s.tracking_number].filter(Boolean).join(' · ') || '—' },
      { label: 'Packages', num: true, key: 'packages' }, { label: 'Shipped', render: (s) => dateTime(s.shipped_at) }], data.items,
    { onRow: (s) => go(`shipments/${s.id}`), empty: 'No shipments match.' }), data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  search.addEventListener('input', debounce(() => { state.q = search.value; state.page = 1; load(); }));
  st.addEventListener('change', () => { state.status = st.value; state.page = 1; load(); });
  clear(content, pageHead('Shipments', 'Packed orders, their packages and SSCCs, carrier, tracking and proof of delivery.'),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, st), body));
  await load();
}

export async function shipmentDetail({ id }, content) {
  const sh = await get(`/shipments/${id}`);
  const reload = () => shipmentDetail({ id }, content);
  const btns = [pdfButton(`/api/documents/delivery-slip/${sh.id}.pdf`, 'Delivery slip'), pdfButton(`/api/documents/delivery-receipt/${sh.id}.pdf`, 'Delivery receipt'),
    sh.packages ? pdfButton(`/api/documents/shipping-labels/${sh.id}.pdf`, 'Shipping labels') : null];
  if (NEXT_STATUS[sh.status] && can('ship')) btns.push(h('button', { class: 'primary', onclick: () => statusDialog(sh, reload) }, sh.status === 'ready' ? 'Ship' : 'Update status'));
  if (['shipped', 'in_transit', 'delivered'].includes(sh.status) && can('invoice.edit')) {
    btns.push(actionButton('Invoice this shipment', async () => { const inv = await post('/invoices/from-order', { shipment_id: sh.id, basis: 'shipped' }); go(`invoices/${inv.id}`); }));
  }
  const facts = h('dl', { class: 'facts' },
    h('dt', 'Order'), h('dd', h('a', { href: `#/sales-orders/${sh.sales_order_id}` }, sh.order)),
    h('dt', 'Customer'), h('dd', h('a', { href: `#/partners/${sh.customer_id}` }, sh.customer)),
    h('dt', 'Ship to'), h('dd', { style: { whiteSpace: 'pre-line' } }, sh.ship_to || '—'),
    h('dt', 'Carrier'), h('dd', [sh.carrier, sh.service].filter(Boolean).join(' · ') || '—'),
    h('dt', 'Tracking'), h('dd', sh.tracking_url ? h('a', { href: sh.tracking_url, target: '_blank', rel: 'noopener noreferrer', class: 'mono' }, sh.tracking_number) : (sh.tracking_number || '—')),
    h('dt', 'Incoterm'), h('dd', [sh.incoterm, sh.incoterm_place].filter(Boolean).join(' ') || '—'),
    h('dt', 'Weight'), h('dd', sh.weight_kg ? `${qty(sh.weight_kg)} kg` : '—'),
    h('dt', 'Shipping cost'), h('dd', sh.shipping_cost != null ? money(sh.shipping_cost) : '—'),
    h('dt', 'Shipped'), h('dd', dateTime(sh.shipped_at)), h('dt', 'Delivered'), h('dd', sh.delivered_at ? `${dateTime(sh.delivered_at)}${sh.received_by ? `, received by ${sh.received_by}` : ''}` : '—'),
    sh.status_note ? [h('dt', 'Note'), h('dd', sh.status_note)] : null);
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/shipments' }, 'Shipments'), ' / ', sh.number),
    pageHead(sh.number, h('span', statusBadge(sh.status, SHIP_LABEL[sh.status]), ` ${sh.customer} · ${sh.order}`), ...btns),
    h('div', { class: 'grid split' },
      h('div', { class: 'stack' }, ...sh.package_list.map((p, i) => card(`Package ${i + 1} · ${p.kind}`, h('div', { class: 'stack' },
        h('div', { class: 'row', style: { gap: '12px', flexWrap: 'wrap' } }, h('span', { class: 'muted' }, 'SSCC'), h('b', { class: 'mono' }, `(00) ${p.sscc}`),
          p.weight_kg ? h('span', { class: 'muted' }, `${qty(p.weight_kg)} kg`) : null,
          p.dims.some((x) => x) ? h('span', { class: 'muted' }, `${p.dims.map((x) => qty(x || 0)).join(' × ')} cm`) : null),
        table([{ label: 'SKU', key: 'sku' }, { label: 'Product', key: 'product' }, { label: 'Lot', render: (l) => l.lot || '—' },
          { label: 'Expiry', render: (l) => date(l.expiry) }, { label: 'Qty', num: true, render: (l) => `${qty(l.qty)} ${l.uom}` }], p.lines))))),
      card('Details', facts)));
}

function statusDialog(sh, after) {
  const st = select(NEXT_STATUS[sh.status].map((s) => ({ value: s, label: SHIP_LABEL[s] })), NEXT_STATUS[sh.status][0]);
  const tracking = h('input', { class: 'mono', value: sh.tracking_number || '' });
  const by = h('input', { placeholder: 'Name of the person who signed' });
  const note = h('input', { placeholder: 'Optional' });
  const byField = field('Received by', by);
  const sync = () => { byField.hidden = st.value !== 'delivered'; };
  st.addEventListener('change', sync); sync();
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Save');
  const m = modal(`Update ${sh.number}`, h('div', { class: 'stack' }, err, field('New status', st), field('Tracking number', tracking), byField, field('Note', note),
    sh.status === 'ready' ? h('p', { class: 'muted small', style: { margin: 0 } }, 'Shipping posts the packed stock out of the warehouse.') : null), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    await post(`/shipments/${sh.id}/status`, { status: st.value, tracking_number: tracking.value, received_by: by.value || null, note: note.value || null });
    m.close();
    toast(`${sh.number}: ${SHIP_LABEL[st.value].toLowerCase()}.`);
    after();
  }, err));
}
