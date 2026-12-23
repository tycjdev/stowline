import { get, patch, post } from '../api.js';
import { app, forget, warehouses } from '../state.js';
import {
  ICONS, ROLE_LABEL, ago, alertBox, busy, card, clear, confirmBox, dateTime, debounce, field, h, modal, num, pageHead, pager, select, setFormats,
  svg, table, toast,
} from '../ui.js';

const ROLE_HELP = {
  admin: 'Everything, including people, settings, approvals over the limit, API keys and the audit log.',
  warehouse: 'Receives, puts away, moves, picks, packs, ships, counts and adjusts stock; manages locations. Does not see costs or money.',
  purchasing: 'Products, suppliers, purchase orders, receiving, supplier bills and payments to suppliers; sees costs.',
  sales: 'Customers, sales orders, shipping, invoices, credit notes and customer payments. Does not see costs.',
  viewer: 'Reads everything, including costs and money, and changes nothing. For finance and management.',
};

function showTemp(name, temp) {
  modal('Temporary password', h('div', { class: 'stack' },
    h('p', { style: { margin: 0 } }, `Give this password to ${name} in person or by a private message. They'll choose their own when they first sign in.`),
    h('div', { class: 'row' }, h('code', { style: { fontSize: '16px', padding: '8px 12px', background: '#f3f6f8', borderRadius: '6px' } }, temp),
      h('button', { class: 'small', onclick: () => navigator.clipboard?.writeText(temp).then(() => toast('Copied.')) }, 'Copy')),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'This is the only time it is shown.')));
}

export async function users(_p, content) {
  const list = await get('/users');
  const add = () => {
    const f = { name: h('input'), email: h('input', { type: 'email' }),
      role: select(Object.entries(ROLE_LABEL).map(([value, label]) => ({ value, label })), 'warehouse') };
    const help = h('p', { class: 'muted small', style: { margin: 0 } }, ROLE_HELP.warehouse);
    f.role.addEventListener('change', () => { help.textContent = ROLE_HELP[f.role.value]; });
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Add person');
    const m = modal('Add a person', h('div', { class: 'stack' }, err, field('Name', f.name), field('Email', f.email), field('Role', f.role), help,
      h('p', { class: 'muted small', style: { margin: 0 } }, 'Stowline makes a temporary password for them.')), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      const r = await post('/users', { name: f.name.value, email: f.email.value, role: f.role.value });
      m.close();
      users(null, content);
      showTemp(r.user.name, r.temporary_password);
    }, err));
  };
  const whs = await warehouses();
  const editUser = (u) => {
    const role = select(Object.entries(ROLE_LABEL).map(([value, label]) => ({ value, label })), u.role);
    const name = h('input', { value: u.name });
    const active = h('input', { type: 'checkbox', checked: u.is_active });
    const whBoxes = whs.map((w) => [w.id, h('input', { type: 'checkbox', checked: (u.warehouse_ids || []).includes(w.id) })]);
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Save');
    const reset = h('button', {}, 'Reset password');
    const m = modal(u.email, h('div', { class: 'stack' }, err, field('Name', name), field('Role', role),
      h('label', { class: 'check' }, active, 'Account active (can sign in)'),
      whs.length > 1 ? field('Limit to these warehouses', h('div', { class: 'checks' }, whBoxes.map(([wid, b]) => h('label', { class: 'check' }, b, ' ', whs.find((w) => w.id === wid).code))), 'none ticked = all warehouses') : null),
    { actions: [reset, ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      await patch(`/users/${u.id}`, { name: name.value, role: role.value, is_active: active.checked, warehouse_ids: whBoxes.filter(([, b]) => b.checked).map(([wid]) => wid) });
      m.close(); toast('Saved.'); users(null, content);
    }, err));
    reset.addEventListener('click', () => busy(reset, async () => {
      const r = await patch(`/users/${u.id}`, { reset_password: true });
      m.close(); showTemp(u.name, r.temporary_password);
    }, err));
  };
  clear(content, pageHead('People', 'Who can sign in, and what their role lets them do. The server checks the role on every request.',
    h('button', { class: 'primary', onclick: add }, 'Add person')),
  h('div', { class: 'stack' },
    card(null, table([
      { label: 'Name', render: (u) => h('div', h('b', u.name), h('div', { class: 'muted small' }, u.email)) },
      { label: 'Role', render: (u) => ROLE_LABEL[u.role] },
      { label: 'Warehouses', render: (u) => (u.warehouse_ids?.length ? u.warehouse_ids.map((id) => whs.find((w) => w.id === id)?.code).join(', ') : 'All') },
      { label: 'Status', render: (u) => (u.is_active ? (u.must_change_password ? h('span', { class: 'badge warn' }, 'New password pending') : h('span', { class: 'badge ok' }, 'Active')) : h('span', { class: 'badge' }, 'Switched off')) },
      { label: 'Last sign-in', render: (u) => ago(u.last_login_at) },
      { label: '', render: (u) => h('button', { class: 'small', onclick: () => editUser(u) }, 'Edit') },
    ], list)),
    card('What each role can do', h('dl', { class: 'facts' }, Object.entries(ROLE_HELP).map(([r, t]) => [h('dt', ROLE_LABEL[r]), h('dd', t)])))));
}

