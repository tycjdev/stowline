"""Demo company: three warehouses, about two dozen products, four months of stock history, and current
purchase orders, sales orders, shipments, invoices, bills, payments, returns and a count in progress.

Run with `python -m haulbook.demo`. It does nothing when the database already has accounts.
All names, GTINs and companies here are made up for the demo.
"""

import random
import zlib
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from haulbook import gs1
from haulbook.db import SessionLocal
from haulbook.models import (
    AppSettings, AuditEvent, Category, Location, Lot, Packaging, Product, ReorderRule, StockQuant, Uom, User, Warehouse,
)
from haulbook.routes.config import apply_preset
from haulbook.routes.places import DEFAULT_LOCATIONS
from haulbook.routes.stock import allocate
from haulbook.security import hash_password
from haulbook.stock import StockError, create_operation, lot_for, post_move, virtual_location

USERS = [
    ("admin@demo.haulbook", "Maria Santos", "admin", "Haulbook-admin-1"),
    ("warehouse@demo.haulbook", "Jun Reyes", "warehouse", "Haulbook-warehouse-1"),
    ("purchasing@demo.haulbook", "Liza Gomez", "purchasing", "Haulbook-purchasing-1"),
    ("sales@demo.haulbook", "Paolo Cruz", "sales", "Haulbook-sales-1"),
    ("viewer@demo.haulbook", "Grace Tan", "viewer", "Haulbook-viewer-1"),
]

WAREHOUSES = [
    # code, name, address, city, aisles, racks, levels, bins
    ("MNL", "Manila Distribution Center", "Km 14 MacArthur Highway, Malinta", "Valenzuela City", ["A", "B", "C"], 4, 3, 2),
    ("CEB", "Cebu Hub", "Ouano Avenue, Subangdaku", "Mandaue City", ["A", "B"], 3, 2, 1),
    ("DVO", "Davao Depot", "R. Castillo Street, Agdao", "Davao City", ["A"], 2, 2, 1),
]

CUSTOMERS = ["Mabuhay Mart Quezon City", "Golden Harvest Grocery", "Tindahan ni Aling Nena", "Metro Fresh Supermarket",
             "Sunrise Hardware Supply", "Isla Builders Depot", "Kalayaan Construction", "Bagong Silang Sari-sari",
             "Visayas Home Center", "Mindanao Agri Trading"]
SUPPLIERS = {"grocery": "Luzon Food Distributors Inc.", "bev": "Pacific Beverage Co.", "home": "CleanHome Manufacturing",
             "hw": "Northbuild Industrial Supply", "el": "BrightLine Electrical Corp.", "eq": "Scanlogic Asia Pte."}

