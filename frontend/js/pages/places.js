import { get, patch, post } from '../api.js';
import { app, can, forget, go } from '../state.js';
import { alertBox, busy, card, clear, field, h, int, modal, pageHead, qty, select, table, toast } from '../ui.js';

const ROLES = { receiving: 'Receiving', storage: 'Storage', picking: 'Picking', packing: 'Packing', shipping: 'Shipping', quarantine: 'Quarantine / hold' };

function warehouseForm(w, onSaved) {
  const v = w || { country: app.settings.country || 'US' };
  const f = {
    code: h('input', { value: v.code || '', class: 'mono', maxlength: 10, placeholder: 'MAIN' }),
    name: h('input', { value: v.name || '' }),
    address: h('input', { value: v.address || '' }),
    city: h('input', { value: v.city || '' }),
    country: h('input', { value: v.country || '', maxlength: 2 }),
    gln: h('input', { value: v.gln || '', class: 'mono', maxlength: 13, placeholder: '13-digit GS1 GLN (optional)' }),
  };
  const err = alertBox('bad'); err.hidden = true;
  const ok = h('button', { class: 'primary' }, w ? 'Save' : 'Create warehouse');
  const m = modal(w ? `Edit ${w.code}` : 'New warehouse', h('div', { class: 'stack' }, err,
    !w ? h('p', { class: 'muted small', style: { margin: 0 } }, 'A new warehouse starts with receiving, storage, packing, shipping and quarantine locations. Add bins afterwards.') : null,
    h('div', { class: 'form-grid' }, field('Code', f.code, 'short, like MAIN'), field('Name', f.name), h('div', { class: 'wide' }, field('Address', f.address)),
      field('City', f.city), field('Country', f.country), field('GLN', f.gln))), { actions: [ok] });
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
    const saved = w ? await patch(`/warehouses/${w.id}`, body) : await post('/warehouses', body);
    forget();
    m.close();
    toast(w ? 'Warehouse saved.' : `Warehouse ${saved.code} created.`);
    onSaved(saved);
  }, err));
}

export async function list(_p, content) {
  const whs = await get('/warehouses', { include_inactive: true });
  clear(content,
    pageHead('Warehouses', 'Sites that hold stock, and the locations (bins) inside them.',
      can('places.edit') ? h('button', { class: 'primary', onclick: () => warehouseForm(null, (w) => go(`warehouses/${w.id}`)) }, 'New warehouse') : null),
    card(null, table([
      { label: 'Code', render: (w) => h('span', { class: 'sku' }, w.code) },
      { label: 'Name', render: (w) => h('div', w.name, w.is_active ? null : h('span', { class: 'badge', style: { marginLeft: '6px' } }, 'Closed')) },
      { label: 'City', render: (w) => w.city || '—' },
      { label: 'Locations', num: true, render: (w) => int(w.locations) },
      { label: 'Products in stock', num: true, render: (w) => int(w.skus) },
      { label: 'Units on hand', num: true, render: (w) => qty(w.units) },
    ], whs, { onRow: (w) => go(`warehouses/${w.id}`), empty: 'No warehouses yet. Create one to start receiving stock.' })));
}