const TAX_KIND = { standard: 'Standard rate', reduced: 'Reduced rate', zero: 'Zero-rated (0%)', exempt: 'Exempt', reverse_charge: 'Reverse charge' };

export async function settings(_p, content, query = {}) {
  const tabs = [['company', 'Company and documents'], ['taxes', 'Taxes'], ['currencies', 'Currencies'], ['numbering', 'Numbering'], ['carriers', 'Carriers'], ['rules', 'Rules']];
  const tab = tabs.some(([k]) => k === query.tab) ? query.tab : 'company';
  const body = h('div');
  clear(content, pageHead('Settings', 'Company details for documents, taxes, currencies, numbering and business rules.'),
    h('div', { class: 'stack' }, h('div', { class: 'tabs' }, tabs.map(([k, label]) => h('a', { class: `btn ${k === tab ? 'primary' : ''}`, href: `#/settings?tab=${k}` }, label))), body));
  await ({ company: companyTab, taxes: taxesTab, currencies: currenciesTab, numbering: numberingTab, carriers: carriersTab, rules: rulesTab })[tab](body);
}

async function saveSettings(data) {
  const out = await patch('/settings', data);
  Object.assign(app.settings, out);
  setFormats(out);
  const b = document.querySelector('.brand small');
  if (b) b.textContent = out.company_name;
  toast('Settings saved.');
  return out;
}

async function companyTab(body) {
  const [s, pre] = await Promise.all([get('/settings'), get('/presets')]);
  const countries = [{ value: '', label: 'Not set' }, ...pre.countries.map((c) => ({ value: c.code, label: c.name }))];
  const f = {
    company_name: h('input', { value: s.company_name }), legal_name: h('input', { value: s.legal_name || '' }),
    address: h('textarea', { rows: 3 }, s.address || ''), phone: h('input', { value: s.phone || '' }), email: h('input', { type: 'email', value: s.email || '' }),
    website: h('input', { value: s.website || '' }), country: select(countries, s.country || ''),
    tax_id_label: h('input', { value: s.tax_id_label || 'Tax ID' }), tax_id: h('input', { class: 'mono', value: s.tax_id || '' }),
    locale: select(pre.locales.map((x) => ({ value: x, label: `${x} · ${(1234567.89).toLocaleString(x)}` })), s.locale),
    date_format: select(pre.date_formats.map((x) => ({ value: x, label: x })), s.date_format),
    brand_color: h('input', { type: 'color', value: s.brand_color || '#2f5bea' }),
    doc_footer: h('textarea', { rows: 2, placeholder: 'Printed at the foot of every document' }, s.doc_footer || ''),
    bank_details: h('textarea', { rows: 3, placeholder: 'Printed on invoices, for customers paying by transfer' }, s.bank_details || ''),
    payment_terms_days: h('input', { type: 'number', min: 0, max: 365, value: s.payment_terms_days }),
  };
  let logo;
  const logoFile = h('input', { type: 'file', accept: 'image/png,image/jpeg' });
  const logoState = h('span', { class: 'muted small' }, s.has_logo ? 'A logo is set.' : 'No logo yet.');
  logoFile.addEventListener('change', () => {
    const file = logoFile.files[0];
    if (!file) return;
    if (file.size > 300000) { toast('Use an image under 300 KB.', true); logoFile.value = ''; return; }
    const r = new FileReader();
    r.onload = () => { logo = r.result; clear(logoState, h('img', { src: logo, alt: 'New logo', style: { maxHeight: '48px', verticalAlign: 'middle' } }), ' Save to use it.'); };
    r.readAsDataURL(file);
  });
  const removeLogo = h('button', { type: 'button', class: 'ghost', onclick: () => { logo = ''; clear(logoState, 'The logo will be removed when you save.'); } }, 'Remove logo');
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary', type: 'submit' }, 'Save');
  const form = h('form', { class: 'stack' }, err,
    card('Company', h('div', { class: 'form-grid' }, field('Trading name', f.company_name), field('Legal name', f.legal_name, 'if different'),
      field('Country', f.country), field('Address', f.address), field('Phone', f.phone), field('Email', f.email), field('Website', f.website),
      field('Tax ID label', f.tax_id_label, 'what your country calls it, like VAT number, TIN, GSTIN or ABN'), field('Tax ID', f.tax_id))),
    card('Documents', h('div', { class: 'form-grid' }, field('Numbers look like', f.locale), field('Dates look like', f.date_format),
      field('Brand colour', f.brand_color), field('Logo', h('div', { class: 'stack' }, logoFile, h('div', { class: 'row', style: { gap: '8px' } }, logoState, s.has_logo ? removeLogo : null))),
      field('Default payment terms (days)', f.payment_terms_days), field('Bank details', f.bank_details), field('Footer', f.doc_footer))),
    h('div', { class: 'actions' }, save));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(save, async () => {
      const data = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
      data.payment_terms_days = Number(data.payment_terms_days);
      if (logo !== undefined) data.logo_data = logo;
      await saveSettings(data);
      companyTab(body);
    }, err);
  });
  clear(body, form);
}

