import { del, get, post } from '../api.js';
import { can, go, payMethod, PAY_METHODS } from '../state.js';
import { alertBox, askText, busy, card, clear, confirmBox, date, dateTime, factsWide, field, h, modal, money, pageHead, qty, statusBadge, table, todayISO, toast } from '../ui.js';
import { KINDS, actionButton, moneyLines, pdfButton, totalsBox } from './docs.js';

const PO_STATUS = Object.fromEntries(KINDS.po.statuses);

export async function poDetail({ id }, content) {
  const po = await get(`/purchase-orders/${id}`);
  const act = (action, label, cls = '', confirmText = null) => actionButton(label, async () => {
    if (confirmText && !(await confirmBox(label, confirmText, label, cls === 'danger'))) return;
    await post(`/purchase-orders/${po.id}/action`, { action });
    toast(`${po.number}: ${label.toLowerCase()} done.`);
    poDetail({ id }, content);
  }, cls);
  const edit = can('purchase.edit'), approve = can('purchase.approve');
  const btns = po.prices_hidden ? [] : [pdfButton(`/api/documents/purchase-order/${po.id}.pdf`, 'PDF')];
  if (po.status === 'draft' && edit) btns.push(h('a', { class: 'btn', href: `#/purchase-orders/${po.id}/edit` }, 'Edit'), act('submit', po.needs_approval && !approve ? 'Send for approval' : 'Approve and confirm', 'primary'));
  if (po.status === 'to_approve' && approve) btns.push(act('reject', 'Send back'), act('approve', 'Approve', 'primary'));
  if (['approved', 'sent', 'partial'].includes(po.status) && edit) btns.push(act('send', po.sent_at ? 'Mark sent again' : 'Mark as sent'));
  if (['approved', 'sent', 'partial'].includes(po.status) && can('stock.receive')) btns.push(h('button', { class: 'primary', onclick: () => receive(po) }, 'Receive goods'));
  if (['partial', 'received'].includes(po.status) && can('bill.edit') && po.lines.some((l) => l.qty_received > l.qty_billed)) {
    btns.push(actionButton('Enter supplier bill', async () => {
      const no = await askText('Enter supplier bill', "Supplier's invoice number", { okLabel: 'Create draft bill', text: 'The bill starts with what was received and not billed yet.' });
      if (!no) return;
      const b = await post('/bills', { purchase_order_id: po.id, supplier_invoice_no: no });
      go(`bills/${b.id}`);
    }));
  }
  if (['draft', 'to_approve', 'approved', 'sent'].includes(po.status) && edit && !po.lines.some((l) => l.qty_received > 0)) btns.push(act('cancel', 'Cancel order', 'danger', 'Cancel this purchase order? It stays on file, marked cancelled.'));
  if (['sent', 'approved', 'partial', 'received'].includes(po.status) && edit && po.lines.some((l) => l.qty_received > 0)) btns.push(act('close', 'Close', '', 'Close this order? Nothing more can be received against it.'));

  const facts = h('dl', { class: 'facts' },
    h('dt', 'Supplier'), h('dd', h('a', { href: `#/partners/${po.supplier_id}` }, po.supplier)),
    h('dt', 'Deliver to'), h('dd', po.warehouse),
    h('dt', 'Order date'), h('dd', date(po.order_date)), h('dt', 'Expected'), h('dd', date(po.expected_date)),
    h('dt', 'Supplier reference'), h('dd', po.supplier_ref || '—'),
    h('dt', 'Incoterm'), h('dd', [po.incoterm, po.incoterm_place].filter(Boolean).join(' ') || '—'),
    h('dt', 'Payment terms'), h('dd', po.payment_terms_days != null ? `${po.payment_terms_days} days` : 'Supplier default'),
    h('dt', 'Approved'), h('dd', po.approved_at ? dateTime(po.approved_at) : '—'), h('dt', 'Sent'), h('dd', po.sent_at ? dateTime(po.sent_at) : '—'),
    po.notes ? [h('dt', 'Notes'), h('dd', po.notes)] : null);
  const lines = moneyLines(po, [
    { label: 'Received', num: true, render: (l) => h('span', { class: l.qty_received >= l.qty_base ? '' : 'muted' }, `${qty(l.qty_received)} / ${qty(l.qty_base)} ${l.uom}`) },
    { label: 'Billed', num: true, render: (l) => qty(l.qty_billed) },
  ]);
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/purchase-orders' }, 'Purchase orders'), ' / ', po.number),
    pageHead(po.number, h('span', statusBadge(po.status, PO_STATUS[po.status]), ' ', po.supplier), ...btns),
    h('div', { class: 'stack' },
      po.status === 'to_approve' ? alertBox('warn', `This order is over the approval limit and waits for an admin${approve ? '' : ' to approve it'}.`) : null,
      card('Lines', h('div', { class: 'stack' }, lines, totalsBox(po))), card('Details', factsWide(facts)),
      h('div', { class: 'grid k2' },
        card('Receipts', table([{ label: 'Receipt', render: (r) => h('a', { class: 'mono', href: `#/operations/${r.id}` }, r.number) },
          { label: 'Reference', render: (r) => r.reference || '—' }, { label: 'When', render: (r) => dateTime(r.done_at) }], po.receipts, { empty: 'Nothing received yet.' })),
        po.prices_hidden ? null : card('Supplier bills', table([{ label: 'Bill', render: (b) => h('a', { class: 'mono', href: `#/bills/${b.id}` }, b.number || b.supplier_invoice_no) },
          { label: 'Status', render: (b) => [statusBadge(b.status), ' ', b.status !== 'draft' ? statusBadge(b.match_status, b.match_status === 'matched' ? 'Matched' : 'Differences') : null] },
          { label: 'Total', num: true, render: (b) => money(b.total, null, po.currency) }], po.bills, { empty: 'No bills yet.' })))));
}