export async function detail({ id }, content) {
  const w = await get(`/warehouses/${id}`);
  const editing = can('places.edit');
  const state = { q: '', role: '', include_inactive: false };
  const body = h('div');
  async function load() {
    const locs = await get('/locations', { warehouse_id: id, with_stock: true, ...state, include_inactive: state.include_inactive ? 'true' : '' });
    clear(body, table([
      { label: 'Code', render: (l) => h('span', { class: 'sku' }, l.code) },
      { label: 'Use', render: (l) => ROLES[l.role] || l.role },
      { label: 'Zone', render: (l) => l.zone || '—' },
      { label: 'Barcode', render: (l) => h('span', { class: 'mono small' }, l.barcode) },
      { label: 'Products', num: true, render: (l) => int(l.skus) },
      { label: 'Units', num: true, render: (l) => (l.qty ? h('a', { href: `#/stock?location_id=${l.id}` }, qty(l.qty)) : h('span', { class: 'muted' }, 'empty')) },
      { label: '', render: (l) => h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
        l.is_active ? null : h('span', { class: 'badge' }, 'Off'),
        editing ? h('button', { class: 'small', onclick: () => locationForm(l) }, 'Edit') : null) },
    ], locs, { empty: 'No locations match.' }));
  }
  function locationForm(l) {
    const f = {
      code: h('input', { value: l?.code || '', class: 'mono', placeholder: 'A-01-01-1' }),
      name: h('input', { value: l?.name || '' }),
      role: select(Object.entries(ROLES).map(([value, label]) => ({ value, label })), l?.role || 'storage'),
      zone: h('input', { value: l?.zone || '' }),
      barcode: h('input', { value: l?.barcode || '', class: 'mono', placeholder: 'made from the code when empty' }),
      pick_sequence: h('input', { type: 'number', value: l?.pick_sequence ?? '' }),
    };
    const active = h('input', { type: 'checkbox', checked: l ? l.is_active : true });
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, l ? 'Save' : 'Add location');
    const m = modal(l ? `Location ${l.full_code}` : `New location in ${w.code}`, h('div', { class: 'stack' }, err,
      h('div', { class: 'form-grid' }, field('Code', f.code), field('Name', f.name, 'optional'), field('Used for', f.role), field('Zone', f.zone),
        field('Barcode', f.barcode), field('Pick order', f.pick_sequence, 'walking order')),
      l ? h('label', { class: 'check' }, active, 'Location in use') : null), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      const b = { code: f.code.value, name: f.name.value, role: f.role.value, zone: f.zone.value,
        pick_sequence: f.pick_sequence.value === '' ? null : Number(f.pick_sequence.value) };
      if (f.barcode.value) b.barcode = f.barcode.value;
      if (l) { b.is_active = active.checked; await patch(`/locations/${l.id}`, b); } else await post('/locations', { warehouse_id: w.id, ...b });
      forget();
      m.close();
      toast('Location saved.');
      load();
    }, err));
  }
  function bulkForm() {
    const f = {
      aisles: h('input', { value: 'A, B', placeholder: 'A, B, C' }),
      racks: h('input', { type: 'number', min: 1, max: 99, value: 4 }),
      levels: h('input', { type: 'number', min: 1, max: 20, value: 3 }),
      bins: h('input', { type: 'number', min: 1, max: 20, value: 2 }),
      role: select(Object.entries(ROLES).map(([value, label]) => ({ value, label })), 'storage'),
    };
    const preview = h('div', { class: 'muted small' });
    const upd = () => {
      const a = f.aisles.value.split(',').map((x) => x.trim()).filter(Boolean);
      const n = a.length * f.racks.value * f.levels.value * f.bins.value;
      preview.textContent = a.length ? `Makes ${int(n)} locations, for example ${a[0].toUpperCase()}-01-01-1 … ${a.at(-1).toUpperCase()}-${String(f.racks.value).padStart(2, '0')}-${String(f.levels.value).padStart(2, '0')}-${f.bins.value} (aisle-rack-level-bin). Existing codes are skipped.` : '';
    };
    Object.values(f).forEach((el) => el.addEventListener('input', upd));
    upd();
    const err = alertBox('bad'); err.hidden = true;
    const ok = h('button', { class: 'primary' }, 'Create locations');
    const m = modal(`Add a block of bins to ${w.code}`, h('div', { class: 'stack' }, err,
      h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Aisles', f.aisles, 'comma separated')), field('Racks per aisle', f.racks),
        field('Levels per rack', f.levels), field('Bins per level', f.bins), field('Used for', f.role)), preview), { actions: [ok] });
    ok.addEventListener('click', () => busy(ok, async () => {
      const r = await post('/locations/bulk', { warehouse_id: w.id, aisles: f.aisles.value.split(',').map((x) => x.trim()).filter(Boolean),
        racks: Number(f.racks.value), levels: Number(f.levels.value), bins: Number(f.bins.value), role: f.role.value });
      forget();
      m.close();
      toast(`${r.created} locations created${r.skipped ? `, ${r.skipped} already existed` : ''}.`);
      load();
    }, err));
  }
  const search = h('input', { type: 'search', placeholder: 'Find a location' });
  search.addEventListener('input', () => { state.q = search.value; load(); });
  const roleSel = select([{ value: '', label: 'Any use' }, ...Object.entries(ROLES).map(([value, label]) => ({ value, label }))], '');
  roleSel.addEventListener('change', () => { state.role = roleSel.value; load(); });
  const inactive = h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: (e) => { state.include_inactive = e.target.checked; load(); } }), 'Show switched-off');

  clear(content,
    h('div', { class: 'crumbs' }, h('a', { href: '#/warehouses' }, 'Warehouses'), ' / ', w.code),
    pageHead(`${w.code} · ${w.name}`, [w.address, w.city, w.country].filter(Boolean).join(', ') + (w.gln ? ` · GLN ${w.gln}` : ''),
      h('a', { class: 'btn', href: `#/stock?warehouse_id=${w.id}` }, 'Stock here'),
      h('a', { class: 'btn', href: `/api/documents/location-labels.pdf?warehouse_id=${w.id}`, target: '_blank', rel: 'noopener' }, 'Bin labels'),
      editing ? h('button', { onclick: () => warehouseForm(w, () => detail({ id }, content)) }, 'Edit warehouse') : null,
      editing ? h('button', { onclick: bulkForm }, 'Add bins in bulk') : null,
      editing ? h('button', { class: 'primary', onclick: () => locationForm(null) }, 'New location') : null),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, search, roleSel, inactive), body));
  await load();
}