async function rulesTab(body) {
  const s = await get('/settings');
  const f = {
    default_costing: select([{ value: 'fifo', label: 'FIFO (first in, first out)' }, { value: 'average', label: 'Weighted average' }], s.default_costing),
    expiry_warning_days: h('input', { type: 'number', min: 0, max: 3650, value: s.expiry_warning_days }),
    gs1_company_prefix: h('input', { value: s.gs1_company_prefix || '', class: 'mono', placeholder: 'From your GS1 member organisation' }),
    prices_include_tax: h('input', { type: 'checkbox', checked: s.prices_include_tax }),
    tax_label: h('input', { value: s.tax_label || 'Tax' }),
    po_approval_limit: h('input', { type: 'number', min: 0, step: 'any', value: s.po_approval_limit ?? '', placeholder: 'No limit' }),
    match_qty_tolerance_pct: h('input', { type: 'number', min: 0, max: 100, step: 'any', value: s.match_qty_tolerance_pct }),
    match_price_tolerance_pct: h('input', { type: 'number', min: 0, max: 100, step: 'any', value: s.match_price_tolerance_pct }),
  };
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary', type: 'submit' }, 'Save');
  const form = h('form', { class: 'stack' }, err,
    card('Inventory', h('div', { class: 'form-grid' }, field('Costing for new products', f.default_costing), field('Warn about expiry (days ahead)', f.expiry_warning_days),
      field('GS1 company prefix', f.gs1_company_prefix, 'used to build SSCCs for shipping labels'))),
    card('Tax', h('div', { class: 'form-grid' }, field('Tax name on documents', f.tax_label, 'VAT, GST, Sales tax…'),
      h('label', { class: 'check' }, f.prices_include_tax, ' Prices I type include tax (usual for VAT and GST countries)'))),
    card('Purchasing', h('div', { class: 'form-grid' }, field(`Orders above this need an admin's approval (${app.settings.currency})`, f.po_approval_limit),
      field('Quantity tolerance for matching bills (%)', f.match_qty_tolerance_pct), field('Price tolerance for matching bills (%)', f.match_price_tolerance_pct))),
    h('div', { class: 'actions' }, save));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(save, async () => {
      await saveSettings({ default_costing: f.default_costing.value, expiry_warning_days: Number(f.expiry_warning_days.value), gs1_company_prefix: f.gs1_company_prefix.value,
        prices_include_tax: f.prices_include_tax.checked, tax_label: f.tax_label.value,
        po_approval_limit: f.po_approval_limit.value === '' ? null : Number(f.po_approval_limit.value),
        match_qty_tolerance_pct: Number(f.match_qty_tolerance_pct.value), match_price_tolerance_pct: Number(f.match_price_tolerance_pct.value) });
    }, err);
  });
  clear(body, form);
}