function receive(po) {
  const open = po.lines.filter((l) => l.qty_open > 0);
  const rows = open.map((l) => {
    const per = l.qty_base / l.qty;
    const qIn = h('input', { type: 'number', min: 0, step: 'any', value: Math.max(0, (l.qty_base - l.qty_received) / per), style: { width: '100px' } });
    const lot = l.tracking === 'lot' ? h('input', { placeholder: 'Lot', class: 'mono', style: { width: '120px' } }) : null;
    const exp = l.track_expiry ? h('input', { type: 'date' }) : null;
    const serials = l.tracking === 'serial' ? h('textarea', { rows: 2, class: 'mono', placeholder: 'One serial per line' }) : null;
    return { l, qIn, lot, exp, serials };
  });
  const ref = h('input', { placeholder: 'Delivery note or ASN number' });
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Receive');
  const m = modal(`Receive against ${po.number}`, h('div', { class: 'stack' }, err, field('Reference', ref),
    h('table', { class: 't lines' }, h('thead', h('tr', ['Product', 'Open', 'Receive now', 'Lot / serials', 'Expiry'].map((x) => h('th', x)))),
      h('tbody', rows.map((r) => h('tr', h('td', h('b', r.l.sku), h('div', { class: 'muted small' }, r.l.description)),
        h('td', { class: 'num' }, `${qty(r.l.qty_open)} ${r.l.uom}`), h('td', r.qIn, h('span', { class: 'muted small' }, ` ${r.l.packaging || r.l.uom}`)),
        h('td', r.lot || r.serials || '—'), h('td', r.exp || '—'))))),
    h('p', { class: 'muted small', style: { margin: 0 } }, `Goods go to the receiving dock of ${po.warehouse}, at the order price.`)), { wide: true, actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const lines = rows.filter((r) => Number(r.qIn.value) > 0).map((r) => ({ po_line_id: r.l.id, qty: Number(r.qIn.value),
      lot_code: r.lot?.value || null, expiry_date: r.exp?.value || null, serials: r.serials ? r.serials.value.split('\n').map((s) => s.trim()).filter(Boolean) : null }));
    if (!lines.length) throw new Error('Enter what arrived.');
    const out = await post(`/purchase-orders/${po.id}/receive`, { reference: ref.value, lines });
    m.close();
    toast(`${out.number} posted.`);
    go(`purchase-orders/${po.id}?r=${Date.now()}`);
  }, err));
}

// ---------------------------------------------------------------- bills

