// First-run setup on an empty database, in a simulated browser: picks a country and checks what that sets up.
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
  w.prompt = () => w.__promptAnswer || null;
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


try {
  const w = await browser();
  step = 'setup';
  await waitText(w, 'Set up your company');
  setVal(w, field(w, 'Company name'), 'Rheinlogistik GmbH');
  setVal(w, field(w, 'Country'), 'DE');
  ok(field(w, 'Base currency').value === 'EUR', 'picking Germany sets the base currency to EUR');
  ok(text(w).includes('USt-IdNr.') || text(w).includes('VAT'), 'the tax ID label follows the country');
  setVal(w, field(w, 'Your name'), 'Lena Weber');
  setVal(w, field(w, 'Email'), 'lena@rheinlogistik.example');
  setVal(w, field(w, 'Password'), 'Setup-pass-1234');
  $(w, 'form').dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true }));
  await waitText(w, 'Stock value', 10000);
  ok(text(w).includes('Rheinlogistik GmbH'), 'setup signs the admin in to the new company');
  const st = await (await w.fetch(BASE + '/api/settings')).json();
  ok(st.currency === 'EUR' && st.date_format === 'DD.MM.YYYY' && st.locale === 'de-DE', 'German number and date formats are set');
  const taxes = await (await w.fetch(BASE + '/api/taxes')).json();
  ok(taxes.some((t) => Number(t.rate) === 19) && taxes.some((t) => Number(t.rate) === 7), 'German VAT rates 19% and 7% are set up');
  ok(taxes.some((t) => t.kind === 'reverse_charge'), 'a reverse-charge tax is ready for EU business customers');
} catch (e) {
  problems.push(e.stack || String(e));
}
if (problems.length) { console.log('\nPROBLEMS:\n' + problems.join('\n')); process.exit(1); }
console.log('\nAll setup checks passed.');
process.exit(0);
