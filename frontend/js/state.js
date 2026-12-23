// Who is signed in, what they may do, and small caches of lists most pages need.
import { get } from './api.js';

export const app = { user: null, settings: {}, csrf: null };

export function setSession(s) {
  app.user = s.user || null;
  app.settings = s.settings || app.settings;
  app.csrf = s.csrf || null;
  if (s.demo !== undefined) app.demo = s.demo;
  cache.clear();
}

export function can(perm) { return !!app.user?.permissions?.includes(perm); }

export function go(path) { location.hash = '#/' + String(path).replace(/^\/+/, ''); }

const cache = new Map();
function cached(key, loader) {
  if (!cache.has(key)) cache.set(key, loader().catch((e) => { cache.delete(key); throw e; }));
  return cache.get(key);
}
export function forget(...keys) { for (const k of keys) cache.delete(k); if (!keys.length) cache.clear(); }

export const warehouses = () => cached('warehouses', () => get('/warehouses'));
export const uoms = () => cached('uoms', () => get('/uoms'));
export const categories = () => cached('categories', () => get('/categories'));
export const locations = (warehouseId) => cached('locations:' + (warehouseId || 'all'), () => get('/locations', { warehouse_id: warehouseId }));

// Options for a <select>, grouped by warehouse.
export async function locationOptions(warehouseId) {
  const [whs, locs] = await Promise.all([warehouses(), locations(warehouseId)]);
  return whs.filter((w) => !warehouseId || w.id === Number(warehouseId)).map((w) => ({
    group: `${w.code} · ${w.name}`,
    options: locs.filter((l) => l.warehouse_id === w.id).map((l) => ({ value: l.id, label: `${l.full_code}${l.role && l.role !== 'storage' ? ` (${l.role})` : ''}` })),
  }));
}

export const taxes = () => cached('taxes', () => get('/taxes'));
export const currencies = () => cached('currencies', () => get('/currencies'));
export const carriers = () => cached('carriers', () => get('/carriers'));

export function partnersOf(role) {
  return get('/partners', { role, per_page: 500 }).then((r) => r.items);
}

export const INCOTERMS = ['EXW', 'FCA', 'CPT', 'CIP', 'DAP', 'DPU', 'DDP', 'FAS', 'FOB', 'CFR', 'CIF'];

// Same arithmetic as the server (stowline.money.price_line), for live totals while typing.
export function priceLine(l, tax, includeTax, decimals = 2) {
  const f = 10 ** decimals;
  const round = (v) => Math.round((v + Number.EPSILON) * f) / f;
  const rate = tax && ['standard', 'reduced'].includes(tax.kind) ? Number(tax.rate) / 100 : 0;
  const gross = Number(l.qty || 0) * Number(l.unit_price || 0) * (1 - Number(l.discount_pct || 0) / 100);
  if (includeTax) {
    const total = round(gross);
    const t = rate ? round(total - total / (1 + rate)) : 0;
    return { subtotal: round(total - t), tax: t, total };
  }
  const sub = round(gross);
  const t = round(sub * rate);
  return { subtotal: sub, tax: t, total: round(sub + t) };
}

export const PAY_METHODS = ['bank', 'cash', 'card', 'cheque', 'e-wallet', 'other'];
export const payMethod = (m) => ({ bank: 'Bank transfer', cash: 'Cash', card: 'Card', cheque: app.settings?.country === 'US' ? 'Check' : 'Cheque', 'e-wallet': 'E-wallet', other: 'Other' }[m] || m || '—');
