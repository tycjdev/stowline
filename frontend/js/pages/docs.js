// One list page and one editor for the four priced documents: purchase orders, sales orders, invoices and bills.
import { get, patch, post } from '../api.js';
import { INCOTERMS, app, can, carriers, currencies, go, partnersOf, priceLine, taxes, warehouses } from '../state.js';
import {
  alertBox, busy, card, clear, date, debounce, field, h, money, pageHead, pager, qty, select, statusBadge, table, todayISO, toast,
} from '../ui.js';
import { productPicker } from './operations.js';

export const KINDS = {
  po: {
    title: 'Purchase orders', one: 'purchase order', api: '/purchase-orders', path: 'purchase-orders', perm: 'purchase.edit',
    partner: 'supplier', partnerKey: 'supplier_id', partnerName: 'supplier', side: 'purchases',
    sub: 'Orders to suppliers: approval, sending, receiving against the order and matching the bill.',
    statuses: [['open', 'Open'], ['draft', 'Draft'], ['to_approve', 'Waiting for approval'], ['sent', 'Sent'], ['partial', 'Part received'],
      ['received', 'Received'], ['closed', 'Closed'], ['cancelled', 'Cancelled']],
  },
  so: {
    title: 'Sales orders', one: 'sales order', api: '/sales-orders', path: 'sales-orders', perm: 'sales.edit',
    partner: 'customer', partnerKey: 'customer_id', partnerName: 'customer', side: 'sales',
    sub: 'Customer orders: reserve stock, pick, pack, ship and invoice.',
    statuses: [['open', 'Open'], ['draft', 'Draft'], ['confirmed', 'Confirmed'], ['picking', 'Picking'], ['packed', 'Packed'],
      ['partial', 'Part shipped'], ['shipped', 'Shipped'], ['closed', 'Closed'], ['cancelled', 'Cancelled']],
  },
  invoice: {
    title: 'Invoices and credit notes', one: 'invoice', api: '/invoices', path: 'invoices', perm: 'invoice.edit',
    partner: 'customer', partnerKey: 'customer_id', partnerName: 'customer', side: 'sales',
    sub: 'Invoices get their number when posted, in an unbroken sequence. Posted ones are corrected with a credit note.',
    statuses: [['open', 'Unpaid'], ['overdue', 'Overdue'], ['draft', 'Draft'], ['posted', 'Posted'], ['partial', 'Part paid'], ['paid', 'Paid']],
  },
  bill: {
    title: 'Supplier bills', one: 'bill', api: '/bills', path: 'bills', perm: 'bill.edit',
    partner: 'supplier', partnerKey: 'supplier_id', partnerName: 'supplier', side: 'purchases',
    sub: "Suppliers' invoices, matched against the purchase order and what was received.",
    statuses: [['open', 'Unpaid'], ['held', 'On hold'], ['draft', 'Draft'], ['posted', 'Posted'], ['partial', 'Part paid'], ['paid', 'Paid']],
  },
};

const docNo = (k, r) => r.number || (k === 'bill' ? r.supplier_invoice_no : 'Draft');

