import { get } from '../api.js';
import { app, can, go } from '../state.js';
import { card, clear, dateTime, getLocale, h, int, kindBadge, money, pageHead, plural, qty, table } from '../ui.js';

function flowChart(flow) {
  const small = window.innerWidth < 860;
  const W = small ? 340 : 680, H = small ? 170 : 220, pad = small ? 18 : 24, bw = (W - pad * 2) / flow.length;
  const max = Math.max(1, ...flow.map((d) => Math.max(d.in, d.out)));
  const ns = 'http://www.w3.org/2000/svg';
  const s = document.createElementNS(ns, 'svg');
  s.setAttribute('viewBox', `0 0 ${W} ${H}`);
  s.setAttribute('class', 'chart');
  s.setAttribute('role', 'img');
  s.setAttribute('aria-label', 'Units received and sent out per day, last 14 days');
  const el = (tag, attrs, text) => {
    const e = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text) e.textContent = text;
    s.append(e);
    return e;
  };
  for (let i = 0; i <= 2; i++) {
    const y = pad + ((H - pad * 2) * i) / 2;
    el('line', { x1: pad, x2: W - pad, y1: y, y2: y, stroke: '#edf0f5' });
  }
  flow.forEach((d, i) => {
    const x = pad + i * bw;
    const hIn = ((H - pad * 2) * d.in) / max, hOut = ((H - pad * 2) * d.out) / max;
    const r1 = el('rect', { x: x + bw * 0.14, y: H - pad - hIn, width: bw * 0.34, height: hIn, class: 'in', rx: 2 });
    const r2 = el('rect', { x: x + bw * 0.52, y: H - pad - hOut, width: bw * 0.34, height: hOut, class: 'out', rx: 2 });
    const t = `${d.day}: ${int(Math.round(d.in))} in, ${int(Math.round(d.out))} out`;
    for (const r of [r1, r2]) { const ti = document.createElementNS(ns, 'title'); ti.textContent = t; r.append(ti); }
    if (i % (small ? 4 : 2) === 0) el('text', { x: x + bw / 2, y: H - 6, 'text-anchor': 'middle' }, new Date(d.day + 'T00:00:00').toLocaleDateString(getLocale(), { month: 'short', day: 'numeric' }));
  });
  el('text', { x: pad, y: 14 }, `${int(Math.round(max))} units`);
  return s;
}

