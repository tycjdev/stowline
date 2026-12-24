import { del, get, post } from '../api.js';
import { app, can, go, partnersOf, payMethod, PAY_METHODS } from '../state.js';
import {
  alertBox, askText, busy, card, clear, confirmBox, date, factsWide, field, h, modal, money, pageHead, pager, qty, select, statusBadge, table, todayISO, toast,
} from '../ui.js';
import { actionButton, moneyLines, pdfButton, totalsBox } from './docs.js';
import { payDialog } from './purchasing.js';

const INV_STATUS = { draft: 'Draft', posted: 'Posted', partial: 'Part paid', paid: 'Paid', cancelled: 'Cancelled' };

export async function invoiceDetail({ id }, content) {
  const inv = await get(`/invoices/${id}`);
  const reload = () => invoiceDetail({ id }, content);
  const credit = inv.kind === 'credit_note';
  const label = credit ? 'Credit note' : 'Invoice';
  const btns = [pdfButton(`/api/documents/invoice/${inv.id}.pdf`, inv.status === 'draft' ? 'Preview PDF' : 'PDF')];
  if (inv.status === 'draft' && can('invoice.edit')) {
    btns.push(h('a', { class: 'btn', href: `#/invoices/${inv.id}/edit` }, 'Edit'),
      actionButton('Delete draft', async () => {
        if (!(await confirmBox(`Delete this draft ${label.toLowerCase()}?`, 'Drafts have no number yet, so the sequence stays unbroken.', 'Delete', true))) return;
        await del(`/invoices/${inv.id}`); go('invoices');
      }, 'danger'),
      actionButton(`Post ${label.toLowerCase()}`, async () => {
        if (!(await confirmBox(`Post this ${label.toLowerCase()}?`, `It gets the next number in the sequence and can't be changed after that. Mistakes are corrected with a ${credit ? 'new invoice' : 'credit note'}.`, 'Post'))) return;
        const r = await post(`/invoices/${inv.id}/post`); toast(`${r.number} posted.`); reload();
      }, 'primary'));
  }
  if (!credit && ['posted', 'partial'].includes(inv.status) && can('payments.edit')) btns.push(h('button', { class: 'primary', onclick: () => payDialog('in', inv, reload) }, 'Record payment'));
  if (!credit && ['posted', 'partial', 'paid'].includes(inv.status) && can('invoice.edit')) btns.push(h('button', { onclick: () => creditDialog(inv) }, 'Credit note'));
  if (credit && ['posted', 'partial'].includes(inv.status) && can('payments.edit')) btns.push(h('button', { class: 'primary', onclick: () => applyCreditDialog(inv, reload) }, 'Apply to an invoice'));

  const facts = h('dl', { class: 'facts' },
    h('dt', 'Customer'), h('dd', h('a', { href: `#/partners/${inv.customer_id}` }, inv.customer)),
    inv.customer_tax_id ? [h('dt', 'Customer tax ID'), h('dd', inv.customer_tax_id)] : null,
    h('dt', 'Bill to'), h('dd', { style: { whiteSpace: 'pre-line' } }, inv.bill_to || '—'),
    h('dt', 'Date'), h('dd', date(inv.invoice_date)), !credit ? [h('dt', 'Due'), h('dd', date(inv.due_date), inv.overdue_days ? h('span', { class: 'badge bad', style: { marginLeft: '6px' } }, `${inv.overdue_days} days overdue`) : null)] : null,
    h('dt', 'Order'), h('dd', inv.sales_order_id ? h('a', { href: `#/sales-orders/${inv.sales_order_id}` }, inv.order_number) : '—'),
    inv.shipment_id ? [h('dt', 'Shipment'), h('dd', h('a', { href: `#/shipments/${inv.shipment_id}` }, 'View shipment'))] : null,
    inv.customer_ref ? [h('dt', 'Customer PO'), h('dd', inv.customer_ref)] : null,
    credit ? [h('dt', 'Credits'), h('dd', inv.credit_for_id ? h('a', { href: `#/invoices/${inv.credit_for_id}` }, inv.credit_for_number) : '—'), h('dt', 'Reason'), h('dd', inv.reason || '—')] : null,
    h('dt', credit ? 'Used' : 'Paid'), h('dd', money(inv.amount_paid, null, inv.currency)),
    h('dt', credit ? 'Credit left' : 'Still to pay'), h('dd', h('b', money(inv.open, null, inv.currency))));
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/invoices' }, 'Invoices'), ' / ', inv.number || 'Draft'),
    pageHead(inv.number || `Draft ${label.toLowerCase()}`, h('span', statusBadge(inv.status, INV_STATUS[inv.status]), ' ', credit ? h('span', { class: 'badge warn' }, 'Credit note') : null, ' ', inv.customer), ...btns),
    h('div', { class: 'stack' },
      inv.status === 'draft' ? alertBox('info', `This is a draft. It gets its number when you post it, so the ${label.toLowerCase()} numbers have no gaps.`) : null,
      card('Lines', h('div', { class: 'stack' }, moneyLines(inv), totalsBox(inv))), card('Details', factsWide(facts)),
      h('div', { class: 'grid k2' },
        card(credit ? 'Applied' : 'Payments', table([{ label: 'Number', render: (p) => h('span', { class: 'mono' }, p.number) }, { label: 'Date', render: (p) => date(p.date) },
          { label: 'How', render: (p) => payMethod(p.method) }, { label: 'Reference', render: (p) => p.reference || '—' },
          { label: 'Amount', num: true, render: (p) => money(p.amount, null, inv.currency) }], inv.payments, { empty: credit ? 'Not applied yet.' : 'No payments yet.' })),
        !credit ? card('Credit notes', table([{ label: 'Number', render: (c) => h('a', { class: 'mono', href: `#/invoices/${c.id}` }, c.number || 'Draft') },
          { label: 'Status', render: (c) => statusBadge(c.status, INV_STATUS[c.status]) }, { label: 'Total', num: true, render: (c) => money(c.total, null, inv.currency) }],
        inv.credit_notes, { empty: 'None.' })) : null)));
}