async function taxesTab(body) {
  forget('taxes');
  const list = await get('/taxes');
  const edit = (t) => {
    const f = { name: h('input', { value: t?.name || '' }), rate: h('input', { type: 'number', min: 0, max: 99.99, step: 'any', value: t?.rate ?? '' }),
      kind: select(Object.entries(TAX_KIND).map(([value, label]) => ({ value, label })), t?.kind || 'standard'),
      applies_to: select([{ value: 'both', label: 'Sales and purchases' }, { value: 'sales', label: 'Sales only' }, { value: 'purchases', label: 'Purchases only' }], t?.applies_to || 'both'),
      is_default_sales: h('input', { type: 'checkbox', checked: !!t?.is_default_sales }), is_default_purchases: h('input', { type: 'checkbox', checked: !!t?.is_default_purchases }),
      note: h('input', { value: t?.note || '', placeholder: 'Printed on the invoice, like the legal basis for an exemption' }),
      is_active: h('input', { type: 'checkbox', checked: t ? t.is_active : true }) };
    const rateField = field('Rate (%)', f.rate);
    const sync = () => { rateField.hidden = !['standard', 'reduced'].includes(f.kind.value); };
    f.kind.addEventListener('change', sync); sync();
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Save');
    const m = modal(t ? t.name : 'Add a tax', h('div', { class: 'stack' }, err, h('div', { class: 'form-grid' }, field('Name', f.name), field('Kind', f.kind), rateField, field('Applies to', f.applies_to), field('Note', f.note)),
      h('label', { class: 'check' }, f.is_default_sales, ' Default for sales'), h('label', { class: 'check' }, f.is_default_purchases, ' Default for purchases'),
      h('label', { class: 'check' }, f.is_active, ' In use')), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      const data = { name: f.name.value, kind: f.kind.value, rate: Number(f.rate.value || 0), applies_to: f.applies_to.value, note: f.note.value,
        is_default_sales: f.is_default_sales.checked, is_default_purchases: f.is_default_purchases.checked, is_active: f.is_active.checked };
      if (t) await patch(`/taxes/${t.id}`, data); else await post('/taxes', data);
      m.close(); toast('Saved.'); taxesTab(body);
    }, err));
  };
  clear(body, card('Taxes', h('div', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'VAT, GST or sales tax rates for your country. A product or customer can pick its own tax, otherwise the default is used. Changing a rate does not change documents already made.'),
    table([{ label: 'Name', render: (t) => h('b', t.name) }, { label: 'Kind', render: (t) => TAX_KIND[t.kind] }, { label: 'Rate', num: true, render: (t) => `${num(t.rate, 2)}%` },
      { label: 'Applies to', key: 'applies_to' }, { label: 'Default', render: (t) => [t.is_default_sales ? 'sales' : null, t.is_default_purchases ? 'purchases' : null].filter(Boolean).join(', ') || '' },
      { label: '', render: (t) => (t.is_active ? '' : h('span', { class: 'badge' }, 'Not in use')) },
      { label: '', render: (t) => h('button', { class: 'small', onclick: () => edit(t) }, 'Edit') }], list, { empty: 'No taxes yet. Add one if you charge tax.' }),
    h('div', h('button', { class: 'primary', onclick: () => edit(null) }, 'Add a tax')))));
}

async function currenciesTab(body) {
  forget('currencies');
  const [list, pre] = await Promise.all([get('/currencies'), get('/presets')]);
  const have = new Set(list.map((c) => c.code));
  const add = select(pre.currencies.filter((c) => !have.has(c.code)).map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })), '');
  const addRate = h('input', { type: 'number', min: 0, step: 'any', placeholder: `1 unit = ? ${app.settings.currency}` });
  const addBtn = h('button', { class: 'primary' }, 'Add currency');
  addBtn.addEventListener('click', () => busy(addBtn, async () => { await post('/currencies', { code: add.value, rate: Number(addRate.value) }); currenciesTab(body); }));
  const base = select(pre.currencies.map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })), app.settings.currency);
  const baseBtn = h('button', {}, 'Change base currency');
  baseBtn.addEventListener('click', () => busy(baseBtn, async () => {
    if (!(await confirmBox('Change the base currency?', 'This is only possible before any stock is booked. Other currencies are removed and need to be added again.', 'Change', true))) return;
    const out = await post('/currencies/base', { code: base.value });
    Object.assign(app.settings, out); setFormats(out); toast(`Base currency is now ${out.currency}.`); currenciesTab(body);
  }));
  const rateInput = (c) => {
    if (c.is_base) return h('span', { class: 'muted' }, 'Base');
    const i = h('input', { type: 'number', min: 0, step: 'any', value: c.rate, style: { width: '120px' } });
    i.addEventListener('change', async () => { try { await patch(`/currencies/${c.code}`, { rate: Number(i.value) }); toast(`${c.code} rate saved.`); } catch (e) { toast(e.message, true); } });
    return i;
  };
  clear(body, h('div', { class: 'stack' }, card('Currencies', h('div', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, `Stock values, reports and aging are kept in ${app.settings.currency}. Each order, invoice and bill keeps the rate it was made with.`),
    table([{ label: 'Code', render: (c) => h('b', { class: 'mono' }, c.code) }, { label: 'Name', key: 'name' }, { label: 'Decimals', num: true, key: 'decimals' },
      { label: `1 unit in ${app.settings.currency}`, num: true, render: rateInput }, { label: 'Updated', render: (c) => (c.updated_at ? ago(c.updated_at) : '—') },
      { label: '', render: (c) => (c.is_base ? '' : h('button', { class: 'small', onclick: async () => { await patch(`/currencies/${c.code}`, { is_active: !c.is_active }); currenciesTab(body); } }, c.is_active ? 'Stop using' : 'Use again')) }], list),
    h('div', { class: 'row', style: { gap: '8px', flexWrap: 'wrap', alignItems: 'flex-end' } }, field('Add', add), field('Rate', addRate), addBtn))),
  card('Base currency', h('div', { class: 'row', style: { gap: '8px', alignItems: 'flex-end', flexWrap: 'wrap' } }, field('Base currency', base), baseBtn))));
}

