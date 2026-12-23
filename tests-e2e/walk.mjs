// Simulated-browser walk-through against the live server (jsdom + the real web page code).
import { JSDOM, VirtualConsole } from 'jsdom';
import fs from 'node:fs';

const BASE = process.env.BASE || 'http://localhost:8080';
const bundle = fs.readFileSync(new URL('./bundle.js', import.meta.url), 'utf8');
const problems = [];
let step = '';

async function browser() {
  const jar = {};
  const html = await (await fetch(BASE + '/')).text();
  const vc = new VirtualConsole();
  vc.on('error', (e) => problems.push(`[${step}] console.error: ${e?.stack || e}`));
  vc.on('jsdomError', (e) => { if (!String(e.message).includes('Could not parse CSS')) problems.push(`[${step}] jsdom: ${e.message}`); });
  const dom = new JSDOM(html, { url: BASE + '/', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc });
  const w = dom.window;
  w.fetch = async (url, opts = {}) => {
    const u = new URL(url, BASE);
    const headers = { ...(opts.headers || {}) };
    const cookie = Object.entries(jar).map(([k, v]) => `${k}=${v}`).join('; ');
    if (cookie) headers.cookie = cookie;
    const res = await fetch(u, { ...opts, headers });
    for (const c of res.headers.getSetCookie?.() || []) {
      const [kv] = c.split(';');
      const [k, ...v] = kv.split('=');
      if (/max-age=0|expires=Thu, 01 Jan 1970/i.test(c) || v.join('=') === '""') delete jar[k]; else jar[k] = v.join('=');
    }
    return res;
  };
  w.scrollTo = () => {};
  w.print = () => { w.__printed = true; };
  w.Element.prototype.scrollIntoView = () => {};
  w.addEventListener('unhandledrejection', (e) => problems.push(`[${step}] unhandled: ${e.reason?.stack || e.reason}`));
  w.eval(bundle);
  return w;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(w, fn, what, ms = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const v = fn();
    if (v) return v;
    await sleep(40);
  }
  throw new Error(`[${step}] timed out waiting for ${what}. Alerts: ${[...w.document.querySelectorAll('.alert:not([hidden]),.toast')].map((a) => a.textContent).join(' | ')} Page: ${w.document.querySelector('#content')?.textContent.slice(0, 300)}`);
}
const $ = (w, s) => w.document.querySelector(s);
const $$ = (w, s) => [...w.document.querySelectorAll(s)];
const text = (w) => w.document.body.textContent;
const waitText = (w, t, ms) => waitFor(w, () => text(w).includes(t), `text "${t}"`, ms);
function setVal(w, el, v) { el.value = v; el.dispatchEvent(new w.Event('input', { bubbles: true })); el.dispatchEvent(new w.Event('change', { bubbles: true })); }
function key(w, el, k) { el.dispatchEvent(new w.KeyboardEvent('keydown', { key: k, bubbles: true })); }
function byText(w, sel, t) { return $$(w, sel).find((e) => e.textContent.trim() === t || e.textContent.trim().startsWith(t)); }
function click(w, sel, t) { const el = t ? byText(w, sel, t) : $(w, sel); if (!el) throw new Error(`[${step}] no ${sel} "${t || ''}"`); el.click(); return el; }
async function go(w, path, wait) { w.location.hash = '#/' + path; w.dispatchEvent(new w.HashChangeEvent('hashchange')); if (wait) await waitText(w, wait); }
const field = (w, label, root) => { const all = [...(root || w.document).querySelectorAll('label.f')]; const name = (x) => x.firstChild.firstChild?.textContent?.trim() ?? x.firstChild.textContent.trim(); const l = all.find((x) => name(x) === label) || all.find((x) => x.firstChild.textContent.trim().startsWith(label)); if (!l) throw new Error(`[${step}] no field ${label}`); return l.querySelector('input,select,textarea'); };
async function pickProduct(w, row, q) {
  const inp = row.querySelector('.picker input');
  setVal(w, inp, q);
  await waitFor(w, () => row.querySelector('.picker .menu:not([hidden]) div.on'), 'product menu');
  key(w, inp, 'Enter');
}
async function signIn(w, email, pw) {
  await waitFor(w, () => $(w, 'form input[type=email]'), 'sign-in form');
  setVal(w, $(w, 'input[type=email]'), email);
  setVal(w, $(w, 'input[type=password]'), pw);
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
}
const ok = (cond, msg) => { if (!cond) throw new Error(`[${step}] ${msg}`); console.log('  ✓', msg); };