function creditDialog(inv) {
  const reason = h('input', { placeholder: 'Returned goods, price correction…' });
  const whole = h('input', { type: 'checkbox', checked: true });
  const qtys = inv.lines.map((l) => ({ l, input: h('input', { type: 'number', min: 0, max: l.qty, step: 'any', value: 0, style: { width: '90px' } }) }));
  const part = h('table', { class: 't lines' }, h('tbody', qtys.map(({ l, input }) => h('tr', h('td', h('b', l.sku || ''), ' ', l.description), h('td', { class: 'num muted' }, `of ${qty(l.qty)}`), h('td', input)))));
  const sync = () => { part.hidden = whole.checked; };
  whole.addEventListener('change', sync); sync();
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Create draft');
  const m = modal(`Credit note for ${inv.number}`, h('div', { class: 'stack' }, err, field('Reason (printed on the credit note)', reason),
    h('label', { class: 'check' }, whole, inv.credit_notes?.length ? ' Credit everything not credited yet' : ' Credit the whole invoice'), part), { wide: true, actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    if (!reason.value.trim()) throw new Error('Give a reason. It is printed on the credit note.');
    const lines = whole.checked ? null : qtys.filter((x) => Number(x.input.value) > 0).map((x) => ({ invoice_line_id: x.l.id, qty: Number(x.input.value) }));
    if (lines && !lines.length) throw new Error('Enter what to credit.');
    const cn = await post(`/invoices/${inv.id}/credit-note`, { reason: reason.value, lines });
    m.close();
    go(`invoices/${cn.id}`);
  }, err));
}

async function applyCreditDialog(cn, after) {
  const open = await get('/invoices', { customer_id: cn.customer_id, status: 'open', kind: 'invoice' });
  const choices = open.items.filter((i) => i.currency === cn.currency);
  const err = alertBox('bad'); err.hidden = true;
  if (!choices.length) { toast(`${cn.customer} has no open invoice in ${cn.currency}.`, true); return; }
  const pick = select(choices.map((i) => ({ value: i.id, label: `${i.number} · due ${date(i.due_date)} · open ${money(i.open, null, i.currency)}` })), choices[0].id);
  const amount = h('input', { type: 'number', min: 0, step: 'any', value: Math.min(cn.open, choices[0].open) });
  pick.addEventListener('change', () => { amount.value = Math.min(cn.open, choices.find((i) => String(i.id) === pick.value).open); });
  const ok = h('button', { class: 'primary' }, 'Apply');
  const m = modal(`Apply ${cn.number}`, h('div', { class: 'stack' }, err, field('Invoice', pick), field(`Amount (${cn.currency})`, amount)), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    await post(`/invoices/${cn.id}/apply-credit`, { invoice_id: Number(pick.value), amount: Number(amount.value) });
    m.close(); toast('Credit applied.'); after();
  }, err));
}