export async function billDetail({ id }, content) {
  const b = await get(`/bills/${id}`);
  const btns = [];
  const reload = () => billDetail({ id }, content);
  if (b.status === 'draft' && can('bill.edit')) {
    btns.push(h('a', { class: 'btn', href: `#/bills/${b.id}/edit` }, 'Edit'),
      actionButton('Delete draft', async () => { if (await confirmBox('Delete this draft bill?', 'It has no number yet, so nothing is lost from the sequence.', 'Delete', true)) { await del(`/bills/${b.id}`); go('bills'); } }, 'danger'),
      actionButton('Post bill', async () => { const r = await post(`/bills/${b.id}/post`); toast(r.on_hold ? 'Posted, and held: the bill differs from the order.' : 'Posted and matched.'); reload(); }, 'primary'));
  }
  if (b.on_hold && can('purchase.approve')) btns.push(actionButton('Accept differences', async () => { await post(`/bills/${b.id}/release`); toast('Released for payment.'); reload(); }, 'primary'));
  if (['posted', 'partial'].includes(b.status) && !b.on_hold && can('payments.edit')) btns.push(h('button', { class: 'primary', onclick: () => payDialog('out', b, reload) }, 'Record payment'));
  const facts = h('dl', { class: 'facts' },
    h('dt', 'Supplier'), h('dd', h('a', { href: `#/partners/${b.supplier_id}` }, b.supplier)),
    h('dt', "Supplier's invoice"), h('dd', b.supplier_invoice_no),
    h('dt', 'Purchase order'), h('dd', b.purchase_order_id ? h('a', { href: `#/purchase-orders/${b.purchase_order_id}` }, b.po_number) : 'None'),
    h('dt', 'Bill date'), h('dd', date(b.bill_date)), h('dt', 'Due'), h('dd', date(b.due_date)),
    h('dt', 'Paid'), h('dd', money(b.amount_paid, null, b.currency)), h('dt', 'Still to pay'), h('dd', h('b', money(b.open, null, b.currency))));
  const match = b.match ? card('Three-way match: order, receipt and bill', h('div', { class: 'stack' },
    b.status !== 'draft' ? alertBox(b.match_status === 'matched' ? 'ok' : 'bad', b.match_status === 'matched' ? 'Quantities and prices agree with the order and what was received.'
      : h('div', h('b', 'Differences found'), h('ul', { style: { margin: '6px 0 0', paddingLeft: '18px' } }, b.match_notes.map((n) => h('li', n))),
        b.on_hold ? h('div', 'The bill is on hold and can\'t be paid until an admin accepts the differences.') : h('div', 'An admin accepted the differences.'))) : null,
    table([
      { label: 'SKU', key: 'sku' }, { label: 'Ordered', num: true, render: (r) => qty(r.ordered) }, { label: 'Received', num: true, render: (r) => qty(r.received) },
      { label: 'Billed before', num: true, render: (r) => qty(r.billed_before) }, { label: 'This bill', num: true, render: (r) => qty(r.billed_now) },
      { label: 'Order price', num: true, render: (r) => money(r.po_unit_price, 4, b.currency) },
      { label: 'Bill price', num: true, render: (r) => (r.bill_unit_price != null ? money(r.bill_unit_price, 4, b.currency) : '—') },
    ], b.match))) : null;
  clear(content, h('div', { class: 'crumbs' }, h('a', { href: '#/bills' }, 'Supplier bills'), ' / ', b.number || b.supplier_invoice_no),
    pageHead(b.number || `Draft bill ${b.supplier_invoice_no}`, h('span', statusBadge(b.status), ' ', b.on_hold ? statusBadge('variance', 'On hold') : null, ' ', b.supplier), ...btns),
    h('div', { class: 'stack' }, card('Lines', h('div', { class: 'stack' }, moneyLines(b), totalsBox(b))), card('Details', factsWide(facts)), match));
}

export function payDialog(direction, doc, after) {
  const amount = h('input', { type: 'number', min: 0, step: 'any', value: doc.open });
  const dt = h('input', { type: 'date', value: todayISO() });
  const method = h('select', PAY_METHODS.map((x) => h('option', { value: x }, payMethod(x))));
  const ref = h('input', { placeholder: 'Bank reference, check number…' });
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, 'Record payment');
  const m = modal(`${direction === 'in' ? 'Payment from' : 'Payment to'} ${doc.customer || doc.supplier}`, h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, field(`Amount (${doc.currency})`, amount), field('Date', dt), field('How', method), field('Reference', ref))), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const p = await post('/payments', { direction, partner_id: doc.customer_id || doc.supplier_id, amount: Number(amount.value), currency: doc.currency,
      payment_date: dt.value, method: method.value, reference: ref.value, allocations: [{ [direction === 'in' ? 'invoice_id' : 'bill_id']: doc.id, amount: Number(amount.value) }] });
    m.close();
    toast(`${p.number} recorded.`);
    after();
  }, err));
}
