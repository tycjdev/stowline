"""The stock ledger. Every change to stock goes through post_move, which:

* checks the product, lot and quantity rules (whole pieces, lots/serials, expiry),
* moves the quantity between StockQuant rows, refusing to go below what is available,
* values the move: stock coming in adds a FIFO cost layer and updates the moving average;
  stock going out uses up the oldest layers (FIFO) or the average cost,
* writes the StockMove line, which is never changed afterwards.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from stowline.models import (
    CostLayer,
    Location,
    Lot,
    Packaging,
    Product,
    Sequence,
    StockMove,
    StockOperation,
    StockQuant,
    User,
    Warehouse,
)

ZERO = Decimal(0)
HOLDS_STOCK = ("internal", "transit")  # goods in transit are still ours and keep their value
PREFIX = {"receipt": "IN", "transfer": "INT", "adjustment": "ADJ", "issue": "OUT", "scrap": "SCR", "count": "CNT",
          "pick": "PICK", "pack": "PACK", "shipment": "SHIP", "return": "RET"}
VIRTUAL = {"supplier": "Suppliers", "customer": "Customers", "adjustment": "Inventory adjustment",
           "scrap": "Scrap", "transit": "In transit"}


class StockError(Exception):
    """A rule was broken; the message is shown to the user as is."""


def D(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


def money(v: Decimal) -> Decimal:
    return D(v).quantize(Decimal("0.01"), ROUND_HALF_UP)


def cost4(v: Decimal) -> Decimal:
    return D(v).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def fmt_qty(q: Decimal) -> str:
    q = D(q).normalize()
    return f"{q:f}"


# ---------------------------------------------------------------- numbering and lookups


def next_number(db: Session, name: str) -> int:
    db.execute(pg_insert(Sequence).values(name=name, next_value=1).on_conflict_do_nothing(index_elements=["name"]))
    seq = db.scalar(select(Sequence).where(Sequence.name == name).with_for_update())
    n = seq.next_value
    seq.next_value = n + 1
    return n


def virtual_location(db: Session, usage: str) -> Location:
    loc = db.scalar(select(Location).where(Location.usage == usage, Location.warehouse_id.is_(None)))
    if loc is None:  # normally made by the first migration
        db.execute(pg_insert(Location).values(code=VIRTUAL[usage], name=VIRTUAL[usage], usage=usage, is_active=True,
                                              barcode=f"VIRTUAL-{usage.upper()}").on_conflict_do_nothing())
        loc = db.scalar(select(Location).where(Location.usage == usage, Location.warehouse_id.is_(None)))
    return loc


def create_operation(db: Session, kind: str, user: User | None, warehouse: Warehouse | None = None, *,
                     partner: str | None = None, reference: str | None = None, reason: str | None = None,
                     note: str = "", at: datetime | None = None) -> StockOperation:
    code = warehouse.code if warehouse else "GEN"
    n = next_number(db, f"{code}/{PREFIX[kind]}")
    op = StockOperation(number=f"{code}/{PREFIX[kind]}/{n:05d}", kind=kind, status="done",
                        warehouse_id=warehouse.id if warehouse else None, partner=partner or None,
                        reference=reference or None, reason=reason or None, note=note or "",
                        created_by_id=user.id if user else None, created_at=at or datetime.now(UTC),
                        done_at=at or datetime.now(UTC))
    db.add(op)
    db.flush()
    return op


def lot_for(db: Session, product: Product, code: str | None, *, expiry: date | None = None,
            production: date | None = None, create: bool = True, received_on: date | None = None) -> Lot | None:
    """Find (or, when receiving, create) the lot or serial number for a product."""
    if product.tracking == "none":
        if code:
            raise StockError(f"{product.sku} is not tracked by lot or serial number. Leave the lot empty.")
        return None
    code = (code or "").strip()
    word = "serial number" if product.tracking == "serial" else "lot number"
    if not code:
        raise StockError(f"{product.sku} needs a {word}.")
    lot = db.scalar(select(Lot).where(Lot.product_id == product.id, Lot.code == code))
    if lot is None:
        if not create:
            raise StockError(f"There is no {word} {code} for {product.sku}.")
        if product.track_expiry and expiry is None:
            if product.shelf_life_days:
                expiry = (production or received_on or date.today()) + timedelta(days=product.shelf_life_days)
            else:
                raise StockError(f"{product.sku} needs an expiry date for {word} {code}.")
        lot = Lot(product_id=product.id, code=code, expiry_date=expiry, production_date=production)
        db.add(lot)
        db.flush()
    elif expiry and lot.expiry_date and lot.expiry_date != expiry:
        raise StockError(f"Lot {code} of {product.sku} already has expiry {lot.expiry_date.isoformat()}, not {expiry.isoformat()}.")
    elif expiry and not lot.expiry_date:
        lot.expiry_date = expiry
    return lot


def to_base_qty(product: Product, qty, packaging_id: int | None) -> tuple[Decimal, Packaging | None]:
    qty = D(qty)
    if packaging_id is None:
        return qty, None
    pack = next((p for p in product.packagings if p.id == packaging_id), None)
    if pack is None:
        raise StockError(f"That packaging doesn't belong to {product.sku}.")
    return qty * pack.qty, pack


# ---------------------------------------------------------------- balances


def lock_products(db: Session, product_ids) -> dict[int, Product]:
    """Lock these products until the end of the transaction, always in the same order.

    Everything that changes stock, reservations or cost layers of a product holds this lock first, so two people
    working on the same goods wait for each other instead of reading old numbers, and operations with several
    products can't block each other in a circle. Rows are read again after the lock is taken."""
    ids = sorted({int(i) for i in product_ids if i})
    if not ids:
        return {}
    db.flush()
    rows = db.scalars(select(Product).where(Product.id.in_(ids)).order_by(Product.id)
                      .with_for_update(of=Product, key_share=True).execution_options(populate_existing=True))
    return {p.id: p for p in rows}