// ---------------------------------------------------------------- payments

export async function payments(_p, content, query = {}) {
  const state = { direction: query.direction || '', page: 1 };
  const body = h('div');
  const dir = select([{ value: '', label: 'Money in and out' }, { value: 'in', label: 'Received from customers' }, { value: 'out', label: 'Paid to suppliers' }], state.direction);
  async function load() {
    const data = await get('/payments', state);
    clear(body, table([
      { label: 'Number', render: (p) => h('span', { class: 'mono' }, p.number) }, { label: 'Date', render: (p) => date(p.date) },
      { label: 'Direction', render: (p) => h('span', { class: `badge ${p.direction === 'in' ? 'ok' : 'info'}` }, p.direction === 'in' ? 'In' : 'Out') },
      { label: 'Customer / supplier', render: (p) => h('a', { href: `#/partners/${p.partner_id}` }, p.partner) },
      { label: 'How', render: (p) => payMethod(p.method) }, { label: 'Reference', render: (p) => p.reference || '—' },
      { label: 'Left to use', num: true, render: (p) => (Number(p.unallocated) ? money(p.unallocated, null, p.currency) : '') },
      { label: 'Amount', num: true, render: (p) => (p.voided_at ? h('s', { class: 'muted' }, money(p.amount, null, p.currency)) : money(p.amount, null, p.currency)) },
      { label: '', render: (p) => (p.voided_at ? h('span', { class: 'badge', title: p.void_reason || '' }, 'Voided') : can('payments.edit') ? h('div', { class: 'row', style: { gap: '6px', justifyContent: 'flex-end' } },
        Number(p.unallocated) ? act('Use', () => usePayment(p, load)) : null, act('Void', () => voidPayment(p, load))) : '') }], data.items, { empty: 'No payments yet.' }),
    data.total > data.per_page ? pager(data, (pg) => { state.page = pg; load(); }) : null);
  }
  dir.addEventListener('change', () => { state.direction = dir.value; state.page = 1; load(); });
  clear(content, pageHead('Payments', 'Money received and paid. Without a pick, a payment settles the oldest open documents first.',
    can('payments.edit') ? h('button', { class: 'primary', onclick: () => newPayment(load) }, 'Record payment') : null),
  h('section', { class: 'card' }, h('div', { class: 'filters' }, dir), body));
  await load();
}

const act = (label, fn) => { const b = actionButton(label, fn); b.classList.add('small'); return b; };

async function voidPayment(p, after) {
  const reason = await askText(`Void ${p.number}?`, 'Reason', { okLabel: 'Void payment', placeholder: 'Typed twice, wrong customer…',
    text: `${money(p.amount, null, p.currency)} ${p.direction === 'in' ? 'from' : 'to'} ${p.partner} no longer counts, and what it paid is open again. The payment stays on the list as voided.` });
  if (reason === null) return;
  await post(`/payments/${p.id}/void`, { reason });
  toast(`${p.number} voided.`);
  after();
}

async function usePayment(p, after) {
  const word = p.direction === 'in' ? 'invoice' : 'bill';
  const data = await get(`/${word}s`, { [p.direction === 'in' ? 'customer_id' : 'supplier_id']: p.partner_id, status: 'open', ...(p.direction === 'in' ? { kind: 'invoice' } : {}) });
  const open = data.items.filter((d) => d.currency === p.currency && !d.on_hold);
  if (!open.length) { toast(`${p.partner} has no open ${word} in ${p.currency}.`, true); return; }
  const pick = select(open.map((d) => ({ value: d.id, label: `${d.number} · due ${date(d.due_date)} · open ${money(d.open, null, d.currency)}` })), open[0].id);
  const amount = h('input', { type: 'number', min: 0, step: 'any', value: Math.min(p.unallocated, open[0].open) });
  pick.addEventListener('change', () => { amount.value = Math.min(p.unallocated, open.find((d) => String(d.id) === pick.value).open); });
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Use payment');
  const m = modal(`Use ${p.number}`, h('div', { class: 'stack' }, err, h('p', { style: { margin: 0 } }, `${money(p.unallocated, null, p.currency)} is left of this payment.`),
    field(word[0].toUpperCase() + word.slice(1), pick), field(`Amount (${p.currency})`, amount)), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    await post(`/payments/${p.id}/allocate`, { [`${word}_id`]: Number(pick.value), amount: Number(amount.value) });
    m.close(); toast('Payment used.'); after();
  }, err));
}