export async function show(_p, content) {
  const d = await get('/dashboard');
  const kpi = (label, value, note, href, tone = '') =>
    h('a', { class: `card kpi ${tone}`, href: href ? '#/' + href : null }, h('div', { class: 'label' }, label), h('div', { class: 'value' }, value),
      note ? h('div', { class: 'note' }, note) : null);
  const kpis = h('div', { class: 'grid k4' },
    can('costs.view')
      ? kpi('Stock value', money(d.stock_value, 0), `${int(d.units)} units across ${d.warehouses} warehouses`, 'valuation')
      : kpi('Units on hand', int(d.units), `across ${d.warehouses} warehouses`, 'stock'),
    kpi('Active products', int(d.products), `${d.moves_7d} stock moves in the last 7 days`, 'products'),
    kpi('Low stock', int(d.low_stock), d.out_of_stock ? `${d.out_of_stock} out of stock` : 'none out of stock', 'low-stock', d.low_stock ? (d.out_of_stock ? 'bad' : 'warn') : ''),
    kpi('Lots expiring', int(d.expiring_lots), d.expired_lots ? `${plural(d.expired_lots, 'lot')} already expired` : `within ${d.expiry_warning_days} days`,
      `lots?expiring=${d.expiry_warning_days}`, d.expired_lots ? 'bad' : d.expiring_lots ? 'warn' : ''));

  const w = d.work || {};
  const todo = [
    [w.po_to_approve, ['purchase order waits for approval', 'purchase orders wait for approval'], 'purchase-orders?status=to_approve', 'warn'],
    [w.draft_orders, ['sales order is a draft', 'sales orders are drafts'], 'sales-orders?status=draft', ''],
    [w.to_pick, ['sales order to pick', 'sales orders to pick'], 'sales-orders?status=confirmed', 'info'],
    [w.to_ship, ['shipment packed and ready to go', 'shipments packed and ready to go'], 'shipments?status=ready', 'info'],
    [w.po_late, ['purchase order is past its expected date', 'purchase orders are past their expected date'], 'purchase-orders?status=open', 'warn'],
    [w.overdue_invoices, [`invoice is overdue (${money(w.overdue_amount, 0)})`, `invoices are overdue (${money(w.overdue_amount, 0)})`], 'invoices?status=overdue', 'bad'],
    [w.draft_invoices, ['invoice is a draft, not posted', 'invoices are drafts, not posted'], 'invoices?status=draft', ''],
    [w.bills_on_hold, ['supplier bill is on hold for match differences', 'supplier bills are on hold for match differences'], 'bills?status=held', 'bad'],
    [w.bills_due, ['supplier bill is due within 7 days', 'supplier bills are due within 7 days'], 'bills?status=open', 'warn'],
  ].filter(([n]) => n);
  const todoCard = card('Waiting on someone', todo.length ? h('div', { class: 'stack' }, todo.map(([n, text, href, tone]) =>
    h('a', { href: '#/' + href, class: 'row', style: { gap: '8px', textDecoration: 'none', color: 'inherit' } }, h('span', { class: `badge ${tone}` }, int(n)), h('span', text[n === 1 ? 0 : 1]))))
    : h('p', { class: 'muted', style: { margin: 0 } }, 'Nothing is waiting.'));

  const low = table([
    { label: 'Product', render: (r) => h('div', h('span', { class: 'sku' }, r.sku), h('div', { class: 'muted small' }, r.product)) },
    { label: 'Where', key: 'warehouse' },
    { label: 'On hand', num: true, render: (r) => qty(r.on_hand, r.uom) },
    { label: 'Minimum', num: true, render: (r) => qty(r.min) },
    { label: 'Fill', render: (r) => h('div', { class: 'bar ' + (r.out_of_stock ? 'bad' : 'warn') }, h('i', { style: { width: `${Math.min(100, (100 * r.on_hand) / (r.min || 1))}%` } })) },
  ], d.low_items, { onRow: (r) => go(`products/${r.product_id}`), empty: 'Nothing is below its reorder point.' });
  low.dataset.flush = '1';

  const recent = table([
    { label: 'Operation', render: (r) => h('span', { class: 'mono' }, r.number) },
    { label: 'Type', render: (r) => kindBadge(r.kind) },
    { label: 'Partner / reference', render: (r) => [r.partner, r.reference].filter(Boolean).join(' · ') || '—' },
    { label: 'When', render: (r) => dateTime(r.done_at), cls: 'nowrap' },
  ], d.recent, { onRow: (r) => go(`operations/${r.id}`), empty: 'No stock operations yet.' });

  const flowCard = card('Goods in and out, last 14 days', h('div', flowChart(d.flow),
    h('div', { class: 'legend' }, h('span', h('i', { style: { background: 'var(--accent)' } }), 'Received or found'),
      h('span', h('i', { style: { background: 'var(--amber)' } }), 'Issued, scrapped or written off'))));

  const side = [todoCard];
  if (can('costs.view') && d.value_by_warehouse?.length) {
    const total = d.stock_value || 1;
    side.push(card('Stock value by warehouse', h('div', { class: 'stack' }, d.value_by_warehouse.map((w) =>
      h('div', h('div', { class: 'row' }, h('b', w.warehouse), h('span', { class: 'grow' }), h('span', { class: 'num' }, money(w.value, 0))),
        h('div', { class: 'bar' }, h('i', { style: { width: `${(100 * w.value) / total}%` } })))))));
  }
  const quick = [];
  if (can('sales.edit')) quick.push(['sales-orders/new', 'New sales order']);
  if (can('purchase.edit')) quick.push(['purchase-orders/new', 'New purchase order']);
  if (can('stock.receive')) quick.push(['operations/new/receipt', 'Receive goods without an order']);
  if (can('stock.move')) quick.push(['operations/new/transfer', 'Move stock between bins']);
  if (can('stock.issue')) quick.push(['operations/new/issue', 'Issue goods to a customer']);
  if (can('stock.adjust')) quick.push(['operations/new/adjustment', 'Count or adjust a location']);
  if (quick.length) side.push(card('Quick actions', h('div', { class: 'stack' }, quick.map(([p, l]) => h('a', { class: 'btn', href: '#/' + p }, l)))));

  clear(content,
    pageHead(`Good ${new Date().getHours() < 12 ? 'morning' : new Date().getHours() < 18 ? 'afternoon' : 'evening'}, ${app.user.name.split(' ')[0]}`,
      `${app.settings.company_name} · today at a glance`),
    h('div', { class: 'stack' },
      !app.settings.country && can('settings.edit') ? h('div', { class: 'alert warn' }, 'Your country and taxes are not set yet, so documents carry no tax. ',
        h('a', { href: '#/settings' }, 'Set the country'), ' and ', h('a', { href: '#/settings?tab=taxes' }, 'add your taxes'), '.') : null,
      kpis,
      h('div', { class: 'grid split' }, h('div', { class: 'stack' }, flowCard,
        card('Below reorder point', low, h('a', { href: '#/low-stock', class: 'small' }, 'See all')),
        card('Latest operations', recent, h('a', { href: '#/operations', class: 'small' }, 'See all'))),
      h('div', { class: 'stack' }, side))));
}