def is_expired(lot: Lot | None, on: date | None = None) -> bool:
    return bool(lot and lot.expiry_date and lot.expiry_date < (on or date.today()))


def _quant(db: Session, product_id: int, location_id: int, lot_id: int | None, create: bool, at: datetime | None):
    key = [StockQuant.product_id == product_id, StockQuant.location_id == location_id,
           StockQuant.lot_id.is_(None) if lot_id is None else StockQuant.lot_id == lot_id]
    if create:
        db.execute(pg_insert(StockQuant).values(product_id=product_id, location_id=location_id, lot_id=lot_id, qty=0,
                                                reserved_qty=0, in_date=at or datetime.now(UTC))
                   .on_conflict_do_nothing())
    db.flush()  # the read below replaces what is in memory, so changes made so far must be written first
    return db.scalar(select(StockQuant).where(*key).with_for_update().execution_options(populate_existing=True))


def on_hand(db: Session, product_id: int, lot_id: int | None = None, warehouse_id: int | None = None) -> Decimal:
    q = select(func.coalesce(func.sum(StockQuant.qty), 0)).join(Location).where(StockQuant.product_id == product_id)
    if lot_id is not None:
        q = q.where(StockQuant.lot_id == lot_id)
    if warehouse_id is not None:
        q = q.where(Location.warehouse_id == warehouse_id)
    return D(db.scalar(q))


def _consume_layers(db: Session, product: Product, qty: Decimal) -> Decimal:
    """Use up the oldest cost layers; return the total cost of qty."""
    total, left = ZERO, qty
    db.flush()
    layers = db.scalars(select(CostLayer).where(CostLayer.product_id == product.id, CostLayer.remaining_qty > 0)
                        .order_by(CostLayer.created_at, CostLayer.id).with_for_update()
                        .execution_options(populate_existing=True))
    for layer in layers:
        take = min(layer.remaining_qty, left)
        layer.remaining_qty -= take
        total += take * layer.unit_cost
        left -= take
        if left <= 0:
            break
    if left > 0:  # layers ran out (should not happen); value the rest at average cost
        total += left * product.avg_cost
    return total


# ---------------------------------------------------------------- the one way to move stock