async function numberingTab(body) {
  const list = await get('/doc-series');
  const rows = list.map((s) => {
    const f = { prefix: h('input', { class: 'mono', value: s.prefix, style: { width: '130px' } }), padding: h('input', { type: 'number', min: 1, max: 10, value: s.padding, style: { width: '60px' } }),
      next_number: h('input', { type: 'number', min: 1, value: s.next_number, style: { width: '100px' } }), yearly_reset: h('input', { type: 'checkbox', checked: s.yearly_reset }) };
    const ex = h('span', { class: 'mono' }, s.example);
    const save = h('button', { class: 'small' }, 'Save');
    save.addEventListener('click', () => busy(save, async () => {
      const out = await patch(`/doc-series/${s.doc_type}`, { prefix: f.prefix.value, padding: Number(f.padding.value), next_number: Number(f.next_number.value), yearly_reset: f.yearly_reset.checked });
      ex.textContent = out.example; toast(`${s.label}: next is ${out.example}.`);
    }));
    return { s, f, ex, save };
  });
  clear(body, card('Document numbering', h('div', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'Use {YYYY} or {YY} in a prefix for the year. Numbers only move forward, so posted invoices never leave a gap or repeat.'),
    table([{ label: 'Documents', render: (r) => h('b', r.s.label) }, { label: 'Prefix', render: (r) => r.f.prefix }, { label: 'Digits', render: (r) => r.f.padding },
      { label: 'Next number', render: (r) => r.f.next_number }, { label: 'Restart each year', render: (r) => r.f.yearly_reset },
      { label: 'Next looks like', render: (r) => r.ex }, { label: '', render: (r) => r.save }], rows))));
}

async function carriersTab(body) {
  forget('carriers');
  const list = await get('/carriers');
  const edit = (c) => {
    const name = h('input', { value: c?.name || '' });
    const url = h('input', { value: c?.tracking_url || '', placeholder: 'https://carrier.example/track?n={tracking}' });
    const active = h('input', { type: 'checkbox', checked: c ? c.is_active : true });
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Save');
    const m = modal(c ? c.name : 'Add a carrier', h('div', { class: 'stack' }, err, field('Name', name), field('Tracking link', url, '{tracking} is replaced by the tracking number'),
      h('label', { class: 'check' }, active, ' In use')), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      const data = { name: name.value, tracking_url: url.value, is_active: active.checked };
      if (c) await patch(`/carriers/${c.id}`, data); else await post('/carriers', data);
      m.close(); carriersTab(body);
    }, err));
  };
  clear(body, card('Carriers', h('div', { class: 'stack' },
    table([{ label: 'Name', render: (c) => h('b', c.name) }, { label: 'Tracking link', render: (c) => h('span', { class: 'mono small' }, c.tracking_url || '—') },
      { label: '', render: (c) => (c.is_active ? '' : h('span', { class: 'badge' }, 'Not in use')) },
      { label: '', render: (c) => h('button', { class: 'small', onclick: () => edit(c) }, 'Edit') }], list, { empty: 'No carriers yet.' }),
    h('div', h('button', { class: 'primary', onclick: () => edit(null) }, 'Add a carrier')))));
}