export function list(kind) {
  const K = KINDS[kind];
  return async (_p, content, query = {}) => {
    const state = { q: '', status: query.status || (kind === 'invoice' || kind === 'bill' ? '' : 'open'), kind: '', page: 1 };
    const body = h('div');
    const search = h('input', { type: 'search', placeholder: 'Number, name or reference' });
    const st = select([{ value: '', label: 'Any status' }, ...K.statuses.map(([value, label]) => ({ value, label }))], state.status);
    const filters = [search, st];
    if (kind === 'invoice') {
      const k = select([{ value: '', label: 'Invoices and credit notes' }, { value: 'invoice', label: 'Invoices' }, { value: 'credit_note', label: 'Credit notes' }], '');
      k.addEventListener('change', () => { state.kind = k.value; reload(); });
      filters.push(k);
    }
    async function load() {
      const data = await get(K.api, state);
      const cols = [
        { label: 'Number', render: (r) => h('span', { class: 'mono' }, docNo(kind, r), kind === 'invoice' && r.kind === 'credit_note' ? h('span', { class: 'badge warn', style: { marginLeft: '6px' } }, 'Credit') : null) },
        { label: K.partner[0].toUpperCase() + K.partner.slice(1), render: (r) => r[K.partnerName] },
        { label: 'Status', render: (r) => h('span', { class: 'row', style: { gap: '4px' } }, statusBadge(r.status, K.statuses.find(([v]) => v === r.status)?.[1]),
          r.on_hold ? statusBadge('variance', 'On hold') : null, r.overdue_days ? h('span', { class: 'badge bad' }, `${r.overdue_days} d overdue`) : null) },
        { label: 'Date', render: (r) => date(r.order_date || r.invoice_date || r.bill_date) },
      ];
      if (kind === 'po') cols.push({ label: 'Received', num: true, render: (r) => `${r.received_pct}%` });
      if (kind === 'so') cols.push({ label: 'Shipped', num: true, render: (r) => `${r.shipped_pct}%` }, { label: 'Invoiced', num: true, render: (r) => `${r.invoiced_pct}%` });
      if (kind === 'invoice' || kind === 'bill') cols.push({ label: 'Due', render: (r) => date(r.due_date) }, { label: 'Open', num: true, render: (r) => money(r.open, null, r.currency) });
      cols.push({ label: 'Total', num: true, render: (r) => money(r.total, null, r.currency) });
      clear(body, table(cols, data.items, { onRow: (r) => go(`${K.path}/${r.id}`), empty: `No ${K.title.toLowerCase()} match.` }),
        data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
    }
    const reload = () => { state.page = 1; load(); };
    search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
    st.addEventListener('change', () => { state.status = st.value; reload(); });
    clear(content, pageHead(K.title, K.sub, can(K.perm) ? h('a', { class: 'btn primary', href: `#/${K.path}/new` }, `New ${K.one}`) : null),
      h('section', { class: 'card' }, h('div', { class: 'filters' }, ...filters), body));
    await load();
  };
}

// ---------------------------------------------------------------- editor

export function edit(kind) {
  const K = KINDS[kind];
  return async ({ id }, content, query = {}) => {
    if (!can(K.perm)) { clear(content, alertBox('bad', `Your role can't change ${K.title.toLowerCase()}.`)); return; }
    const [doc, partners, whs, taxList, curs, cars] = await Promise.all([
      id ? get(`${K.api}/${id}`) : null, partnersOf(K.partner), warehouses(), taxes(), currencies(), carriers()]);
    if (doc && doc.status !== 'draft') { clear(content, alertBox('warn', `This ${K.one} is ${doc.status} and can't be changed. `, h('a', { href: `#/${K.path}/${id}` }, 'Open it'))); return; }
    const v = doc || { lines: [], currency: app.settings.currency, prices_include_tax: app.settings.prices_include_tax };
    const activeTaxes = taxList.filter((t) => t.is_active && t.applies_to !== (K.side === 'sales' ? 'purchases' : 'sales'));
    const defaultTax = activeTaxes.find((t) => (K.side === 'sales' ? t.is_default_sales : t.is_default_purchases));
    const err = alertBox('bad'); err.hidden = true;

    // header
    const partnerSel = select([{ value: '', label: `Pick a ${K.partner}…` }, ...partners.map((p) => ({ value: p.id, label: `${p.name} (${p.code})` }))],
      v[K.partnerKey] ?? query.partner_id ?? '');
    const f = {
      warehouse_id: select(whs.map((w) => ({ value: w.id, label: `${w.code} · ${w.name}` })), v.warehouse_id ?? localStorage.getItem('haulbook.warehouse') ?? whs[0]?.id),
      date: h('input', { type: 'date', value: (v.order_date || v.invoice_date || v.bill_date || todayISO()) }),
      date2: h('input', { type: 'date', value: v.expected_date || v.requested_date || v.due_date || '' }),
      ref: h('input', { value: v.supplier_ref || v.customer_ref || '', placeholder: kind === 'po' ? "Supplier's quote or reference" : "Customer's PO number" }),
      bill_no: h('input', { value: v.supplier_invoice_no || '', placeholder: "Number on the supplier's invoice" }),
      currency: select(curs.filter((c) => c.is_active).map((c) => ({ value: c.code, label: `${c.code}${c.is_base ? ' (base)' : ''}` })), v.currency),
      fx: h('input', { type: 'number', step: 'any', min: 0, value: v.fx_rate ?? '' }),
      incl: h('input', { type: 'checkbox', checked: v.prices_include_tax }),
      incoterm: select([{ value: '', label: 'None' }, ...INCOTERMS.map((x) => ({ value: x, label: x }))], v.incoterm || ''),
      incoterm_place: h('input', { value: v.incoterm_place || '', placeholder: 'Named place' }),
      terms: h('input', { type: 'number', min: 0, value: v.payment_terms_days ?? '', placeholder: 'from partner' }),
      ship_to: h('textarea', { rows: 3, value: v.ship_to || '' }),
      bill_to: h('textarea', { rows: 3, value: v.bill_to || '' }),
      carrier_id: select([{ value: '', label: 'Not chosen' }, ...cars.filter((c) => c.is_active).map((c) => ({ value: c.id, label: c.name }))], v.carrier_id || ''),
      notes: h('textarea', { rows: 2, value: v.notes || '' }),
    };
    const base = app.settings.currency;
    const fxRow = h('div', { hidden: f.currency.value === base }, field(`Rate: 1 ${f.currency.value} =`, f.fx, base));
    f.currency.addEventListener('change', () => {
      fxRow.hidden = f.currency.value === base;
      fxRow.querySelector('span').textContent = `Rate: 1 ${f.currency.value} =`;
      const c = curs.find((x) => x.code === f.currency.value);
      f.fx.value = c?.rate ?? '';
      renderTotals();
    });
    partnerSel.addEventListener('change', () => {
      const p = partners.find((x) => String(x.id) === partnerSel.value);
      if (!p) return;
      if (p.currency && !doc) { f.currency.value = p.currency; f.currency.dispatchEvent(new Event('change')); }
      if (kind === 'so' && !f.ship_to.value) f.ship_to.value = p.shipping_address || p.billing_address || '';
      if (kind === 'invoice' && !f.bill_to.value) f.bill_to.value = p.billing_address || '';
      if (p.incoterm && !f.incoterm.value) f.incoterm.value = p.incoterm;
      if (p.incoterm_place && !f.incoterm_place.value) f.incoterm_place.value = p.incoterm_place;
      for (const ln of lines) if (!ln.tax_touched && p.tax_id_default) ln.tax_id = p.tax_id_default;
      renderLines();
    });
    f.incl.addEventListener('change', renderTotals);

    const hdr = h('div', { class: 'form-grid' }, field(K.partner[0].toUpperCase() + K.partner.slice(1), partnerSel));
    if (kind === 'po' || kind === 'so') hdr.append(field(kind === 'po' ? 'Deliver to' : 'Ship from', f.warehouse_id));
    if (kind === 'bill') hdr.append(field("Supplier's invoice no.", f.bill_no));
    hdr.append(field({ po: 'Order date', so: 'Order date', invoice: 'Invoice date', bill: 'Bill date' }[kind], f.date),
      field({ po: 'Expected', so: 'Requested delivery', invoice: 'Due date', bill: 'Due date' }[kind], f.date2, kind === 'invoice' || kind === 'bill' ? 'empty = from terms' : null));
    if (kind !== 'bill') hdr.append(field(kind === 'po' ? 'Supplier reference' : 'Customer reference', f.ref));
    hdr.append(field('Currency', f.currency), fxRow);
    if (kind === 'po' || kind === 'so') hdr.append(field('Payment terms (days)', f.terms), field('Incoterm', f.incoterm), field('Incoterm place', f.incoterm_place));
    if (kind === 'so') hdr.append(field('Carrier', f.carrier_id), h('div', { class: 'wide' }, field('Ship to', f.ship_to)));
    if (kind === 'invoice') hdr.append(h('div', { class: 'wide' }, field('Bill to', f.bill_to)));
    hdr.append(h('div', { style: { alignSelf: 'end', paddingBottom: '8px' } }, h('label', { class: 'check' }, f.incl, 'Prices include tax')),
      h('div', { class: 'wide' }, field('Notes', f.notes, 'printed on the document')));

    // lines
    const lines = (v.lines || []).map((l) => ({ ...l, product: l.product_id ? { id: l.product_id, sku: l.sku, name: l.description, uom: { symbol: l.uom }, packagings: [] } : null }));
    for (const l of lines) if (l.product_id) get(`/products/${l.product_id}`).then((p) => { l.product = p; renderLines(); });
    const tbody = h('tbody');
    const totals = h('div', { class: 'card kpi', style: { minWidth: '280px' } });
    const blank = () => ({ product: null, description: '', qty: '', packaging_id: '', unit_price: '', discount_pct: 0, tax_id: defaultTax?.id ?? '', tax_touched: false });
    const taxOf = (l) => activeTaxes.find((t) => String(t.id) === String(l.tax_id)) || taxList.find((t) => String(t.id) === String(l.tax_id));
    const decimals = () => curs.find((c) => c.code === f.currency.value)?.decimals ?? 2;

    function renderTotals() {
      let sub = 0, tax = 0, tot = 0;
      for (const l of lines) {
        if (!l.qty) continue;
        const r = priceLine(l, taxOf(l), f.incl.checked, decimals());
        sub += r.subtotal; tax += r.tax; tot += r.total;
      }
      const cur = f.currency.value;
      clear(totals, h('div', { class: 'row' }, h('span', { class: 'label grow' }, 'Subtotal'), h('span', { class: 'num' }, money(sub, null, cur))),
        h('div', { class: 'row' }, h('span', { class: 'label grow' }, app.settings.tax_label || 'Tax'), h('span', { class: 'num' }, money(tax, null, cur))),
        h('div', { class: 'row', style: { marginTop: '6px' } }, h('b', { class: 'grow' }, 'Total'), h('b', { class: 'num', style: { fontSize: '18px' } }, money(tot, null, cur))));
      tbody.querySelectorAll('[data-amount]').forEach((el, i) => {
        const l = lines.filter((x) => x.product || x.description || x.qty)[i];
        if (l) el.textContent = money(priceLine(l, taxOf(l), f.incl.checked, decimals())[f.incl.checked ? 'total' : 'subtotal'], null, cur);
      });
    }

    function renderLines() {
      clear(tbody);
      lines.forEach((l, i) => tbody.append(lineRow(l, i)));
      renderTotals();
    }

    function lineRow(l, i) {
      const picker = productPicker((p) => {
        const full = p; // the search result is the full product record
        l.product = full; l.product_id = full.id; l.description = full.name; l.packaging_id = '';
        const unitBase = K.side === 'sales' ? full.sale_price : (full.standard_cost ?? full.avg_cost);
        const rate = f.currency.value === base ? 1 : Number(f.fx.value || 1);
        l.unit_price = unitBase != null ? Math.round((unitBase / rate) * 10000) / 10000 : '';
        const own = K.side === 'sales' ? full.sales_tax_id : full.purchase_tax_id;
        if (own) l.tax_id = own;
        if (!l.qty) l.qty = 1;
        if (i === lines.length - 1) lines.push(blank());
        renderLines();
        setTimeout(() => tbody.children[i]?.querySelector('input[data-k=qty]')?.select(), 0);
      }, 'SKU or name (or leave empty for a text line)');
      picker.setLabel(l.product);
      const num = (key, w, attrs = {}) => {
        const el = h('input', { type: 'number', step: 'any', min: 0, value: l[key] ?? '', 'data-k': key, style: { width: w }, ...attrs });
        el.addEventListener('input', () => { l[key] = el.value; renderTotals(); });
        return el;
      };
      const desc = h('input', { value: l.description || '', placeholder: 'Description' });
      desc.addEventListener('input', () => { l.description = desc.value; });
      const unit = l.product?.packagings?.length
        ? select([{ value: '', label: l.product.uom.symbol }, ...l.product.packagings.map((k) => ({ value: k.id, label: `${k.name} (${qty(k.qty)})` }))], l.packaging_id ?? '')
        : h('span', { class: 'muted' }, l.product?.uom?.symbol || '—');
      if (unit.tagName === 'SELECT') unit.addEventListener('change', () => {
        const old = l.product.packagings.find((k) => String(k.id) === String(l.packaging_id))?.qty || 1;
        l.packaging_id = unit.value;
        const now = l.product.packagings.find((k) => String(k.id) === String(unit.value))?.qty || 1;
        if (l.unit_price !== '') l.unit_price = Math.round((Number(l.unit_price) / old) * now * 10000) / 10000;
        renderLines();
      });
      const taxSel = select([{ value: '', label: 'Default' }, ...activeTaxes.map((t) => ({ value: t.id, label: t.name }))], l.tax_id ?? '');
      taxSel.addEventListener('change', () => { l.tax_id = taxSel.value; l.tax_touched = true; renderTotals(); });
      const remove = h('button', { type: 'button', class: 'ghost del', title: 'Remove line', onclick: () => { lines.splice(i, 1); if (!lines.length) lines.push(blank()); renderLines(); } }, '✕');
      const show = l.product || l.description || l.qty;
      return h('tr',
        h('td', { style: { minWidth: '260px' } }, picker, show ? desc : null),
        h('td', unit), h('td', num('qty', '90px')), h('td', num('unit_price', '110px')), h('td', num('discount_pct', '70px', { max: 100 })),
        h('td', taxSel), h('td', { class: 'num', 'data-amount': show ? '1' : null }, ''), h('td', remove));
    }
    if (!lines.length || lines.at(-1).product || lines.at(-1).description) lines.push(blank());

    const save = h('button', { class: 'primary', type: 'submit' }, doc ? 'Save draft' : `Create ${K.one}`);
    const form = h('form', { class: 'stack' }, err, card('Details', hdr),
      card('Lines', h('div', { class: 'stack' },
        h('div', { class: 'table-wrap' }, h('table', { class: 't lines' },
          h('thead', h('tr', ['Product / description', 'Unit', 'Qty', 'Unit price', 'Disc. %', 'Tax', 'Amount', ''].map((x) => h('th', x)))), tbody)),
        h('div', { class: 'row' }, h('button', { type: 'button', class: 'small', onclick: () => { lines.push(blank()); renderLines(); } }, '+ Add line'),
          h('span', { class: 'grow' }), totals))),
      h('div', { class: 'actions' }, h('a', { class: 'btn', href: doc ? `#/${K.path}/${doc.id}` : `#/${K.path}` }, 'Cancel'), save));

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      busy(save, async () => {
        const ls = lines.filter((l) => l.product || l.description);
        if (!partnerSel.value) throw new Error(`Pick a ${K.partner}.`);
        if (!ls.length) throw new Error('Add at least one line.');
        ls.forEach((l, i) => { if (!(Number(l.qty) > 0)) throw new Error(`Line ${i + 1}: enter a quantity.`); });
        if ((kind === 'po' || kind === 'so') && ls.some((l) => !l.product)) throw new Error('Every order line needs a product.');
        const body = {
          [K.partnerKey]: Number(partnerSel.value), currency: f.currency.value, prices_include_tax: f.incl.checked, notes: f.notes.value,
          lines: ls.map((l) => ({ id: l.id || null, product_id: l.product?.id || null, description: l.description || '', qty: Number(l.qty),
            packaging_id: l.packaging_id ? Number(l.packaging_id) : null, unit_price: l.unit_price === '' ? null : Number(l.unit_price),
            discount_pct: Number(l.discount_pct || 0), tax_id: l.tax_id ? Number(l.tax_id) : null,
            ...(l.po_line_id ? { po_line_id: l.po_line_id } : {}), ...(l.so_line_id ? { so_line_id: l.so_line_id } : {}) })),
        };
        if (f.currency.value !== base && f.fx.value) body.fx_rate = Number(f.fx.value);
        if (kind === 'po' || kind === 'so') {
          Object.assign(body, { warehouse_id: Number(f.warehouse_id.value), order_date: f.date.value, incoterm: f.incoterm.value, incoterm_place: f.incoterm_place.value,
            payment_terms_days: f.terms.value === '' ? null : Number(f.terms.value) });
          body[kind === 'po' ? 'expected_date' : 'requested_date'] = f.date2.value || null;
          body[kind === 'po' ? 'supplier_ref' : 'customer_ref'] = f.ref.value;
        }
        if (kind === 'so') Object.assign(body, { ship_to: f.ship_to.value, carrier_id: f.carrier_id.value ? Number(f.carrier_id.value) : null });
        if (kind === 'invoice') Object.assign(body, { invoice_date: f.date.value, due_date: f.date2.value || null, customer_ref: f.ref.value, bill_to: f.bill_to.value });
        if (kind === 'bill') Object.assign(body, { bill_date: f.date.value, due_date: f.date2.value || null, supplier_invoice_no: f.bill_no.value });
        const saved = doc ? await patch(`${K.api}/${doc.id}`, body) : await post(K.api, body);
        toast(doc ? 'Draft saved.' : `${K.one[0].toUpperCase() + K.one.slice(1)} ${saved.number || 'draft'} created.`);
        go(`${K.path}/${saved.id}`);
      }, err);
    });
    form.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') e.preventDefault(); });
    clear(content, h('div', { class: 'crumbs' }, h('a', { href: `#/${K.path}` }, K.title), doc ? [' / ', h('a', { href: `#/${K.path}/${doc.id}` }, docNo(kind, doc))] : null),
      pageHead(doc ? `Edit ${docNo(kind, doc)}` : `New ${K.one}`), form);
    renderLines();
  };
}