async function newPayment(after) {
  const dir = select([{ value: 'in', label: 'Received from a customer' }, { value: 'out', label: 'Paid to a supplier' }], 'in');
  const partner = h('select');
  async function fill() {
    const list = await partnersOf(dir.value === 'in' ? 'customer' : 'supplier');
    clear(partner, list.map((p) => h('option', { value: p.id }, `${p.name} (${p.currency || app.settings.currency})`)));
    cur.value = list[0]?.currency || app.settings.currency;
  }
  const amount = h('input', { type: 'number', min: 0, step: 'any' });
  const cur = h('input', { class: 'mono', maxlength: 3, style: { width: '80px' } });
  const dt = h('input', { type: 'date', value: todayISO() });
  const method = select(PAY_METHODS.map((x) => ({ value: x, label: payMethod(x) })), 'bank');
  const ref = h('input');
  dir.addEventListener('change', fill);
  partner.addEventListener('change', async () => { const list = await partnersOf(dir.value === 'in' ? 'customer' : 'supplier'); cur.value = list.find((p) => String(p.id) === partner.value)?.currency || app.settings.currency; });
  await fill();
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Record');
  const m = modal('Record payment', h('div', { class: 'stack' }, err, h('div', { class: 'form-grid' }, field('Direction', dir), field('Customer / supplier', partner),
    field('Amount', amount), field('Currency', cur), field('Date', dt), field('How', method), field('Reference', ref)),
  h('p', { class: 'muted small', style: { margin: 0 } }, 'It settles their oldest open documents in that currency first. Anything left over stays on account. Bills on hold are skipped.')), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const p = await post('/payments', { direction: dir.value, partner_id: Number(partner.value), amount: Number(amount.value), currency: cur.value.toUpperCase(),
      payment_date: dt.value, method: method.value, reference: ref.value });
    m.close(); toast(`${p.number} recorded.`); after();
  }, err));
}

// ---------------------------------------------------------------- aging

export async function aging(_p, content, query = {}) {
  const side = query.side === 'payable' ? 'payable' : 'receivable';
  const data = await get('/aging', { side });
  const cur = data.currency;
  const cols = [{ label: side === 'receivable' ? 'Customer' : 'Supplier', render: (r) => h('a', { href: `#/partners/${r.partner_id}` }, r.partner) },
    { label: 'Not due', num: true, render: (r) => money(r.current, null, cur) }, { label: '1–30 days', num: true, render: (r) => money(r['1_30'], null, cur) },
    { label: '31–60', num: true, render: (r) => money(r['31_60'], null, cur) }, { label: '61–90', num: true, render: (r) => money(r['61_90'], null, cur) },
    { label: 'Over 90', num: true, render: (r) => h('span', { class: Number(r.over_90) > 0 ? 'bad-text' : '' }, money(r.over_90, null, cur)) },
    { label: 'Total', num: true, render: (r) => h('b', money(r.total, null, cur)) }];
  const t = data.totals;
  clear(content, pageHead(side === 'receivable' ? 'Receivables aging' : 'Payables aging', `What is ${side === 'receivable' ? 'owed to you' : 'owed to suppliers'}, by days past due, in ${cur}, on ${date(data.as_of)}.`,
    h('a', { class: `btn ${side === 'receivable' ? 'primary' : ''}`, href: '#/aging' }, 'Receivable'), h('a', { class: `btn ${side === 'payable' ? 'primary' : ''}`, href: '#/aging?side=payable' }, 'Payable')),
  h('div', { class: 'stack' },
    h('div', { class: 'grid k4' }, [['Not due', t.current], ['1–30 days', t['1_30']], ['31–90 days', Number(t['31_60']) + Number(t['61_90'])], ['Over 90 days', t.over_90]]
      .map(([k, v]) => h('div', { class: 'card kpi' }, h('div', { class: 'label' }, k), h('div', { class: 'value' }, money(v, null, cur))))),
    card('By ' + (side === 'receivable' ? 'customer' : 'supplier'), table(cols, data.items, { empty: 'Nothing is owed.' }))));
}
