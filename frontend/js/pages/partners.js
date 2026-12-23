import { get, patch, post } from '../api.js';
import { INCOTERMS, app, can, currencies, go, taxes } from '../state.js';
import { alertBox, busy, card, clear, date, debounce, field, h, money, pageHead, pager, select, statusBadge, table, toast } from '../ui.js';

export async function list(_p, content, query = {}) {
  const state = { q: '', role: query.role || '', page: 1, include_inactive: false };
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Name, code, email or tax ID' });
  const role = select([{ value: '', label: 'Customers and suppliers' }, { value: 'customer', label: 'Customers' }, { value: 'supplier', label: 'Suppliers' }], state.role);
  async function load() {
    const data = await get('/partners', state);
    clear(body, table([
      { label: 'Code', render: (p) => h('span', { class: 'mono' }, p.code) },
      { label: 'Name', render: (p) => h('div', h('b', p.name), p.contact_name ? h('div', { class: 'muted small' }, p.contact_name) : null) },
      { label: 'Type', render: (p) => [p.is_customer ? h('span', { class: 'badge info' }, 'Customer') : null, ' ', p.is_supplier ? h('span', { class: 'badge' }, 'Supplier') : null] },
      { label: 'Country', render: (p) => p.country || '—' },
      { label: 'Currency', render: (p) => p.currency || app.settings.currency },
      { label: 'Email', render: (p) => p.email || '—' },
    ], data.items, { onRow: (p) => go(`partners/${p.id}`), empty: 'No partners yet.' }), data.total > data.per_page ? pager(data, (n) => { state.page = n; load(); }) : null);
  }
  search.addEventListener('input', debounce(() => { state.q = search.value; state.page = 1; load(); }));
  role.addEventListener('change', () => { state.role = role.value; state.page = 1; load(); });
  const title = { customer: 'Customers', supplier: 'Suppliers' }[state.role] || 'Customers and suppliers';
  clear(content, pageHead(title, 'Who you buy from and sell to, with their terms, currency and tax details.',
    can('partners.edit') ? h('a', { class: 'btn primary', href: `#/partners/new${state.role ? `?role=${state.role}` : ''}` }, 'New partner') : null),
  h('section', { class: 'card' }, h('div', { class: 'filters' }, search, role), body));
  await load();
}

export async function detail({ id }, content) {
  const p = await get(`/partners/${id}`);
  const [orders, invoices] = await Promise.all([
    p.is_customer ? get('/sales-orders', { customer_id: id, status: 'open' }) : null,
    p.is_customer && can('finance.view') ? get('/invoices', { customer_id: id, status: 'open' }) : null,
  ]);
  const pos = p.is_supplier ? await get('/purchase-orders', { supplier_id: id, status: 'open' }) : null;
  const facts = h('dl', { class: 'facts' },
    h('dt', 'Code'), h('dd', h('span', { class: 'mono' }, p.code)),
    h('dt', app.settings.tax_id_label || 'Tax ID'), h('dd', p.tax_id || '—'),
    h('dt', 'Contact'), h('dd', [p.contact_name, p.email, p.phone].filter(Boolean).join(' · ') || '—'),
    h('dt', 'Billing address'), h('dd', { style: { whiteSpace: 'pre-line' } }, p.billing_address || '—'),
    h('dt', 'Shipping address'), h('dd', { style: { whiteSpace: 'pre-line' } }, p.shipping_address || '—'),
    h('dt', 'Country'), h('dd', p.country || '—'),
    h('dt', 'Currency'), h('dd', p.currency || `${app.settings.currency} (base)`),
    h('dt', 'Payment terms'), h('dd', p.payment_terms_days != null ? `${p.payment_terms_days} days` : 'Company default'),
    h('dt', 'Incoterm'), h('dd', [p.incoterm, p.incoterm_place].filter(Boolean).join(' ') || '—'),
    p.is_customer ? [h('dt', 'Credit limit'), h('dd', p.credit_limit != null ? money(p.credit_limit) : 'None')] : null,
    p.is_supplier ? [h('dt', 'Lead time'), h('dd', p.lead_time_days != null ? `${p.lead_time_days} days` : '—')] : null,
    p.notes ? [h('dt', 'Notes'), h('dd', p.notes)] : null);
  const bal = can('finance.view') ? h('div', { class: 'grid k2' },
    p.is_customer ? h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'They owe you'), h('div', { class: 'value' }, money(p.balance.receivable_base))) : null,
    p.is_supplier ? h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'You owe them'), h('div', { class: 'value' }, money(p.balance.payable_base))) : null) : null;
  const docTable = (rows, path, dateKey) => table([
    { label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number || 'Draft') },
    { label: 'Status', render: (r) => statusBadge(r.status) },
    { label: 'Date', render: (r) => date(r[dateKey]) },
    { label: 'Total', num: true, render: (r) => money(r.total, null, r.currency) },
  ], rows, { onRow: (r) => go(`${path}/${r.id}`), empty: 'None open.' });
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/partners' }, 'Partners'), ' / ', p.code),
    pageHead(p.name, [p.is_customer ? 'Customer' : null, p.is_supplier ? 'Supplier' : null].filter(Boolean).join(' and ') + (p.is_active ? '' : ' · inactive'),
      p.is_customer && can('sales.edit') ? h('a', { class: 'btn', href: `#/sales-orders/new?partner_id=${p.id}` }, 'New sales order') : null,
      p.is_supplier && can('purchase.edit') ? h('a', { class: 'btn', href: `#/purchase-orders/new?partner_id=${p.id}` }, 'New purchase order') : null,
      can('partners.edit') ? h('a', { class: 'btn primary', href: `#/partners/${p.id}/edit` }, 'Edit') : null),
    h('div', { class: 'stack' }, bal, h('div', { class: 'grid k2' }, card('Details', facts),
      h('div', { class: 'stack' },
        orders ? card('Open sales orders', docTable(orders.items, 'sales-orders', 'order_date')) : null,
        invoices ? card('Unpaid invoices', docTable(invoices.items, 'invoices', 'invoice_date')) : null,
        pos ? card('Open purchase orders', docTable(pos.items, 'purchase-orders', 'order_date')) : null))));
}