# sku, name, category, uom, tracking, expiry shelf days (None = no expiry), cost, price, packagings, demand/day,
# supplier, costing, reorder point
PRODUCTS = [
    ("GRC-RICE-25", "Premium jasmine rice, 25 kg sack", "Grocery", "BG", "lot", 365, 1450, 1650, [], 6, "grocery", "fifo", 80),
    ("GRC-SARD-155", "Sardines in tomato sauce, 155 g can", "Grocery", "H87", "lot", 730, 22, 28, [("Case of 100", 100)], 160, "grocery", "fifo", 1500),
    ("GRC-CBEEF-260", "Corned beef, 260 g can", "Grocery", "H87", "lot", 730, 68, 85, [("Case of 48", 48)], 70, "grocery", "fifo", 600),
    ("GRC-NOOD-60", "Instant stir-fry noodles, 60 g pack", "Grocery", "H87", "lot", 270, 13, 16, [("Case of 72", 72)], 300, "grocery", "fifo", 3000),
    ("GRC-OIL-1L", "Coconut cooking oil, 1 L bottle", "Grocery", "H87", "lot", 540, 95, 118, [("Case of 12", 12)], 40, "grocery", "average", 400),
    ("GRC-SUG-1KG", "Refined white sugar, 1 kg pack", "Grocery", "H87", "none", None, 72, 88, [("Bale of 20", 20)], 50, "grocery", "average", 500),
    ("BEV-WTR-500", "Purified drinking water, 500 mL", "Beverages", "H87", "lot", 365, 9, 13, [("Case of 24", 24)], 400, "bev", "fifo", 4000),
    ("BEV-COF-3IN1", "3-in-1 coffee mix, 30-sachet pack", "Beverages", "H87", "lot", 540, 165, 199, [("Case of 24", 24)], 25, "bev", "fifo", 240),
    ("BEV-MJU-1L", "Mango juice drink, 1 L carton", "Beverages", "H87", "lot", 120, 58, 75, [("Case of 12", 12)], 45, "bev", "fifo", 360),
    ("HH-DET-1KG", "Laundry detergent powder, 1 kg", "Household", "H87", "lot", None, 118, 145, [("Case of 12", 12)], 30, "home", "average", 240),
    ("HH-DSH-500", "Dishwashing liquid, 500 mL", "Household", "H87", "none", None, 54, 69, [("Case of 24", 24)], 35, "home", "average", 300),
    ("HH-TIS-12", "Bathroom tissue, 12-roll pack", "Household", "H87", "none", None, 135, 168, [("Bale of 8", 8)], 20, "home", "average", 160),
    ("HW-CEM-40", "Portland cement Type 1, 40 kg bag", "Hardware & building", "BG", "lot", 90, 238, 275, [], 60, "hw", "fifo", 500),
    ("HW-PVC-2IN", "PVC pipe 2 in x 3 m, Sch 40", "Hardware & building", "H87", "none", None, 310, 395, [("Bundle of 10", 10)], 8, "hw", "fifo", 60),
    ("HW-GI-26", "GI corrugated roofing sheet, ga 26 x 8 ft", "Hardware & building", "H87", "none", None, 420, 520, [("Bundle of 10", 10)], 0.05, "hw", "fifo", 40),
    ("HW-NAIL-3", "Common wire nails, 3 in", "Hardware & building", "KGM", "none", None, 92, 115, [("Box of 25 kg", 25)], 18, "hw", "average", 150),
    ("HW-PNT-4L", "Acrylic latex paint, white, 4 L", "Hardware & building", "H87", "lot", 730, 780, 945, [("Case of 4", 4)], 5, "hw", "fifo", 40),
    ("EL-LED-9W", "LED bulb 9 W, E27, daylight", "Electrical", "H87", "none", None, 48, 79, [("Box of 10", 10), ("Case of 100", 100)], 45, "el", "fifo", 400),
    ("EL-THHN-35", "THHN wire 3.5 mm², stranded", "Electrical", "MTR", "lot", None, 21.5, 29, [("Roll of 150 m", 150)], 120, "el", "fifo", 1500),
    ("EL-EXT-4G", "Extension cord, 4 gang, 3 m", "Electrical", "H87", "none", None, 265, 349, [("Case of 20", 20)], 6, "el", "fifo", 40),
    ("EQ-SCN-BT", "Bluetooth barcode scanner, 2D", "Equipment", "H87", "serial", None, 4800, 6200, [], 0.15, "eq", "fifo", 3),
    ("EQ-PRN-4IN", "Thermal label printer, 4 in, 203 dpi", "Equipment", "H87", "serial", None, 9500, 12400, [], 0.08, "eq", "fifo", 2),
    ("EQ-PJ-25T", "Hand pallet jack, 2.5 t", "Equipment", "H87", "serial", None, 14500, 18900, [], 0.0, "eq", "fifo", 1),
]


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """A time on a day in Manila time (UTC+8), as UTC, never later than a few minutes ago."""
    t = datetime.combine(day, time(hour, minute), tzinfo=UTC) - timedelta(hours=8)
    return min(t, datetime.now(UTC) - timedelta(minutes=rnd_minutes(day, hour, minute)))


def rnd_minutes(*parts) -> int:
    return 5 + zlib.crc32(repr(parts).encode()) % 90


def spot(sku: str, n: int) -> int:
    """The same bin for a product every time (stable across runs)."""
    return zlib.crc32(sku.encode()) % n