export async function audit(_p, content) {
  const state = { q: '', entity: '', date_from: '', date_to: '', page: 1 };
  const body = h('div');
  const search = h('input', { type: 'search', placeholder: 'Search what happened or who' });
  const entity = select([{ value: '', label: 'Everything' }, ...['operation', 'product', 'warehouse', 'location', 'category', 'partner', 'purchase_order', 'bill', 'sales_order', 'shipment', 'invoice', 'payment', 'return', 'count', 'api_key', 'webhook', 'user', 'settings'].map((x) => ({ value: x, label: (x[0].toUpperCase() + x.slice(1)).replaceAll('_', ' ') }))], '');
  const from = h('input', { type: 'date', 'aria-label': 'From date' });
  const to = h('input', { type: 'date', 'aria-label': 'To date' });
  const showChanges = (e) => modal('What changed', table([
    { label: 'Field', render: ([k]) => k.replaceAll('_', ' ') },
    { label: 'Before', render: ([, v]) => h('span', { class: 'mono small' }, JSON.stringify(v[0])) },
    { label: 'After', render: ([, v]) => h('span', { class: 'mono small' }, JSON.stringify(v[1])) },
  ], Object.entries(e.changes)), { wide: true });
  async function load() {
    const data = await get('/audit', state);
    clear(body, table([
      { label: 'When', render: (e) => dateTime(e.at), cls: 'nowrap small' },
      { label: 'Who', render: (e) => e.user || 'System' },
      { label: 'What', render: (e) => h('div', e.summary, e.changes ? h('button', { class: 'ghost small', onclick: () => showChanges(e) }, 'details') : null) },
      { label: 'Record', render: (e) => h('span', { class: 'muted small' }, `${e.entity}${e.entity_id ? ' #' + e.entity_id : ''}`) },
      { label: 'From', render: (e) => h('span', { class: 'muted small mono' }, e.ip || '') },
    ], data.items, { empty: 'Nothing recorded yet.' }), data.total > data.per_page ? pager(data, (p) => { state.page = p; load(); }) : null);
  }
  const reload = () => { state.page = 1; load(); };
  search.addEventListener('input', debounce(() => { state.q = search.value; reload(); }));
  entity.addEventListener('change', () => { state.entity = entity.value; reload(); });
  from.addEventListener('change', () => { state.date_from = from.value; reload(); });
  to.addEventListener('change', () => { state.date_to = to.value; reload(); });
  clear(content, pageHead('Audit log', 'Who did what and when: sign-ins, every posted operation and every change to products, places, people and settings.'),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, entity, from, to), body));
  await load();
}

function passwordForm(onDone, intro) {
  const cur = h('input', { type: 'password', autocomplete: 'current-password' });
  const nw = h('input', { type: 'password', autocomplete: 'new-password', minlength: 10 });
  const again = h('input', { type: 'password', autocomplete: 'new-password' });
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary', type: 'submit' }, 'Change password');
  const form = h('form', { class: 'stack' }, intro, err, field('Current password', cur), field('New password', nw, 'at least 10 characters'),
    field('New password again', again), h('div', { class: 'actions' }, save));
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(save, async () => {
      if (nw.value !== again.value) throw new Error("The two new passwords don't match.");
      const r = await post('/auth/password', { current: cur.value, new: nw.value });
      app.user = r.user;
      toast('Password changed.');
      onDone();
    }, err);
  });
  return form;
}

export async function account(_p, content) {
  const u = app.user;
  const name = h('input', { value: u.name });
  const saveName = h('button', {}, 'Save name');
  saveName.addEventListener('click', () => busy(saveName, async () => { app.user = await patch('/me', { name: name.value }); toast('Saved.'); }));
  clear(content, pageHead('My account', `${u.email} · ${ROLE_LABEL[u.role]}`),
    h('div', { class: 'grid k2' },
      card('Profile', h('div', { class: 'stack' }, field('Name', name), h('div', { class: 'actions' }, saveName),
        h('p', { class: 'muted small', style: { margin: 0 } }, ROLE_HELP[u.role]))),
      card('Password', passwordForm(() => account(null, content)))));
}

export function forcePassword(root, restart) {
  clear(root, h('div', { class: 'auth solo' }, h('div', { class: 'box' },
    h('div', { class: 'brand' }, svg(ICONS.logo), 'Stowline'),
    passwordForm(() => restart(), h('p', { style: { margin: 0 } }, `Welcome, ${app.user.name}. Choose your own password to continue.`)))));
}