// ---------------------------------------------------------------- shared view pieces

export function moneyLines(doc, extraCols = []) {
  const cur = doc.currency;
  return table([
    { label: 'Product', render: (l) => h('div', l.sku ? h('a', { class: 'sku', href: `#/products/${l.product_id}` }, l.sku) : null, h('div', { class: l.sku ? 'muted small' : '' }, l.description)) },
    { label: 'Qty', num: true, render: (l) => `${qty(l.qty)} ${l.packaging || l.uom || ''}` },
    { label: 'Unit price', num: true, render: (l) => money(l.unit_price, null, cur) },
    { label: 'Disc.', num: true, render: (l) => (l.discount_pct ? `${qty(l.discount_pct)}%` : '') },
    { label: 'Tax', render: (l) => l.tax_name },
    ...extraCols,
    { label: 'Amount', num: true, render: (l) => money(doc.prices_include_tax ? l.line_total : l.line_subtotal, null, cur) },
  ], doc.lines);
}

export function totalsBox(doc, extra = []) {
  const cur = doc.currency;
  const rows = [['Subtotal' + (doc.prices_include_tax ? ' (excl. tax)' : ''), money(doc.subtotal, null, cur)], [app.settings.tax_label || 'Tax', money(doc.tax_total, null, cur)],
    ['Total', money(doc.total, null, cur), true], ...extra];
  return h('div', { class: 'card kpi', style: { minWidth: '300px', marginLeft: 'auto' } },
    rows.map(([k, v, strong]) => h('div', { class: 'row', style: strong ? { marginTop: '6px' } : {} }, strong ? h('b', { class: 'grow' }, k) : h('span', { class: 'label grow' }, k),
      strong ? h('b', { class: 'num', style: { fontSize: '18px' } }, v) : h('span', { class: 'num' }, v))),
    doc.currency !== app.settings.currency ? h('div', { class: 'note' }, `1 ${doc.currency} = ${doc.fx_rate} ${app.settings.currency} · ${money(doc.total * doc.fx_rate)}`) : null);
}

export function pdfButton(url, label = 'PDF') {
  return h('a', { class: 'btn', href: url, target: '_blank', rel: 'noopener' }, label);
}

export function actionButton(label, fn, cls = '') {
  const b = h('button', { class: cls }, label);
  b.addEventListener('click', () => busy(b, fn));
  return b;
}