def run() -> None:
    rnd = random.Random(2026)
    with SessionLocal() as db:
        if db.scalar(select(func.count(User.id))):
            print("Demo data skipped: the database already has accounts.")
            return
        s = db.get(AppSettings, 1) or AppSettings(id=1)
        db.add(s)
        db.flush()
        apply_preset(db, "PH", "PHP")
        s.company_name, s.expiry_warning_days, s.gs1_company_prefix = "Bayanihan Distribution Corp.", 60, "4801234"
        s.legal_name = "Bayanihan Distribution Corporation"
        s.address = "Km 14 MacArthur Highway, Malinta\nValenzuela City 1440, Metro Manila, Philippines"
        s.phone, s.email, s.website = "+63 2 8123 4567", "orders@bayanihan.example", "bayanihan.example"
        s.tax_id = "000-123-456-000"
        s.payment_terms_days, s.po_approval_limit = 30, Decimal(250000)
        s.bank_details = "Demo Bank, Valenzuela branch\nAccount name: Bayanihan Distribution Corporation\nAccount no. 0000-0000-0000 (demo)"
        s.doc_footer = "Demo company: all names, numbers and documents are made up."
        users = {}
        for email, name, role, pw in USERS:
            u = User(email=email, name=name, role=role, password_hash=hash_password(pw))
            db.add(u)
            users[role] = u
        db.flush()

        # warehouses and bins
        whs, bins = {}, {}
        for code, name, addr, city, aisles, racks, levels, nbins in WAREHOUSES:
            w = Warehouse(code=code, name=name, address=addr, city=city, country="PH",
                          gln=gs1.with_check_digit(f"4801234{len(whs) + 1:05d}"))
            db.add(w)
            db.flush()
            whs[code] = w
            for lc, ln, role in DEFAULT_LOCATIONS:
                db.add(Location(warehouse_id=w.id, code=lc, name=ln, usage="internal", role=role, barcode=f"{code}-{lc}"))
            seq, bins[code] = 0, []
            for a in aisles:
                for r in range(1, racks + 1):
                    for lv in range(1, levels + 1):
                        for b in range(1, nbins + 1):
                            seq += 10
                            loc = Location(warehouse_id=w.id, code=f"{a}-{r:02d}-{lv:02d}-{b}", usage="internal",
                                           role="picking" if lv == 1 else "storage", zone=a,
                                           barcode=f"{code}-{a}-{r:02d}-{lv:02d}-{b}", pick_sequence=seq)
                            db.add(loc)
                            bins[code].append(loc)
        db.flush()
        rcv = {c: db.scalar(select(Location).where(Location.warehouse_id == w.id, Location.code == "RCV")) for c, w in whs.items()}
        supplier, customer = virtual_location(db, "supplier"), virtual_location(db, "customer")
        adjust_loc, scrap = virtual_location(db, "adjustment"), virtual_location(db, "scrap")

        # catalogue
        uoms = {u.code: u for u in db.scalars(select(Uom))}
        cats = {}
        for i, row in enumerate(PRODUCTS):
            sku, name, cat, uom, tracking, shelf, cost, price, packs, *_rest = row
            if cat not in cats:
                cats[cat] = Category(name=cat)
                db.add(cats[cat])
                db.flush()
            body = f"4801234{i + 1:05d}"
            p = Product(sku=sku, name=name, category_id=cats[cat].id, uom_id=uoms[uom].id, tracking=tracking,
                        track_expiry=shelf is not None, shelf_life_days=shelf, costing_method=row[11],
                        standard_cost=Decimal(str(cost)), sale_price=Decimal(str(price)),
                        gtin=gs1.normalize_gtin(gs1.with_check_digit(body)) if uom != "MTR" else None,
                        reorder_point=Decimal(row[12]), reorder_qty=Decimal(row[12] * 2),
                        weight_kg=Decimal({"BG": "25", "KGM": "1"}.get(uom, "0.5")))
            for k, (pn, pq) in enumerate(packs):
                p.packagings.append(Packaging(name=pn, qty=Decimal(pq), gtin=gs1.with_check_digit(f"{k + 1}{body}")))
            db.add(p)
            db.flush()
        db.commit()

        products = {p.sku: p for p in db.scalars(select(Product))}
        today = date.today()
        start = today - timedelta(days=120)
        lot_counter = {}

        def new_lot(p: Product, day: date) -> Lot | None:
            if p.tracking == "none":
                return None
            lot_counter[p.sku] = lot_counter.get(p.sku, 0) + 1
            code = f"{day:%y%m%d}-{lot_counter[p.sku]:02d}" if p.tracking == "lot" else None
            expiry = day + timedelta(days=p.shelf_life_days) if p.shelf_life_days else None
            return lot_for(db, p, code, expiry=expiry, production=day - timedelta(days=7))

        def receive(day, wh, items, by):
            op = create_operation(db, "receipt", by, whs[wh], partner=SUPPLIERS[items[0][2]],
                                  reference=f"DR-{rnd.randint(10000, 99999)}", at=at(day, rnd.randint(8, 11), rnd.randint(0, 59)))
            for p, qty, _sup, cost in items:
                dest = rcv[wh]
                if p.tracking == "serial":
                    for _ in range(int(qty)):
                        lot_counter[p.sku] = lot_counter.get(p.sku, 0) + 1
                        lot = lot_for(db, p, f"{p.sku[3:6]}{day:%y}{lot_counter[p.sku]:05d}")
                        post_move(db, op, p, 1, supplier, dest, lot=lot, unit_cost=cost, user=by, at=op.done_at)
                else:
                    pack = p.packagings[-1] if p.packagings else None
                    post_move(db, op, p, qty, supplier, dest, lot=new_lot(p, day), unit_cost=cost, user=by, at=op.done_at,
                              packaging=pack if pack and qty % pack.qty == 0 else None,
                              entered_qty=qty / pack.qty if pack and qty % pack.qty == 0 else None)
            putaway(day, wh, op, by)

        def putaway(day, wh, receipt, by):
            op = create_operation(db, "transfer", by, whs[wh], reference=f"Putaway {receipt.number}",
                                  at=receipt.done_at + timedelta(hours=2))
            for qt in list(db.scalars(select(StockQuant).where(StockQuant.location_id == rcv[wh].id))):
                p = db.get(Product, qt.product_id)
                dest = bins[wh][spot(p.sku, len(bins[wh]))]
                post_move(db, op, p, qt.qty, rcv[wh], dest, lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=by,
                          at=op.done_at)

        def ship(day, wh, lines, by, kind="issue", partner=None):
            op = create_operation(db, kind, by, whs[wh], partner=partner or rnd.choice(CUSTOMERS),
                                  reference=f"SI-{rnd.randint(100000, 999999)}", at=at(day, rnd.randint(13, 17), rnd.randint(0, 59)))
            posted = 0
            for p, qty in lines:
                try:
                    with db.begin_nested():
                        for qt, take in allocate(db, p, qty, warehouse_id=whs[wh].id):
                            post_move(db, op, p, take, db.get(Location, qt.location_id), customer if kind == "issue" else scrap,
                                      lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=by, at=op.done_at)
                    posted += 1
                except StockError:
                    pass
            if not posted:
                db.delete(op)
                db.flush()

        def transfer_between(day, src, dst, items, by):
            op = create_operation(db, "transfer", by, whs[src], reference=f"Replenish {dst}",
                                  note=f"Truck to {whs[dst].name}", at=at(day, 7, 30))
            for p, qty in items:
                try:
                    with db.begin_nested():
                        for qt, take in allocate(db, p, qty, warehouse_id=whs[src].id):
                            post_move(db, op, p, take, db.get(Location, qt.location_id), bins[dst][spot(p.sku, len(bins[dst]))],
                                      lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=by, at=op.done_at)
                except StockError:
                    pass

        wh_user, sales, purch = users["warehouse"], users["sales"], users["purchasing"]
        share = {"MNL": 0.6, "CEB": 0.25, "DVO": 0.15}
        price_drift = {sku: 1.0 for sku in products}
        day = start
        while day <= today:
            weekday = day.weekday() < 6
            # purchasing: big receipts into Manila roughly every 3 weeks per product group, first one on day 0
            for sku, p in products.items():
                row = next(r for r in PRODUCTS if r[0] == sku)
                demand = row[9]
                every = 21 if demand >= 1 else 60
                offset = spot(sku, 7)
                if (day - start).days % every == offset or day == start:
                    if sku == "HW-GI-26":
                        if day == start:
                            receive(day, "MNL", [(p, Decimal(120), row[10], Decimal(row[6]))], purch)
                        continue  # a slow mover: bought once
                    if sku in ("GRC-CBEEF-260", "EL-EXT-4G", "BEV-COF-3IN1") and (today - day).days < 45:
                        continue  # left to run low for the demo
                    qty = max(Decimal(1), Decimal(round(demand * every * 1.1)))
                    if p.packagings:
                        pq = p.packagings[-1].qty
                        qty = max(pq, (qty / pq).to_integral_value() * pq)
                    if p.tracking == "serial":
                        qty = Decimal(max(2, round(demand * every * 2) + 2))
                    price_drift[sku] *= 1 + rnd.uniform(-0.01, 0.04)
                    cost = Decimal(str(round(row[6] * price_drift[sku], 2)))
                    receive(day, "MNL", [(p, qty, row[10], cost)], rnd.choice([wh_user, purch]))
            # replenish the hubs every two weeks
            if (day - start).days % 14 == 3:
                for dst in ("CEB", "DVO"):
                    items = []
                    for sku, p in products.items():
                        demand = next(r for r in PRODUCTS if r[0] == sku)[9]
                        if demand >= 1:
                            q = Decimal(round(demand * 14 * share[dst] * 1.2))
                            if p.uom.decimals == 0:
                                q = q.to_integral_value()
                            if q > 0:
                                items.append((p, q))
                    transfer_between(day, "MNL", dst, items, wh_user)
            # daily sales from each warehouse: about one day's demand, split over 1-3 orders
            if weekday:
                for wh in ("MNL", "CEB", "DVO"):
                    orders = [[] for _ in range(rnd.randint(1, 3))]
                    for sku, p in products.items():
                        demand = next(r for r in PRODUCTS if r[0] == sku)[9] * share[wh] * 7 / 6
                        if demand <= 0:
                            continue
                        if demand < 1:
                            if rnd.random() > demand:
                                continue
                            q = Decimal(1)
                        else:
                            q = Decimal(max(1, round(demand * rnd.uniform(0.5, 1.5))))
                            small = p.packagings[0].qty if p.packagings else None
                            if small and q > small * 3:
                                q = (q / small).to_integral_value() * small
                        rnd.choice(orders).append((p, q))
                    for lines in orders:
                        if lines:
                            ship(day, wh, lines, rnd.choice([sales, wh_user]))
            # monthly cycle count corrections and a little damage
            if (day - start).days % 30 == 20:
                for wh in ("MNL", "CEB"):
                    qts = list(db.scalars(select(StockQuant).join(Location).where(Location.warehouse_id == whs[wh].id,
                                                                                    StockQuant.qty > 20)))
                    if not qts:
                        continue
                    op = create_operation(db, "adjustment", wh_user, whs[wh], reason="count",
                                          note="Monthly cycle count, zone A", at=at(day, 16, 30))
                    for qt in rnd.sample(qts, min(3, len(qts))):
                        p = db.get(Product, qt.product_id)
                        d = Decimal(rnd.choice([-2, -1, 1, -3]))
                        loc = db.get(Location, qt.location_id)
                        lot = db.get(Lot, qt.lot_id) if qt.lot_id else None
                        note = f"Counted {qt.qty + d:f} (was {qt.qty:f})"
                        if d > 0:
                            post_move(db, op, p, d, adjust_loc, loc, lot=lot, user=wh_user, at=op.done_at, note=note)
                        else:
                            post_move(db, op, p, -d, loc, adjust_loc, lot=lot, user=wh_user, at=op.done_at, note=note)
            if (day - start).days in (45, 97):
                p = products["HW-CEM-40"]
                op = create_operation(db, "adjustment", wh_user, whs["MNL"], reason="damaged",
                                      note="Bags torn by forklift during putaway", at=at(day, 10, 15))
                try:
                    with db.begin_nested():
                        for qt, take in allocate(db, p, Decimal(4), warehouse_id=whs["MNL"].id):
                            post_move(db, op, p, take, db.get(Location, qt.location_id), scrap,
                                      lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=wh_user, at=op.done_at)
                except StockError:
                    pass
            db.commit()
            day += timedelta(days=1)

        # a short-dated lot of juice left in Cebu, and one already expired, for the expiry alerts
        p = products["BEV-MJU-1L"]
        for code, exp, qty in (("CEB-OLD-01", today - timedelta(days=4), 18), ("CEB-OLD-02", today + timedelta(days=12), 36)):
            op = create_operation(db, "adjustment", wh_user, whs["CEB"], reason="found",
                                  note="Found in overflow area during count", at=at(today - timedelta(days=2), 15))
            lot = lot_for(db, p, code, expiry=exp)
            post_move(db, op, p, qty, adjust_loc, bins["CEB"][1], lot=lot, unit_cost=Decimal(58), user=wh_user, at=op.done_at)

        # warehouse min/max rules for the hubs
        for sku in ("BEV-WTR-500", "GRC-SARD-155", "GRC-NOOD-60", "HW-CEM-40", "GRC-CBEEF-260", "EL-EXT-4G"):
            p = products[sku]
            demand = next(r for r in PRODUCTS if r[0] == sku)[9]
            for wh in ("CEB", "DVO"):
                mn = Decimal(round(demand * 7 * share[wh]))
                db.add(ReorderRule(product_id=p.id, warehouse_id=whs[wh].id, min_qty=mn, max_qty=mn * 3))
        db.commit()
        commerce(db, users, whs, products)
        db.add(AuditEvent(user_id=users["admin"].id, user_name=users["admin"].name, action="create", entity="demo",
                          summary="Demo data loaded: 3 warehouses, 23 products, 4 months of history, current orders and invoices"))
        db.commit()
        print(f"Demo data loaded for {s.company_name}.")