export async function edit({ id }, content, query = {}) {
  if (!can('partners.edit')) { clear(content, alertBox('bad', "Your role can't change partners.")); return; }
  const [p, curs, taxList] = await Promise.all([id ? get(`/partners/${id}`) : null, currencies(), taxes()]);
  const v = p || { is_customer: query.role !== 'supplier', is_supplier: query.role === 'supplier' };
  const t = (k, attrs = {}) => h('input', { value: v[k] ?? '', ...attrs });
  const f = {
    name: t('name'), code: t('code', { class: 'mono', placeholder: 'made for you when empty' }), tax_id: t('tax_id'),
    contact_name: t('contact_name'), email: t('email', { type: 'email' }), phone: t('phone'),
    billing_address: h('textarea', { rows: 3, value: v.billing_address || '' }), shipping_address: h('textarea', { rows: 3, value: v.shipping_address || '' }),
    country: t('country', { maxlength: 2, placeholder: 'e.g. SG' }),
    currency: select([{ value: '', label: `${app.settings.currency} (base)` }, ...curs.filter((c) => !c.is_base).map((c) => ({ value: c.code, label: c.code }))], v.currency || ''),
    payment_terms_days: t('payment_terms_days', { type: 'number', min: 0, placeholder: `${app.settings.payment_terms_days} (default)` }),
    tax_id_default: select([{ value: '', label: 'Normal tax' }, ...taxList.filter((x) => x.is_active).map((x) => ({ value: x.id, label: x.name }))], v.tax_id_default || ''),
    lead_time_days: t('lead_time_days', { type: 'number', min: 0 }), credit_limit: t('credit_limit', { type: 'number', min: 0, step: 'any' }),
    incoterm: select([{ value: '', label: 'None' }, ...INCOTERMS.map((x) => ({ value: x, label: x }))], v.incoterm || ''),
    incoterm_place: t('incoterm_place'), notes: h('textarea', { rows: 2, value: v.notes || '' }),
  };
  const isC = h('input', { type: 'checkbox', checked: v.is_customer });
  const isS = h('input', { type: 'checkbox', checked: v.is_supplier });
  const active = h('input', { type: 'checkbox', checked: p ? p.is_active : true });
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary', type: 'submit' }, p ? 'Save' : 'Create partner');
  const form = h('form', { class: 'stack' }, err,
    card('Who', h('div', { class: 'form-grid' }, h('div', { style: { gridColumn: 'span 2' } }, field('Name', f.name)), field('Code', f.code),
      h('div', { class: 'row', style: { alignSelf: 'end', paddingBottom: '8px' } }, h('label', { class: 'check' }, isC, 'Customer'), h('label', { class: 'check' }, isS, 'Supplier')),
      field(app.settings.tax_id_label || 'Tax ID', f.tax_id), field('Contact', f.contact_name), field('Email', f.email), field('Phone', f.phone),
      field('Country', f.country), h('div', { class: 'wide grid k2' }, field('Billing address', f.billing_address), field('Shipping address', f.shipping_address)))),
    card('Terms', h('div', { class: 'form-grid' }, field('Currency', f.currency), field('Payment terms (days)', f.payment_terms_days),
      field('Tax treatment', f.tax_id_default, 'e.g. zero-rated export or reverse charge'), field('Incoterm', f.incoterm), field('Incoterm place', f.incoterm_place),
      field('Credit limit', f.credit_limit, app.settings.currency), field('Lead time (days)', f.lead_time_days),
      h('div', { class: 'wide' }, field('Notes', f.notes)), p ? h('label', { class: 'check' }, active, 'Active') : null)),
    h('div', { class: 'actions' }, h('a', { class: 'btn', href: p ? `#/partners/${p.id}` : '#/partners' }, 'Cancel'), save));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(save, async () => {
      const n = (el) => (el.value === '' ? null : Number(el.value));
      const body = { name: f.name.value, is_customer: isC.checked, is_supplier: isS.checked, tax_id: f.tax_id.value, contact_name: f.contact_name.value,
        email: f.email.value, phone: f.phone.value, billing_address: f.billing_address.value, shipping_address: f.shipping_address.value,
        country: f.country.value, currency: f.currency.value || null, payment_terms_days: n(f.payment_terms_days), tax_id_default: n(f.tax_id_default),
        lead_time_days: n(f.lead_time_days), credit_limit: n(f.credit_limit), incoterm: f.incoterm.value || null, incoterm_place: f.incoterm_place.value, notes: f.notes.value };
      if (f.code.value) body.code = f.code.value;
      if (p) body.is_active = active.checked;
      const saved = p ? await patch(`/partners/${p.id}`, body) : await post('/partners', body);
      toast(p ? 'Saved.' : `${saved.name} added as ${saved.code}.`);
      go(`partners/${saved.id}`);
    }, err);
  });
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/partners' }, 'Partners')), pageHead(p ? `Edit ${p.name}` : 'New partner'), form);
  f.name.focus();
}