const run = Number(process.env.RUN || Date.now() % 100000);
const SKU = `TST-${run}`;
const gtin = (body) => { let t = 0; [...body].reverse().forEach((c, i) => { t += +c * (i % 2 ? 1 : 3); }); return body + ((10 - (t % 10)) % 10); };
const unitGtin = gtin(`48099${String(run).padStart(7, '0')}`);
const caseGtin = gtin(`1${unitGtin.slice(0, 12)}`);

try {
  let w = await browser();
  step = 'sign-in';
  await waitText(w, 'This is a demo company');
  ok(byText(w, '.demo button', 'Admin'), 'sign-in page offers demo accounts');
  await signIn(w, 'admin@demo.stowline', 'wrong-password-1');
  await waitText(w, "don't match");
  ok(true, 'wrong password is refused with a message');
  await signIn(w, 'admin@demo.stowline', 'Stowline-admin-1');
  await waitText(w, 'Stock value');
  ok(text(w).includes('TYCJdev'), 'dashboard shows company and stock value');
  ok($$(w, '.chart rect').length === 28, 'flow chart has 14 days × 2 bars');
  ok($(w, '[data-badge=low]') && !$(w, '[data-badge=low]').hidden, 'low-stock count shows in the sidebar');

  step = 'products';
  await go(w, 'products', 'GRC-RICE-25');
  ok($$(w, 'table.t tbody tr').length >= 20, 'product list shows the catalogue');
  setVal(w, $(w, '.filters input[type=search]'), 'sardines');
  await waitFor(w, () => $$(w, 'table.t tbody tr').length === 1, 'search to narrow');
  ok(true, 'searching narrows the list');
  $$(w, 'table.t tbody tr')[0].click();
  await waitText(w, 'Stock card');
  await waitFor(w, () => text(w).includes('Balance') && $$(w, 'table.t').length >= 2, 'stock card');
  ok(text(w).includes('Case of 100'), 'product page shows packagings, stock and the stock card');

  step = 'new product';
  await go(w, 'products/new', 'Identity');
  setVal(w, field(w, 'SKU'), SKU);
  setVal(w, field(w, 'Name'), 'Test canned mango, 400 g');
  setVal(w, field(w, 'GTIN'), unitGtin);
  setVal(w, field(w, 'Tracking'), 'lot');
  const exp = $$(w, 'label.check input').find((x) => x.closest('label').textContent.includes('Track expiry'));
  exp.checked = true; exp.dispatchEvent(new w.Event('change', { bubbles: true }));
  setVal(w, field(w, 'Standard cost'), '40');
  setVal(w, field(w, 'Reorder point'), '100');
  click(w, 'button', '+ Add packaging');
  const pr = $$(w, 'table.lines tbody tr')[0];
  setVal(w, pr.querySelector('[data-k=name]'), 'Case of 24');
  setVal(w, pr.querySelector('[data-k=qty]'), '24');
  setVal(w, pr.querySelector('[data-k=gtin]'), caseGtin);
  click(w, 'button', '+ Add warehouse rule');
  setVal(w, $$(w, 'table.lines tbody')[1].querySelector('[data-k=min_qty]'), '30');
  setVal(w, $$(w, 'table.lines tbody')[1].querySelector('[data-k=max_qty]'), '120');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, `Product ${SKU} created`);
  await waitText(w, 'Stock card');
  if (!text(w).includes('CMH: 30 – 120')) console.log($(w,'dl.facts').textContent);
  ok(text(w).includes('CMH: 30 – 120'), 'new product saved with packaging and warehouse min/max');
  const pid = w.location.hash.split('/')[2];

  step = 'receive by scanning';
  await go(w, 'operations/new/receipt', 'Receive into');
  const whSel = field(w, 'Warehouse');
  setVal(w, whSel, [...whSel.options].find((o) => o.textContent.startsWith('CMH')).value);
  await waitFor(w, () => field(w, 'Receive into').selectedOptions[0]?.textContent.startsWith('CMH/RCV'), 'CMH receiving dock preselected');
  setVal(w, field(w, 'Supplier'), 'Test Supplier Inc.');
  setVal(w, field(w, 'Reference'), 'DR-TEST-1');
  const scan = $(w, '.scanbar input');
  setVal(w, scan, `]C1(01)${caseGtin}(17)271231(10)LOT-A(37)2`);
  key(w, scan, 'Enter');
  await waitFor(w, () => $(w, '.scanbar span').textContent.includes(SKU), 'scan result');
  ok($(w, '.scanbar span').textContent.includes('Case of 24 +2'), 'scanning a GS1 case label adds 2 cases with lot and expiry');
  let row = $$(w, 'table.lines tbody tr')[0];
  ok(row.querySelector('input[aria-label="Lot number"]').value === 'LOT-A' && row.querySelector('input[type=date]').value === '2027-12-31', 'lot and expiry filled from the label');
  setVal(w, row.querySelector('input[aria-label="Cost per unit"]'), '960');
  setVal(w, scan, `(01)${caseGtin}(17)271231(10)LOT-A(37)1`);
  key(w, scan, 'Enter');
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[aria-label=Quantity]').value === '3', 'second scan to add up');
  ok(true, 'scanning the same lot again adds to the line (3 cases)');
  click(w, 'button', 'Receive goods');
  await waitText(w, 'posted: 1 ledger line', 8000);
  await waitText(w, 'Lines (1)');
  ok(text(w).includes('72 pc') && text(w).includes('3 × Case of 24') && text(w).includes('LOT-A'), 'receipt posted: 72 pieces from 3 cases, lot LOT-A');
  ok(text(w).includes('$40.00'), 'cost per case converted to $40.00 per piece');
  click(w, 'button', 'Print');
  ok(w.__printed, 'operation can be printed');

  step = 'move stock';
  await go(w, 'operations/new/transfer', 'From location');
  const from = field(w, 'From location'), to = field(w, 'To location');
  setVal(w, from, [...from.options].find((o) => o.textContent.startsWith('CMH/RCV')).value);
  setVal(w, to, [...to.options].find((o) => o.textContent.startsWith('CMH/A-01-01-1')).value);
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], SKU);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[aria-label=Quantity]'), 'line with quantity');
  row = $$(w, 'table.lines tbody tr')[0];
  await waitFor(w, () => row.querySelector('td.num')?.textContent.includes('72'), 'available at RCV');
  ok(true, 'transfer line shows 72 available at CMH/RCV');
  setVal(w, row.querySelector('input[aria-label=Quantity]'), '100');
  click(w, 'button', 'Move stock');
  await waitText(w, 'Only 72 pc');
  ok(true, 'moving more than is there is refused: "Only 72 pc … available"');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[aria-label=Quantity]'), '60');
  click(w, 'button', 'Move stock');
  await waitText(w, 'Lines (1)');
  ok(text(w).includes('CMH/A-01-01-1'), 'put-away posted into bin CMH/A-01-01-1');

  step = 'goods issue';
  await go(w, 'operations/new/issue', 'Preview picks');
  ok(field(w, 'Warehouse').selectedOptions[0].textContent.startsWith('CMH'), 'the last-used warehouse is remembered');
  setVal(w, field(w, 'Customer'), 'Test Store');
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], SKU);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[aria-label=Quantity]'), 'issue line');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[aria-label=Quantity]'), '65');
  click(w, 'button', 'Preview picks');
  await waitText(w, 'Pick list');
  ok(text(w).includes('CMH/A-01-01-1') && text(w).includes('CMH/RCV'), 'pick preview splits 65 across the bin and the dock');
  click(w, 'button', 'Post goods issue');
  await waitText(w, 'Lines (2)');
  ok(text(w).includes('Customers'), 'goods issue posted to Customers in 2 picks');

  step = 'count';
  await go(w, 'operations/new/adjustment', 'Reason');
  const locSel = field(w, 'Location');
  setVal(w, locSel, [...locSel.options].find((o) => o.textContent.startsWith('CMH/RCV')).value);
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], SKU);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('select option[value=new]'), 'lot options');
  row = $$(w, 'table.lines tbody tr')[0];
  const lotSel = row.querySelector('select');
  setVal(w, lotSel, [...lotSel.options].find((o) => o.textContent.startsWith('LOT-A')).value);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelectorAll('td.num')[0]?.textContent.includes('7'), 'current qty');
  setVal(w, row.querySelector('input[aria-label=Quantity]'), '5');
  click(w, 'button', 'Post adjustment');
  await waitText(w, 'Counted 5 (was 7)');
  ok(true, 'count correction posted with "Counted 5 (was 7)"');

  step = 'reports';
  await go(w, `products/${pid}`, 'Stock card');
  await waitFor(w, () => text(w).includes('Balance'), 'card');
  ok(text(w).includes('5 pc') && text(w).includes('Low'), 'product shows 5 on hand and is now low');
  await go(w, 'low-stock', 'Suggested order');
  ok(text(w).includes(SKU), 'low-stock list includes the test product');
  await go(w, 'lots', 'Lots and expiry');
  await waitFor(w, () => $$(w, 'table.t tbody tr').length > 3, 'lots');
  ok(text(w).includes('Expired') && text(w).includes('d left'), 'lots page flags expired and soon-expiring lots');
  await go(w, `ledger?product_id=${pid}`, 'Stock ledger');
  await waitFor(w, () => $$(w, 'table.t tbody tr').length === 5, 'ledger rows');
  ok(true, 'ledger shows the 5 moves of the test product');
  ok($$(w, 'a.btn').some((a) => a.href.includes('/api/moves') && a.href.includes('format=csv')), 'ledger has CSV download');
  const csv = await (await w.fetch(BASE + `/api/moves?product_id=${pid}&format=csv`)).text();
  ok(csv.split('\n').filter(Boolean).length === 6 && csv.includes('LOT-A'), 'CSV export has header + 5 rows');
  await go(w, 'valuation', 'Total stock value');
  await waitFor(w, () => text(w).includes('GRC-RICE-25'), 'valuation rows');
  ok(true, 'valuation report lists products with values');
  await go(w, 'stock', 'Stock on hand');
  await waitFor(w, () => $$(w, 'table.t tbody tr').length > 10, 'stock rows');
  ok(true, 'stock on hand lists quants');

  step = 'global scan';
  const top = $(w, '.top .scan input');
  setVal(w, top, 'CMH-A-01-01-1');
  key(w, top, 'Enter');
  await waitFor(w, () => w.location.hash.startsWith('#/stock?location_id='), 'jump to location');
  ok(true, 'scanning a bin barcode in the top bar opens its stock');
  setVal(w, top, unitGtin);
  key(w, top, 'Enter');
  await waitFor(w, () => w.location.hash === `#/products/${pid}`, 'jump to product');
  ok(true, 'scanning a GTIN opens the product');

  step = 'warehouses';
  await go(w, 'warehouses', 'Columbus Distribution Center');
  click(w, 'table.t tbody tr td', 'CMH');
  await waitText(w, 'Add bins in bulk');
  click(w, 'button', 'Add bins in bulk');
  await waitText(w, 'aisle-rack-level-bin');
  setVal(w, field(w, 'Aisles'), `Z${run % 10}`);
  setVal(w, field(w, 'Racks per aisle'), '2');
  setVal(w, field(w, 'Levels per rack'), '2');
  setVal(w, field(w, 'Bins per level'), '1');
  click(w, '.modal .ft button', 'Create locations');
  await waitText(w, 'locations created');
  ok(true, 'bulk bin creation works');

  step = 'people';
  await go(w, 'users', 'What each role can do');
  click(w, 'button', 'Add person');
  const email = `tester${run}@example.com`;
  setVal(w, field(w, 'Name'), 'Tess Tester');
  setVal(w, field(w, 'Email'), email);
  setVal(w, field(w, 'Role'), 'warehouse');
  click(w, '.modal .ft button', 'Add person');
  await waitText(w, 'Temporary password');
  const temp = $(w, '.modal code').textContent;
  ok(temp.startsWith('Sl-'), 'adding a person shows a one-time temporary password');
  await go(w, 'audit', 'Audit log');
  await waitFor(w, () => text(w).includes(`Added Tess Tester`), 'audit entry');
  ok(text(w).includes(`${SKU}`), 'audit log records the product, operations and the new person');
  click(w, '.me a', 'Sign out');
  await waitFor(w, () => $(w, 'form input[type=email]'), 'signed out');
  ok(true, 'sign out');

  step = 'warehouse role';
  w = await browser();
  await signIn(w, email, temp);
  await waitText(w, 'Choose your own password');
  setVal(w, field(w, 'Current password'), temp);
  setVal(w, field(w, 'New password'), 'Tester-pass-123');
  setVal(w, field(w, 'New password again'), 'Tester-pass-123');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, 'Units on hand');
  ok(!text(w).includes('Stock value'), 'warehouse staff must set a password first, then see no money figures');
  ok(!$$(w, '.nav a').some((a) => ['People', 'Settings', 'Valuation'].includes(a.textContent.trim())), 'admin and valuation pages are hidden from warehouse staff');
  await go(w, `products/${pid}`, 'Stock card');
  ok(!text(w).includes('Average cost') && !$$(w, 'a.btn').some((a) => a.textContent === 'Edit'), 'no costs and no Edit button for warehouse staff');

  ok(!$$(w, '.nav a').some((a) => ['Invoices', 'Payments', 'Supplier bills'].includes(a.textContent.trim())), 'money pages are hidden from warehouse staff');

  step = 'sales role';
  w = await browser();
  await signIn(w, 'sales@demo.stowline', 'Stowline-sales-1');
  await waitText(w, 'Units on hand');
  ok(!$$(w, '.nav a').some((a) => a.textContent.includes('Receive goods')) && $$(w, '.nav a').some((a) => a.textContent.includes('Sales orders')), 'sales sees sales orders but not receiving');
  await go(w, 'operations/new/receipt', "Your role can't do this");
  ok(true, 'sales opening the receive page sees a clear message');

  // ------------------------------------------------------------ v2: documents and money, as admin
  w = await browser();
  await signIn(w, 'admin@demo.stowline', 'Stowline-admin-1');
  await waitText(w, 'Stock value');
  step = 'dashboard work';
  await waitText(w, 'Waiting on someone');
  ok(text(w).includes('purchase order waits for approval') && text(w).includes('invoices are overdue'), 'dashboard lists work waiting: approvals and overdue invoices');

  step = 'settings';
  await go(w, 'settings', 'Trading name');
  ok(field(w, 'Tax ID').value === '00-0000000' && field(w, 'Tax ID label').value === 'EIN', 'company settings show the EIN for the United States preset');
  setVal(w, field(w, 'Footer'), `Demo company. Walk-through ${run}.`);
  click(w, 'button', 'Save');
  await waitText(w, 'Settings saved');
  await go(w, 'settings?tab=taxes', 'Ohio sales tax 7.5%');
  ok(text(w).includes('Resale (exempt)'), 'taxes tab lists the sales tax and the resale exemption');
  await go(w, 'settings?tab=currencies', 'EUR');
  ok(text(w).includes('USD') && text(w).includes('Base'), 'currencies tab lists the base and foreign currencies with rates');
  await go(w, 'settings?tab=numbering', 'Next looks like');
  ok(/INV-\d{4}-\d{5}/.test(text(w)), 'numbering tab shows the yearly invoice series');

  step = 'purchase order';
  await go(w, 'purchase-orders/new', 'New purchase order');
  const supSel = field(w, 'Supplier');
  setVal(w, supSel, [...supSel.options].find((o) => o.textContent.startsWith('Northbuild')).value);
  setVal(w, field(w, 'Deliver to'), [...field(w, 'Deliver to').options].find((o) => o.textContent.startsWith('CMH')).value);
  setVal(w, field(w, 'Supplier reference'), `Q-${run}`);
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], SKU);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), 'PO line');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), '48');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=unit_price]'), '42');
  await waitFor(w, () => /2,016\.00/.test(text(w)), 'live total');
  ok(true, 'PO editor shows the live total: $2,016.00');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, 'Approve and confirm');
  const poId = w.location.hash.split('/')[2];
  click(w, 'button', 'Approve and confirm');
  await waitText(w, 'Mark as sent');
  click(w, 'button', 'Mark as sent');
  await waitFor(w, () => byText(w, '.page-head .badge', 'Sent'), 'sent badge');
  ok(true, 'PO approved and marked as sent');
  const pdf = await w.fetch(BASE + `/api/documents/purchase-order/${poId}.pdf`);
  ok(pdf.headers.get('content-type') === 'application/pdf' && (await pdf.arrayBuffer()).byteLength > 5000, 'PO PDF downloads');
  click(w, 'button', 'Receive goods');
  await waitFor(w, () => $(w, '.modal'), 'receive dialog');
  setVal(w, $(w, '.modal table input[type=number]'), '30');
  setVal(w, $(w, '.modal input[placeholder=Lot]'), `PO-LOT-${run}`);
  setVal(w, $(w, '.modal input[type=date]'), '2028-06-30');
  click(w, '.modal .ft button', 'Receive');
  await waitText(w, 'Part received');
  ok(text(w).includes('30 / 48'), 'part receipt against the PO: 30 of 48 received');

  step = 'supplier bill';
  click(w, 'button', 'Enter supplier bill');
  await waitFor(w, () => $(w, '.modal'), 'bill number dialog');
  setVal(w, field(w, "Supplier's invoice number", $(w, '.modal')), `NB-${run}`);
  click(w, '.modal .ft button', 'Create draft bill');
  await waitText(w, 'Draft bill');
  click(w, 'button', 'Post bill');
  await waitText(w, 'Quantities and prices agree');
  ok(true, 'bill for what was received posts and matches the order and the receipt');
  click(w, 'button', 'Record payment');
  await waitFor(w, () => $(w, '.modal'), 'payment dialog');
  click(w, '.modal .ft button', 'Record payment');
  await waitFor(w, () => byText(w, '.page-head .badge, .head .badge, .badge', 'Paid'), 'paid badge');
  ok(true, 'bill paid in full');

  step = 'sales order';
  await go(w, 'sales-orders/new', 'New sales order');
  const cSel = field(w, 'Customer');
  setVal(w, cSel, [...cSel.options].find((o) => o.textContent.startsWith('Freshway')).value);
  setVal(w, field(w, 'Ship from'), [...field(w, 'Ship from').options].find((o) => o.textContent.startsWith('CMH')).value);
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], SKU);
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), 'SO line');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), '20');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=unit_price]'), '75');
  ok(field(w, 'Ship to').value.includes('Columbus'), 'picking the customer fills the ship-to address');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, 'Confirm order');
  click(w, 'button', 'Confirm order');
  await waitText(w, 'Pick everything');
  ok(text(w).includes('Reserved stock') && text(w).includes(`PO-LOT-${run}`), 'confirming reserves stock (FEFO lot shown)');
  click(w, 'button', 'Pick everything');
  await waitText(w, 'Pack and ship');
  click(w, 'button', 'Pack and ship');
  await waitFor(w, () => $(w, '.modal'), 'pack dialog');
  setVal(w, field(w, 'Tracking number', $(w, '.modal')), `TRK${run}`);
  click(w, '.modal .ft button', 'Pack');
  await waitText(w, 'Create invoice');
  await waitFor(w, () => $$(w, 'a.mono').some((a) => a.textContent.startsWith('SHP-')), 'shipment link');
  ok(text(w).includes('Shipped'), 'order picked, packed into an SSCC package and shipped');
  const shLink = $$(w, 'a.mono').find((a) => a.textContent.startsWith('SHP-'));
  const shId = shLink.getAttribute('href').split('/')[2];
  for (const doc of ['delivery-slip', 'delivery-receipt', 'shipping-labels']) {
    const r = await w.fetch(BASE + `/api/documents/${doc}/${shId}.pdf`);
    ok(r.headers.get('content-type') === 'application/pdf', `${doc.replace('-', ' ')} PDF downloads`);
  }

  step = 'invoice';
  click(w, 'button', 'Create invoice');
  await waitFor(w, () => $(w, '.modal'), 'invoice dialog');
  click(w, '.modal .ft button', 'Create draft');
  await waitText(w, 'This is a draft');
  click(w, 'button', 'Post invoice');
  await waitFor(w, () => $(w, '.modal'), 'confirm post');
  click(w, '.modal .ft button', 'Post');
  await waitFor(w, () => /INV-\d{4}-\d{5}/.test($(w, 'h1')?.textContent || ''), 'invoice number');
  ok(text(w).includes('1,500.00'), 'invoice posted with a gap-free number, total $1,500.00');
  const invId = w.location.hash.split('/')[2];
  const ipdf = await w.fetch(BASE + `/api/documents/invoice/${invId}.pdf`);
  ok(ipdf.headers.get('content-type') === 'application/pdf', 'invoice PDF downloads');
  click(w, 'button', 'Credit note');
  await waitFor(w, () => $(w, '.modal'), 'credit dialog');
  setVal(w, field(w, 'Reason', $(w, '.modal')), 'Two pieces dented');
  const whole = $(w, '.modal input[type=checkbox]');
  whole.checked = false; whole.dispatchEvent(new w.Event('change', { bubbles: true }));
  setVal(w, $(w, '.modal table input[type=number]'), '2');
  click(w, '.modal .ft button', 'Create draft');
  await waitText(w, 'Draft credit note');
  click(w, 'button', 'Post credit note');
  await waitFor(w, () => $(w, '.modal'), 'confirm post');
  click(w, '.modal .ft button', 'Post');
  await waitFor(w, () => /CN-\d{4}-\d{5}/.test($(w, 'h1')?.textContent || ''), 'credit note number');
  ok(text(w).includes('150.00'), 'partial credit note for 2 pieces posted ($150.00)');
  await go(w, `invoices/${invId}`, 'Still to pay');
  await waitFor(w, () => text(w).includes('1,350.00'), 'open after credit');
  ok(true, 'posting the credit note sets it against the invoice: $1,350.00 left to pay');
  click(w, 'button', 'Record payment');
  await waitFor(w, () => $(w, '.modal'), 'payment dialog');
  click(w, '.modal .ft button', 'Record payment');
  await waitFor(w, () => byText(w, '.badge', 'Paid'), 'invoice paid');
  ok(true, 'invoice paid in full after the credit');

  step = 'aging and reports';
  await go(w, 'aging', 'Receivables aging');
  ok(text(w).includes('Ridgeline Construction') && text(w).includes('Over 90'), 'receivables aging shows customers by days past due');
  await go(w, 'reports?r=sales', 'Invoiced, net of credit notes');
  await waitFor(w, () => text(w).includes('Freshway'), 'sales report rows');
  ok(true, 'sales report groups invoiced sales by customer');
  await go(w, 'reports?r=abc', 'ABC analysis');
  await waitFor(w, () => text(w).includes('Class A'), 'abc summary');
  ok(true, 'ABC analysis shows classes');

  step = 'waves and shipments';
  await go(w, 'waves', 'Pick waves');
  await waitFor(w, () => $$(w, 'table.t tbody tr').length >= 1 && text(w).includes('WAVE-'), 'waves');
  click(w, 'table.t tbody tr td', 'WAVE-');
  await waitText(w, 'Pick list, in walking order');
  if (byText(w, 'button', 'Mark all picked')) click(w, 'button', 'Mark all picked');
  await waitFor(w, () => byText(w, '.page-head .badge', 'Done'), 'wave done');
  ok(!$$(w, 'button').some((b) => b.textContent === 'Mark all picked'), 'wave picked in one go');
  await go(w, 'shipments?status=ready', 'Shipments');
  await waitFor(w, () => $$(w, 'table.t tbody tr').some((r) => r.textContent.includes('Ready to ship')), 'ready shipment');
  $$(w, 'table.t tbody tr')[0].click();
  await waitText(w, 'Delivery slip');
  click(w, 'button', 'Ship');
  await waitFor(w, () => $(w, '.modal'), 'ship dialog');
  click(w, '.modal .ft button', 'Save');
  await waitText(w, 'Update status');
  click(w, 'button', 'Update status');
  await waitFor(w, () => $(w, '.modal'), 'status dialog');
  setVal(w, field(w, 'New status', $(w, '.modal')), 'delivered');
  setVal(w, field(w, 'Received by', $(w, '.modal')), 'J. Doe');
  click(w, '.modal .ft button', 'Save');
  await waitText(w, 'received by J. Doe');
  ok(true, 'ready shipment shipped, then delivered with proof of delivery');

  step = 'returns and counts';
  await go(w, 'returns', 'RMA-');
  ok(text(w).includes('From customer'), 'returns list shows the customer return');
  await go(w, 'counts', 'CNT-');
  click(w, 'table.t tbody tr td', 'CNT-');
  await waitText(w, 'blind count');
  ok(text(w).includes('counters don\'t see the expected quantities'), 'blind count explains that counters do not see expected quantities');
  const login = await fetch(BASE + '/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password: 'Tester-pass-123' }) });
  const cookie = login.headers.getSetCookie().map((c) => c.split(';')[0]).join('; ');
  const asCounter = await (await fetch(BASE + `/api/counts/${w.location.hash.split('/')[2]}`, { headers: { cookie } })).json();
  ok(asCounter.lines.length && !('expected_qty' in asCounter.lines[0]), 'warehouse staff get the blind count without expected quantities');

  step = 'undoing things';
  const confirmIn = async (label) => { await waitFor(w, () => $(w, '.modal'), `${label} dialog`); click(w, '.modal .ft button', label); await waitFor(w, () => !$$(w, '.modal .ft button').some((b) => b.textContent === label), 'dialog closed'); };
  await go(w, 'sales-orders/new', 'New sales order');
  setVal(w, field(w, 'Customer'), [...field(w, 'Customer').options].find((o) => o.textContent.startsWith('Golden Acre')).value);
  setVal(w, field(w, 'Ship from'), [...field(w, 'Ship from').options].find((o) => o.textContent.startsWith('CMH')).value);
  await pickProduct(w, $$(w, 'table.lines tbody tr')[0], 'HH-TIS-12');
  await waitFor(w, () => $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), 'line');
  setVal(w, $$(w, 'table.lines tbody tr')[0].querySelector('input[data-k=qty]'), '7');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, 'Confirm order'); click(w, 'button', 'Confirm order');
  await waitText(w, 'Pick everything'); click(w, 'button', 'Pick everything');
  await waitText(w, 'Undo picking'); click(w, 'button', 'Undo picking'); await confirmIn('Undo picking');
  await waitText(w, 'carry these back');
  ok(/7 pc HH-TIS-12 to CMH\//.test(text(w)), 'undoing a pick puts the goods back and says which bin to carry them to');
  click(w, '.modal .ft button', 'Done');
  await waitText(w, 'Pick everything'); click(w, 'button', 'Pick everything');
  await waitText(w, 'Undo picking'); click(w, 'button', 'Cancel order'); await confirmIn('Cancel order');
  await waitText(w, 'carry these back'); click(w, '.modal .ft button', 'Done');
  await waitFor(w, () => byText(w, '.page-head .badge', 'Cancelled'), 'cancelled order');
  ok(true, 'a picked order can be cancelled');

  await go(w, 'payments', 'Left to use');
  await waitFor(w, () => byText(w, 'table.t button', 'Void'), 'payments');
  const payRow = () => $$(w, 'table.t tbody tr').find((x) => x.textContent.includes('Check 004512'));
  payRow().querySelector('button').click();
  await waitFor(w, () => $(w, '.modal'), 'void dialog');
  setVal(w, field(w, 'Reason', $(w, '.modal')), 'Check bounced');
  click(w, '.modal .ft button', 'Void payment');
  await waitFor(w, () => payRow()?.textContent.includes('Voided'), 'voided payment');
  await go(w, 'invoices/1', 'Still to pay');
  await waitFor(w, () => !text(w).includes('Part paid'), 'invoice open again');
  ok(true, 'voiding a payment opens its invoice again');

  await go(w, 'returns/new', 'New return');
  await waitFor(w, () => field(w, 'Customer / supplier').options.length > 2, 'partners');
  setVal(w, $(w, '#content .picker input'), 'HH-DSH');
  await waitFor(w, () => $(w, '.picker .menu:not([hidden]) div.on'), 'product menu');
  key(w, $(w, '#content .picker input'), 'Enter');
  await waitFor(w, () => $(w, 'table.lines tbody input[type=number]'), 'return line');
  click(w, 'button', 'Create return');
  await waitText(w, 'Book goods in'); click(w, 'button', 'Cancel return'); await confirmIn('Cancel return');
  await waitFor(w, () => byText(w, '.page-head .badge', 'Cancelled'), 'cancelled return');
  ok(true, 'a return that was not processed can be cancelled');

  step = 'prices hidden from the warehouse';
  const ww = await browser();
  await signIn(ww, 'warehouse@demo.stowline', 'Stowline-warehouse-1');
  await waitText(ww, 'Units on hand');
  await go(ww, `purchase-orders/${poId}`, 'Part received');
  ok(!text(ww).includes('Unit price') && !text(ww).includes('Subtotal') && !$$(ww, 'a').some((a) => a.textContent.trim() === 'PDF'), 'warehouse staff see what to receive, not what it costs');

  step = 'integrations';
  await go(w, 'integrations', 'API keys');
  setVal(w, field(w, 'Name'), `Walk ${run}`);
  click(w, 'button', 'Create key');
  await waitText(w, 'shown only once');
  const apiKey = $(w, '.alert code').textContent;
  const viaKey = await fetch(BASE + '/api/sales-orders', { headers: { Authorization: `Bearer ${apiKey}` } });
  ok(viaKey.status === 200 && (await viaKey.json()).items.length > 0, 'a new API key reads sales orders');
  const denied = await fetch(BASE + '/api/sales-orders', { method: 'POST', headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' }, body: '{}' });
  ok(denied.status === 403, 'a read-only key cannot create orders');
  await go(w, 'import', 'Import from CSV');
  ok(text(w).includes('Opening stock') && $$(w, 'a').some((a) => a.href.includes('/api/import/products/template.csv')), 'CSV import page offers templates');
} catch (e) {
  problems.push(e.stack || String(e));
}
if (problems.length) { console.log('\nPROBLEMS:\n' + problems.join('\n')); process.exit(1); }
console.log('\nAll walk-through checks passed.');
process.exit(0);