# ---------------------------------------------------------------- the commercial side, through the same code the API uses

CUSTOMER_INFO = {
    "Metro Fresh Supermarket": ("010-222-333-000", "Ana Villanueva", "1200 EDSA, Mandaluyong City", 500000),
    "Golden Harvest Grocery": ("010-444-555-000", "Ben Ramos", "45 Rizal Avenue, Caloocan City", 300000),
    "Kalayaan Construction": ("010-666-777-000", "Carlo Mendoza", "88 Ortigas Avenue Extension, Cainta, Rizal", 400000),
    "Tindahan ni Aling Nena": (None, "Nena Bautista", "12 Mabini Street, Malabon City", 50000),
    "Visayas Home Center": ("020-111-222-000", "Dina Flores", "A.S. Fortuna Street, Mandaue City, Cebu", 250000),
    "Sunrise Hardware Supply": ("010-888-999-000", "Eric Lim", "301 Quirino Highway, Novaliches, Quezon City", 150000),
    "Isla Builders Depot": ("020-333-444-000", "Faye Ong", "Banilad Road, Cebu City", 200000),
}
SUPPLIER_INFO = {
    "grocery": ("Luzon Food Distributors Inc.", "PHP", 30, None, "Gina Aquino"),
    "bev": ("Pacific Beverage Co.", "PHP", 30, None, "Hector Tan"),
    "home": ("CleanHome Manufacturing", "PHP", 45, None, "Ivy Navarro"),
    "hw": ("Northbuild Industrial Supply", "PHP", 30, None, "Jose Garcia"),
    "el": ("BrightLine Electrical Corp.", "PHP", 30, None, "Karen Sy"),
    "eq": ("Scanlogic Asia Pte.", "SGD", 30, ("FCA", "Singapore"), "Lim Wei"),
}