def post_move(db: Session, op: StockOperation, product: Product, qty, from_loc: Location, to_loc: Location, *,
              lot: Lot | None = None, unit_cost=None, user: User | None = None, at: datetime | None = None,
              packaging: Packaging | None = None, entered_qty=None, note: str | None = None,
              release_reserved=None, po_line_id: int | None = None, so_line_id: int | None = None) -> StockMove:
    qty = D(qty)
    at = at or datetime.now(UTC)
    product = lock_products(db, [product.id]).get(product.id, product)
    if qty <= 0:
        raise StockError("Quantities must be more than zero.")
    if qty.quantize(Decimal(1).scaleb(-product.uom.decimals)) != qty:
        raise StockError(f"{product.sku} is counted in whole {product.uom.name.lower()}s." if product.uom.decimals == 0
                         else f"{product.sku} allows at most {product.uom.decimals} decimals.")
    if not product.is_active:
        raise StockError(f"{product.sku} is archived. Restore it before moving stock.")
    if from_loc.id == to_loc.id:
        raise StockError("Pick a different location to move to.")
    for loc in (from_loc, to_loc):
        if not loc.is_active:
            raise StockError(f"Location {loc.full_code} is switched off.")
    src_in, dst_in = from_loc.usage in HOLDS_STOCK, to_loc.usage in HOLDS_STOCK
    if not src_in and not dst_in:
        raise StockError("A move must start or end in a warehouse location.")
    if product.tracking != "none" and lot is None:
        raise StockError(f"{product.sku} needs a {'serial' if product.tracking == 'serial' else 'lot'} number.")
    if product.tracking == "none" and lot is not None:
        raise StockError(f"{product.sku} is not tracked by lot.")
    if lot is not None and lot.product_id != product.id:
        raise StockError("That lot belongs to another product.")
    if product.tracking == "serial":
        if qty != 1:
            raise StockError(f"{product.sku} is serialised: move one serial number at a time (quantity 1).")
        if dst_in and not src_in and on_hand(db, product.id, lot.id) > 0:
            raise StockError(f"Serial number {lot.code} of {product.sku} is already in stock.")

    if to_loc.usage == "customer" and is_expired(lot, at.date()):
        raise StockError(f"{product.sku} lot {lot.code} expired on {lot.expiry_date.isoformat()}, so it can't go to a customer. "
                         "Pick another lot, or scrap this one.")

    lot_id = lot.id if lot else None
    if src_in:
        quant = _quant(db, product.id, from_loc.id, lot_id, create=False, at=at)
        if quant is not None and release_reserved:
            quant.reserved_qty -= min(D(release_reserved), quant.reserved_qty)
        available = (quant.qty - quant.reserved_qty) if quant else ZERO
        if available < qty:
            what = f"{product.sku}" + (f" lot {lot.code}" if lot else "")
            raise StockError(f"Only {fmt_qty(available)} {product.uom.symbol} of {what} available at {from_loc.full_code}."
                             + (f" Another {fmt_qty(quant.reserved_qty)} is held for sales orders." if quant and quant.reserved_qty else ""))

    # valuation
    value = ZERO
    if dst_in and not src_in:  # coming into stock
        cost = D(unit_cost) if unit_cost not in (None, "") else (product.standard_cost or product.avg_cost or ZERO)
        if cost < 0:
            raise StockError("Cost can't be negative.")
        before = on_hand(db, product.id)
        if before + qty > 0:
            product.avg_cost = cost4((before * product.avg_cost + qty * cost) / (before + qty))
        value = money(qty * cost)
        unit_cost = cost
    elif src_in and not dst_in:  # leaving stock
        total = _consume_layers(db, product, qty)
        unit_cost = cost4(total / qty) if product.costing_method == "fifo" else product.avg_cost
        value = -money(qty * unit_cost)
    else:  # between two of our own locations
        unit_cost = product.avg_cost

    if src_in:
        quant.qty -= qty
        if quant.qty == 0 and quant.reserved_qty == 0:
            db.delete(quant)
    if dst_in:
        q2 = _quant(db, product.id, to_loc.id, lot_id, create=True, at=at)
        if src_in and quant is not None and q2.qty == 0:
            q2.in_date = quant.in_date  # keep the original arrival date for FIFO
        q2.qty += qty

    move = StockMove(operation_id=op.id, kind=op.kind, product_id=product.id, lot_id=lot_id, qty=qty,
                     entered_qty=D(entered_qty) if entered_qty is not None else None,
                     packaging_id=packaging.id if packaging else None, from_location_id=from_loc.id,
                     to_location_id=to_loc.id, unit_cost=cost4(D(unit_cost)), value=value,
                     created_by_id=user.id if user else None, created_at=at, note=note or None,
                     po_line_id=po_line_id, so_line_id=so_line_id)
    db.add(move)
    db.flush()
    if dst_in and not src_in:
        db.add(CostLayer(product_id=product.id, move_id=move.id, qty=qty, remaining_qty=qty,
                         unit_cost=cost4(D(unit_cost)), created_at=at))
    db.flush()
    return move


def stock_value(db: Session, product: Product, qty: Decimal | None = None) -> Decimal:
    """Value of what is on hand: remaining FIFO layers, or quantity x average cost."""
    if product.costing_method == "fifo":
        v = db.scalar(select(func.coalesce(func.sum(CostLayer.remaining_qty * CostLayer.unit_cost), 0))
                      .where(CostLayer.product_id == product.id))
        return money(D(v))
    qty = on_hand(db, product.id) if qty is None else qty
    return money(qty * product.avg_cost)


def reserve(db: Session, product_id: int, location_id: int, lot_id: int | None, qty: Decimal) -> None:
    q = _quant(db, product_id, location_id, lot_id, create=False, at=None)
    if q is None or q.qty - q.reserved_qty < qty:
        raise StockError("That stock is no longer free to reserve. Try again.")
    q.reserved_qty += qty
    db.flush()


def unreserve(db: Session, product_id: int, location_id: int, lot_id: int | None, qty: Decimal) -> None:
    q = _quant(db, product_id, location_id, lot_id, create=False, at=None)
    if q is not None:
        q.reserved_qty -= min(qty, q.reserved_qty)
        db.flush()