def commerce(db, users, whs, products) -> None:
    from haulbook.routes import config as rc, invoicing as ri, partners as rp, purchasing as rpo, returns_counts as rr, sales as rs
    from haulbook.routes.lines import LineIn

    admin, purch, sales, wh_user = users["admin"], users["purchasing"], users["sales"], users["warehouse"]
    today = date.today()
    P = products
    # currencies (demo rates) and carriers
    rc.add_currency(rc.CurrencyIn(code="USD", rate=Decimal("58.10")), None, db, admin)
    rc.add_currency(rc.CurrencyIn(code="SGD", rate=Decimal("43.20")), None, db, admin)
    carriers = {}
    for name, url in (("Bayan Freight (demo)", "https://track.example/bayan?n={tracking}"), ("IslaExpress Couriers (demo)", None), ("Own truck", None)):
        carriers[name] = rc.add_carrier(rc.CarrierIn(name=name, tracking_url=url), None, db, admin)["id"]
    # partners
    cust = {}
    for name, (tin, contact, addr, limit) in CUSTOMER_INFO.items():
        cust[name] = rp.create_partner(rp.PartnerIn(name=name, is_customer=True, tax_id=tin, contact_name=contact, billing_address=addr,
                                                    shipping_address=addr, country="PH", currency="PHP", payment_terms_days=30,
                                                    credit_limit=Decimal(limit), email=f"buyer@{name.split()[0].lower()}.example"),
                                       None, db, admin)["id"]
    sup = {}
    for key, (name, cur, terms, inc, contact) in SUPPLIER_INFO.items():
        sup[key] = rp.create_partner(rp.PartnerIn(name=name, is_supplier=True, contact_name=contact, currency=cur, payment_terms_days=terms,
                                                  country="SG" if cur == "SGD" else "PH", incoterm=inc[0] if inc else None,
                                                  incoterm_place=inc[1] if inc else None, lead_time_days=14 if cur == "SGD" else 5,
                                                  billing_address="Singapore" if cur == "SGD" else "Metro Manila, Philippines",
                                                  email=f"sales@{name.split()[0].lower()}.example"), None, db, admin)["id"]
    mnl, ceb = whs["MNL"].id, whs["CEB"].id

    def line(sku, q, price=None, pack=False):
        p = P[sku]
        return LineIn(product_id=p.id, qty=Decimal(q), unit_price=Decimal(str(price)) if price is not None else None,
                      packaging_id=p.packagings[-1].id if pack and p.packagings else None)

    def po(supplier, lines, by=purch, days_ago=0, **kw):
        return rpo.create_po(rpo.POIn(supplier_id=sup[supplier], warehouse_id=mnl, order_date=today - timedelta(days=days_ago),
                                      expected_date=today + timedelta(days=kw.pop("due_in", 5)), lines=lines, **kw), None, db, by)

    def act(o, a, by):
        return rpo.po_action(o["id"], rpo.ActionIn(action=a), None, db, by)

    # 1. sardines bought, received, billed, matched and paid
    o = po("grocery", [line("GRC-SARD-155", 30, 2150, pack=True)], days_ago=12, supplier_ref="LFD-Q-2291")
    act(o, "submit", purch); act(o, "send", purch)
    rpo.receive_po(o["id"], rpo.POReceiveIn(reference="DR-58112", lines=[rpo.POReceiveLine(
        po_line_id=o["lines"][0]["id"], qty=Decimal(30), lot_code=f"{today - timedelta(days=9):%y%m%d}-LF",
        expiry_date=today + timedelta(days=700))]), None, db, wh_user)
    b = rpo.create_bill(rpo.BillIn(purchase_order_id=o["id"], supplier_invoice_no="LFD-INV-77810", bill_date=today - timedelta(days=8)), None, db, purch)
    rpo.post_bill(b["id"], None, db, purch)
    b = rpo.get_bill(b["id"], db, purch)
    ri.record_payment(ri.PaymentIn(direction="out", partner_id=sup["grocery"], amount=Decimal(str(b["total"])), method="bank",
                                   payment_date=today - timedelta(days=2), reference="Transfer 2291-A",
                                   allocations=[ri.AllocIn(bill_id=b["id"], amount=Decimal(str(b["total"])))]), None, db, purch)
    # 2. scanners from Singapore in SGD, received with serials, freight added, bill at a higher price is held
    o = po("eq", [line("EQ-SCN-BT", 4, 115), line("EQ-PRN-4IN", 2, 228)], by=admin, days_ago=20, due_in=-3, currency="SGD", supplier_ref="SLA-PO-ACK-415")
    act(o, "submit", admin); act(o, "send", admin)
    rec = rpo.receive_po(o["id"], rpo.POReceiveIn(reference="ASN-SLA-0415", lines=[rpo.POReceiveLine(
        po_line_id=o["lines"][0]["id"], qty=Decimal(4), serials=[f"SCN26{n:05d}" for n in range(901, 905)])]), None, db, wh_user)
    rpo.add_landed_cost(rpo.LandedIn(operation_id=rec["operation_id"], description="Air freight and brokerage, Singapore to Manila",
                                     amount=Decimal(3500)), None, db, purch)
    b = rpo.create_bill(rpo.BillIn(purchase_order_id=o["id"], supplier_invoice_no="SLA-24-1187", bill_date=today - timedelta(days=1)), None, db, purch)
    lines_in = [rpo.BillLineIn(po_line_id=x["po_line_id"], product_id=x["product_id"], description=x["description"], qty=Decimal(str(x["qty"])),
                               unit_price=Decimal("121"), tax_id=x["tax_id"]) for x in b["lines"]]
    rpo.update_bill(b["id"], rpo.BillIn(lines=lines_in), None, db, purch)
    rpo.post_bill(b["id"], None, db, purch)
    # 3. a big cement order waiting for approval, and a sent order for paint and juice not yet received
    o = po("hw", [line("HW-CEM-40", 1200, 236), line("HW-PVC-2IN", 100, 305)], days_ago=1, due_in=7, notes="For the Q1 construction season")
    act(o, "submit", purch)
    o = po("hw", [line("HW-PNT-4L", 40, 775)], days_ago=3, due_in=4)
    act(o, "submit", purch); act(o, "send", purch)
    o = po("bev", [line("BEV-MJU-1L", 360, 57), line("BEV-COF-3IN1", 240, 163)], days_ago=2, due_in=3)
    act(o, "submit", purch); act(o, "send", purch)
    po("el", [line("EL-EXT-4G", 60, 262)], days_ago=0, due_in=10)  # a draft

    # ---------------- sales
    def so(customer, wh, lines, carrier=None, **kw):
        return rs.create_so(rs.SOIn(customer_id=cust[customer], warehouse_id=wh, requested_date=today + timedelta(days=kw.pop("in_days", 2)),
                                    carrier_id=carriers.get(carrier), lines=lines, **kw), None, db, sales)

    def confirm(o):
        return rs.so_action(o["id"], rs.SOAction(action="confirm"), None, db, sales)

    def pick_pack(o, packages=None, tracking="", carrier=None):
        rs.pick_order(o["id"], rs.PickIn(), None, db, wh_user)
        return rs.pack(o["id"], rs.ShipmentIn(carrier_id=carriers.get(carrier), tracking_number=tracking,
                                              packages=packages or [rs.PackageIn(weight_kg=Decimal("18.5"))]), None, db, wh_user)

    # an older invoice that is overdue and part paid, and one overdue and unpaid (posted first, so numbers follow dates)
    for name, days, items, paid in (("Kalayaan Construction", 55, [("HW-CEM-40", 150), ("HW-NAIL-3", 50)], Decimal(20000)),
                                    ("Tindahan ni Aling Nena", 40, [("GRC-NOOD-60", 288), ("GRC-SARD-155", 200)], None)):
        inv = ri.create_invoice(ri.InvoiceIn(customer_id=cust[name], invoice_date=today - timedelta(days=days), due_date=today - timedelta(days=days - 30),
                                             lines=[ri.InvoiceLineIn(product_id=P[s_].id, qty=Decimal(q)) for s_, q in items],
                                             notes="Goods delivered under the stock issues of that week."), None, db, sales)
        ri.post_invoice(inv["id"], None, db, sales)
        if paid:
            ri.record_payment(ri.PaymentIn(direction="in", partner_id=cust[name], amount=paid, method="cheque", reference="Cheque 004512",
                                           payment_date=today - timedelta(days=days - 20)), None, db, sales)
    # delivered, invoiced and paid, with a return of damaged water and a credit note
    o1 = so("Metro Fresh Supermarket", mnl, [line("BEV-WTR-500", 240), line("GRC-SARD-155", 500), line("GRC-NOOD-60", 720)], "Bayan Freight (demo)",
            customer_ref="MF-PO-88213", incoterm="DAP", incoterm_place="Mandaluyong City")
    o1 = confirm(o1)
    ln = {x["sku"]: x for x in o1["lines"]}
    rs.pick_order(o1["id"], rs.PickIn(), None, db, wh_user)
    sh = rs.pack(o1["id"], rs.ShipmentIn(carrier_id=carriers["Bayan Freight (demo)"], tracking_number="BF2612230041", shipping_cost=Decimal(1850),
                                         packages=[rs.PackageIn(kind="pallet", weight_kg=Decimal("130"), length_cm=Decimal(120), width_cm=Decimal(100), height_cm=Decimal(110),
                                                                lines=[{"so_line_id": ln["BEV-WTR-500"]["id"], "qty": 240}]),
                                                   rs.PackageIn(kind="pallet", weight_kg=Decimal("95"), length_cm=Decimal(120), width_cm=Decimal(100), height_cm=Decimal(90),
                                                                lines=[{"so_line_id": ln["GRC-SARD-155"]["id"], "qty": 500},
                                                                       {"so_line_id": ln["GRC-NOOD-60"]["id"], "qty": 720}])]), None, db, wh_user)
    rs.update_shipment(sh["id"], rs.ShipUpdate(status="shipped"), None, db, wh_user)
    rs.update_shipment(sh["id"], rs.ShipUpdate(status="delivered", received_by="R. Dizon, receiving clerk"), None, db, wh_user)
    inv = ri.invoice_from_order(ri.FromOrderIn(shipment_id=sh["id"]), None, db, sales)
    inv = ri.post_invoice(inv["id"], None, db, sales)
    ri.record_payment(ri.PaymentIn(direction="in", partner_id=cust["Metro Fresh Supermarket"], amount=Decimal(str(inv["total"])), method="bank",
                                   reference="MF remittance 55120"), None, db, sales)
    from haulbook.models import StockMove
    mv = db.scalar(select(StockMove).where(StockMove.so_line_id == ln["BEV-WTR-500"]["id"], StockMove.kind == "shipment"))
    ret = rr.create_return(rr.ReturnIn(kind="customer", sales_order_id=o1["id"], reason="Shrink-wrap torn, bottles crushed in transit",
                                       lines=[rr.ReturnLineIn(product_id=P["BEV-WTR-500"].id, qty=Decimal(24), disposition="quarantine",
                                                              lot_code=mv.lot.code if mv and mv.lot else None, so_line_id=ln["BEV-WTR-500"]["id"])]), None, db, wh_user)
    rr.process_return(ret["id"], None, db, wh_user)
    wline = next(x for x in inv["lines"] if x["sku"] == "BEV-WTR-500")
    cn = ri.credit_note(inv["id"], ri.CreditIn(reason="24 bottles returned damaged (return " + ret["number"] + ")", return_id=ret["id"],
                                               lines=[{"invoice_line_id": wline["id"], "qty": 24}]), None, db, sales)
    ri.post_invoice(cn["id"], None, db, sales)
    # shipped and in transit, invoiced, not yet due
    o2 = confirm(so("Golden Harvest Grocery", mnl, [line("GRC-OIL-1L", 48), line("HH-DET-1KG", 60), line("GRC-SUG-1KG", 100)], "IslaExpress Couriers (demo)"))
    sh = pick_pack(o2, tracking="IX-77120934", carrier="IslaExpress Couriers (demo)")
    rs.update_shipment(sh["id"], rs.ShipUpdate(status="shipped"), None, db, wh_user)
    rs.update_shipment(sh["id"], rs.ShipUpdate(status="in_transit", note="Left the Valenzuela hub"), None, db, wh_user)
    inv = ri.invoice_from_order(ri.FromOrderIn(shipment_id=sh["id"]), None, db, sales)
    ri.post_invoice(inv["id"], None, db, sales)
    # packed and ready for the truck
    o3 = confirm(so("Sunrise Hardware Supply", mnl, [line("EL-LED-9W", 200), line("HW-NAIL-3", 25)], "Own truck", in_days=1))
    pick_pack(o3, carrier="Own truck")
    # two orders in an open pick wave, one confirmed in Cebu, and drafts
    o4 = confirm(so("Kalayaan Construction", mnl, [line("HW-CEM-40", 80), line("HW-PVC-2IN", 10), line("EL-THHN-35", 300)], "Own truck"))
    o5 = confirm(so("Tindahan ni Aling Nena", mnl, [line("GRC-NOOD-60", 144), line("BEV-WTR-500", 48), line("HH-DSH-500", 24)]))
    rs.create_wave(rs.WaveIn(warehouse_id=mnl, order_ids=[o4["id"], o5["id"]]), None, db, wh_user)
    confirm(so("Visayas Home Center", ceb, [line("HH-TIS-12", 40), line("HH-DET-1KG", 36), line("EL-LED-9W", 50)], "IslaExpress Couriers (demo)", in_days=3))
    so("Isla Builders Depot", ceb, [line("HW-CEM-40", 60), line("HW-GI-26", 20)], in_days=6, notes="Customer to confirm the roofing sheet length")
    # a blind cycle count in Cebu, zone A, partly counted
    c = rr.create_count(rr.CountIn(warehouse_id=ceb, blind=True, zone="A"), None, db, wh_user)
    first = c["lines"][: max(1, len(c["lines"]) // 2)]
    rr.enter_counts(c["id"], rr.CountEntries(lines=[rr.CountEntry(id=x["id"], counted_qty=Decimal(str(x["expected_qty"]))) for x in first]), None, db, wh_user)
    db.commit()


if __name__ == "__main__":
    run()
