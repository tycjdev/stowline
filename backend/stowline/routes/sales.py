"""Sales orders, stock reservation, wave picking, packing into SSCC-labelled packages, and shipments."""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from stowline import audit, events, gs1
from stowline.auth import can, check_warehouse, need, require_user
from stowline.db import get_db
from stowline.models import (
    INCOTERMS, SHIP_STATUS, Carrier, Invoice, Location, Lot, Package, PackageLine, Partner, PickWave, Product,
    Reservation, SalesOrder, SalesOrderLine, Shipment, StockMove, User, Warehouse,
)
from stowline.money import D, ZERO, next_doc_number, price_line, tax_or_default, to_base, total_doc
from stowline.routes.common import app_settings, clean_text, iso, num
from stowline.routes.lines import LineIn, doc_money, line_out, money_out, set_lines
from stowline.routes.partners import open_balance
from stowline.routes.stock import allocate
from stowline.stock import (
    StockError, create_operation, fmt_qty, is_expired, lock_products, next_number, post_move, reserve, unreserve,
    virtual_location,
)

router = APIRouter(prefix="/api", tags=["sales"])
OPEN = ("draft", "confirmed", "picking", "packed", "partial")


def _so(db: Session, sid: int, lock: bool = False) -> SalesOrder:
    stmt = select(SalesOrder).where(SalesOrder.id == sid)
    so = db.scalar(stmt.with_for_update(of=SalesOrder).execution_options(populate_existing=True) if lock else stmt)
    if so is None:
        raise HTTPException(404, "That sales order doesn't exist.")
    return so


def _packing_location(db: Session, warehouse_id: int) -> Location:
    loc = db.scalar(select(Location).where(Location.warehouse_id == warehouse_id, Location.role == "packing",
                                           Location.is_active).order_by(Location.id))
    if loc is None:
        raise HTTPException(422, "This warehouse has no packing location. Add one with use 'Packing'.")
    return loc


def so_out(so: SalesOrder, full: bool = True) -> dict:
    d = {"id": so.id, "number": so.number, "status": so.status, "customer_id": so.customer_id, "customer": so.customer.name,
         "warehouse_id": so.warehouse_id, "warehouse": so.warehouse.code, "order_date": iso(so.order_date),
         "requested_date": iso(so.requested_date), "customer_ref": so.customer_ref, "ship_to": so.ship_to,
         "incoterm": so.incoterm, "incoterm_place": so.incoterm_place, "carrier_id": so.carrier_id,
         "carrier": so.carrier.name if so.carrier else None, "payment_terms_days": so.payment_terms_days,
         "wave_id": so.wave_id, "created_at": iso(so.created_at), "confirmed_at": iso(so.confirmed_at), **money_out(so)}
    base = sum((ln.qty_base for ln in so.lines), ZERO) or Decimal(1)
    d["reserved_pct"] = round(100 * float(sum(ln.qty_reserved + ln.qty_picked + ln.qty_shipped for ln in so.lines) / base))
    d["shipped_pct"] = round(100 * float(sum(ln.qty_shipped for ln in so.lines) / base))
    d["invoiced_pct"] = round(100 * float(sum(ln.qty_invoiced for ln in so.lines) / base))
    if full:
        d["lines"] = [{**line_out(ln), "qty_reserved": num(ln.qty_reserved), "qty_picked": num(ln.qty_picked),
                       "qty_shipped": num(ln.qty_shipped), "qty_invoiced": num(ln.qty_invoiced),
                       "qty_returned": num(ln.qty_returned),
                       "qty_backorder": num(max(ZERO, ln.qty_base - ln.qty_reserved - ln.qty_picked - ln.qty_shipped))}
                      for ln in so.lines]
    return d


class SOIn(BaseModel):
    customer_id: int | None = None
    warehouse_id: int | None = None
    order_date: date | None = None
    requested_date: date | None = None
    customer_ref: str | None = None
    ship_to: str | None = None
    currency: str | None = None
    fx_rate: Decimal | None = None
    prices_include_tax: bool | None = None
    incoterm: str | None = None
    incoterm_place: str | None = None
    carrier_id: int | None = None
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = None
    lines: list[LineIn] | None = None


def _apply_so(db: Session, so: SalesOrder, body: SOIn, me: User) -> None:
    s = app_settings(db)
    if body.customer_id is not None:
        c = db.get(Partner, body.customer_id)
        if c is None or not c.is_customer or not c.is_active:
            raise HTTPException(422, "Pick a customer.")
        if so.customer_id != c.id:
            so.customer_id = c.id
            so.ship_to = so.ship_to or c.shipping_address or c.billing_address
            so.incoterm = so.incoterm or c.incoterm
            so.incoterm_place = so.incoterm_place or c.incoterm_place
            if so.payment_terms_days is None:
                so.payment_terms_days = c.payment_terms_days
    if body.warehouse_id is not None:
        if not db.get(Warehouse, body.warehouse_id):
            raise HTTPException(422, "Pick a warehouse.")
        check_warehouse(me, body.warehouse_id)
        so.warehouse_id = body.warehouse_id
    for k in ("order_date", "requested_date", "payment_terms_days"):
        if k in body.model_fields_set:
            setattr(so, k, getattr(body, k))
    if body.customer_ref is not None:
        so.customer_ref = clean_text(body.customer_ref, 80, "Customer reference") or None
    if body.ship_to is not None:
        so.ship_to = clean_text(body.ship_to, 1000, "Ship to")
    if body.incoterm is not None:
        inc = body.incoterm.upper() or None
        if inc and inc not in INCOTERMS:
            raise HTTPException(422, "Pick an Incoterm from the list.")
        so.incoterm = inc
    if body.incoterm_place is not None:
        so.incoterm_place = clean_text(body.incoterm_place, 80, "Incoterm place") or None
    if "carrier_id" in body.model_fields_set:
        if body.carrier_id and not db.get(Carrier, body.carrier_id):
            raise HTTPException(422, "Pick a carrier.")
        so.carrier_id = body.carrier_id or None
    if body.notes is not None:
        so.notes = clean_text(body.notes, 4000, "Notes")
    c = db.get(Partner, so.customer_id)
    code = body.currency or so.currency or c.currency
    so.currency, so.fx_rate, decimals = doc_money(db, code, body.fx_rate if body.fx_rate else (so.fx_rate if so.currency == (code or "").upper() else None))
    if body.prices_include_tax is not None:
        so.prices_include_tax = body.prices_include_tax
    elif so.id is None:
        so.prices_include_tax = s.prices_include_tax
    if body.lines is not None:
        if not body.lines:
            raise HTTPException(422, "Add at least one line.")
        set_lines(db, so, SalesOrderLine, body.lines, side="sales", partner_tax=c.tax_id_default,
                  include_tax=so.prices_include_tax, decimals=decimals, fx_rate=so.fx_rate)
    else:
        for ln in so.lines:
            price_line(ln, tax_or_default(db, ln.tax_id, side="sales"), so.prices_include_tax, decimals)
        total_doc(so)


@router.get("/sales-orders")
def list_sos(q: str = "", status: str = "", customer_id: int | None = None, warehouse_id: int | None = None,
             wave: str = "", page: int = 1, db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(SalesOrder).join(Partner, SalesOrder.customer_id == Partner.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(SalesOrder.number.ilike(like), Partner.name.ilike(like), SalesOrder.customer_ref.ilike(like)))
    if status == "open":
        stmt = stmt.where(SalesOrder.status.in_(OPEN))
    elif status == "to_pick":
        stmt = stmt.where(SalesOrder.status.in_(("confirmed", "partial", "picking")))
    elif status:
        stmt = stmt.where(SalesOrder.status == status)
    if customer_id:
        stmt = stmt.where(SalesOrder.customer_id == customer_id)
    if warehouse_id:
        stmt = stmt.where(SalesOrder.warehouse_id == warehouse_id)
    if wave == "none":
        stmt = stmt.where(SalesOrder.wave_id.is_(None))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(SalesOrder.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [so_out(x, full=False) for x in rows]}


@router.post("/sales-orders")
def create_so(body: SOIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("sales.edit"))):
    if not body.customer_id or not body.warehouse_id or not body.lines:
        raise HTTPException(422, "Pick a customer and a warehouse, and add at least one line.")
    so = SalesOrder(number=next_doc_number(db, "SO"), status="draft", order_date=body.order_date or date.today(),
                    created_by_id=me.id, currency="", lines=[], ship_to="")
    _apply_so(db, so, body, me)
    db.add(so)
    db.flush()
    audit.record(db, me, "create", "sales_order", so.id, f"Created {so.number} for {so.customer.name}", request=request)
    db.commit()
    return get_so(so.id, db, me)


@router.get("/sales-orders/{sid}")
def get_so(sid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    so = _so(db, sid)
    d = so_out(so)
    d["reservations"] = pick_rows(db, [so])
    d["shipments"] = [shipment_out(sh, full=False) for sh in db.scalars(select(Shipment).where(Shipment.sales_order_id == so.id).order_by(Shipment.id))]
    d["invoices"] = [{"id": i.id, "number": i.number, "kind": i.kind, "status": i.status, "total": num(i.total)}
                     for i in db.scalars(select(Invoice).where(Invoice.sales_order_id == so.id).order_by(Invoice.id))]
    return d


@router.patch("/sales-orders/{sid}")
def update_so(sid: int, body: SOIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("sales.edit"))):
    so = _so(db, sid, lock=True)
    if so.status != "draft":
        raise HTTPException(409, "Only a draft can be changed. Cancel the reservations by sending it back to draft first.")
    check_warehouse(me, so.warehouse_id)
    _apply_so(db, so, body, me)
    audit.record(db, me, "update", "sales_order", so.id, f"Changed {so.number}", request=request)
    db.commit()
    return get_so(so.id, db, me)


# ---------------------------------------------------------------- reservation


def _product_ids(*orders: SalesOrder) -> list[int]:
    return [ln.product_id for so in orders for ln in so.lines]


def _reservations(db: Session, line_id: int) -> list[Reservation]:
    return list(db.scalars(select(Reservation).where(Reservation.so_line_id == line_id).order_by(Reservation.id)
                           .execution_options(populate_existing=True)))


def _set_progress(so: SalesOrder) -> None:
    """Work out picking, packed, partial... from the quantities on the lines."""
    picked = any(ln.qty_picked > 0 for ln in so.lines)
    held = any(ln.qty_reserved > 0 for ln in so.lines)
    if so.lines and all(ln.qty_shipped >= ln.qty_base for ln in so.lines):
        so.status = "shipped"
    elif picked:
        so.status = "picking" if held else "packed"
    else:
        so.status = "partial" if any(ln.qty_shipped > 0 for ln in so.lines) else "confirmed"


def _reserve_order(db: Session, so: SalesOrder) -> list[str]:
    """Hold stock for whatever isn't held yet. Returns lines that could only be partly held (backorders)."""
    products = lock_products(db, _product_ids(so))
    short = []
    for ln in so.lines:
        for r in _reservations(db, ln.id):  # a lot that expired while it was held is swapped for a fresh one
            if r.location.role != "packing" and is_expired(r.lot):
                _drop(db, ln, r)
        need_qty = ln.qty_base - ln.qty_reserved - ln.qty_picked - ln.qty_shipped
        if need_qty <= 0:
            continue
        p = products[ln.product_id]
        plan = allocate(db, p, need_qty, warehouse_id=so.warehouse_id, partial=True)
        missing = need_qty - sum((t for _q, t in plan), ZERO)
        if missing > 0:
            short.append(f"{p.sku}: {fmt_qty(missing)} {p.uom.symbol} on backorder")
        for qt, take in plan:
            reserve(db, p.id, qt.location_id, qt.lot_id, take)
            db.add(Reservation(so_line_id=ln.id, product_id=p.id, location_id=qt.location_id, lot_id=qt.lot_id, qty=take))
            ln.qty_reserved += take
    db.flush()
    return short


def _drop(db: Session, ln: SalesOrderLine, r: Reservation) -> None:
    unreserve(db, r.product_id, r.location_id, r.lot_id, r.qty)
    ln.qty_reserved -= r.qty
    db.delete(r)
    db.flush()


def _release(db: Session, so: SalesOrder) -> None:
    """Free everything held for the order in the bins. Picked goods are handled by _put_back."""
    lock_products(db, _product_ids(so))
    for ln in so.lines:
        for r in _reservations(db, ln.id):
            if r.location.role != "packing":
                _drop(db, ln, r)


def _put_back(db: Session, so: SalesOrder, me: User, keep_held: bool) -> list[str]:
    """Take picked goods from the packing area back to the bins they came from, and undo packages not handed over yet.
    Returns what to carry where, for the person doing it."""
    lock_products(db, _product_ids(so))
    for sh in db.scalars(select(Shipment).where(Shipment.sales_order_id == so.id, Shipment.status.in_(("packing", "ready")))
                         .with_for_update(of=Shipment)):
        sh.status, sh.status_note = "cancelled", "The packed goods went back to the shelves."
    op, notes = None, []
    for ln in so.lines:
        for r in _reservations(db, ln.id):
            if r.location.role != "packing":
                continue
            if op is None:
                op = create_operation(db, "transfer", me, so.warehouse, reference=so.number, note="Picked goods put back")
            p, lot, left = db.get(Product, r.product_id), r.lot, r.qty
            for src, qty in _came_from(db, so, ln, r, left):
                post_move(db, op, p, qty, r.location, src, lot=lot, user=me, release_reserved=qty, so_line_id=ln.id,
                          note=f"{so.number}: put back")
                if keep_held:
                    reserve(db, p.id, src.id, r.lot_id, qty)
                    db.add(Reservation(so_line_id=ln.id, product_id=p.id, location_id=src.id, lot_id=r.lot_id, qty=qty))
                    ln.qty_reserved += qty
                notes.append(f"{fmt_qty(qty)} {p.uom.symbol} {p.sku}" + (f" lot {lot.code}" if lot else "") + f" to {src.full_code}")
            ln.qty_picked -= r.qty
            db.delete(r)
            db.flush()
    return notes


def _came_from(db: Session, so: SalesOrder, ln: SalesOrderLine, r: Reservation, qty: Decimal) -> list[tuple[Location, Decimal]]:
    out, left = [], qty
    lot = StockMove.lot_id.is_(None) if r.lot_id is None else StockMove.lot_id == r.lot_id
    for m in db.scalars(select(StockMove).where(StockMove.so_line_id == ln.id, StockMove.kind == "pick", lot,
                                                StockMove.to_location_id == r.location_id).order_by(StockMove.id.desc())):
        if left <= 0:
            break
        if m.from_location.is_active:
            out.append((m.from_location, min(m.qty, left)))
            left -= out[-1][1]
    if left > 0:
        home = db.scalar(select(Location).where(Location.warehouse_id == so.warehouse_id, Location.is_active,
                                                Location.role.in_(("storage", "picking", "receiving")))
                         .order_by(Location.role.desc(), Location.id))
        if home is None:
            raise StockError(f"{so.warehouse.code} has no storage location to put the goods back in.")
        out.append((home, left))
    return out


class SOAction(BaseModel):
    action: str  # confirm, reserve, unpick, cancel, to_draft, close
    force: bool = False


@router.post("/sales-orders/{sid}/action")
def so_action(sid: int, body: SOAction, request: Request, db: Session = Depends(get_db), me: User = Depends(need("sales.edit"))):
    so = _so(db, sid, lock=True)
    check_warehouse(me, so.warehouse_id)
    a, warnings, put_back = body.action, [], []
    shipped = any(ln.qty_shipped > 0 for ln in so.lines)
    working = ("confirmed", "picking", "packed", "partial")
    try:
        if a == "confirm" and so.status == "draft":
            c = db.scalar(select(Partner).where(Partner.id == so.customer_id).with_for_update(of=Partner, key_share=True)
                          .execution_options(populate_existing=True))
            if c.credit_limit is not None:
                owed = D(open_balance(db, c.id)["receivable_base"])
                if owed + to_base(so.total, so.fx_rate) > c.credit_limit and not (body.force and me.role == "admin"):
                    raise HTTPException(409, f"This order would take {c.name} over their credit limit of "
                                             f"{c.credit_limit:,.2f} (they owe {owed:,.2f}). An admin can confirm it anyway.")
            warnings = _reserve_order(db, so)
            so.status, so.confirmed_at = "confirmed", datetime.now(UTC)
            events.emit(db, "sales_order.confirmed", {"id": so.id, "number": so.number, "backorders": warnings})
        elif a == "reserve" and so.status in working:
            warnings = _reserve_order(db, so)
            _set_progress(so)
        elif a == "unpick" and so.status in working and any(ln.qty_picked > 0 for ln in so.lines):
            put_back = _put_back(db, so, me, keep_held=True)
            _set_progress(so)
        elif a in ("to_draft", "cancel") and so.status in ("draft", *working) and not shipped:
            if any(ln.qty_invoiced > 0 for ln in so.lines):
                raise HTTPException(409, "This order is already invoiced. Make a credit note for the invoice first.")
            put_back = _put_back(db, so, me, keep_held=False)
            _release(db, so)
            so.status, so.wave_id = ("draft" if a == "to_draft" else "cancelled"), None
        elif a == "close" and so.status in (*working, "shipped") and shipped:
            put_back = _put_back(db, so, me, keep_held=False)
            _release(db, so)
            so.status = "closed"
        else:
            raise HTTPException(409, f"You can't {a.replace('_', ' ')} an order that is {so.status}." +
                                (" Part of it has shipped. Close it to drop the rest." if shipped and a in ("cancel", "to_draft") else ""))
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    audit.record(db, me, a, "sales_order", so.id, f"{so.number}: {a}", request=request)
    db.commit()
    return {**get_so(so.id, db, me), "warnings": warnings, "put_back": put_back}


@router.post("/sales-orders/{sid}/unpick")
def unpick_order(sid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    """Undo picking: the goods go back to their bins and stay held for the order."""
    return so_action(sid, SOAction(action="unpick"), request, db, me)


# ---------------------------------------------------------------- picking (per order or per wave)


def pick_rows(db: Session, orders: list[SalesOrder]) -> list[dict]:
    rows = []
    for so in orders:
        for ln in so.lines:
            for r in db.scalars(select(Reservation).where(Reservation.so_line_id == ln.id)):
                rows.append({"reservation_id": r.id, "order": so.number, "order_id": so.id, "so_line_id": ln.id,
                             "sku": ln.product.sku, "product": ln.product.name, "uom": ln.product.uom.symbol,
                             "location": r.location.full_code, "location_id": r.location_id,
                             "picked": r.location.role == "packing", "pick_sequence": r.location.pick_sequence or 0,
                             "lot": r.lot.code if r.lot else None, "expiry": iso(r.lot.expiry_date) if r.lot else None,
                             "qty": num(r.qty)})
    rows.sort(key=lambda x: (x["picked"], x["pick_sequence"], x["location"], x["sku"]))
    return rows


def _pick(db: Session, orders: list[SalesOrder], me: User, only: dict[int, Decimal] | None = None):
    """Move reserved stock from the bins to the packing area. The reservation moves with it."""
    if not orders:
        return None
    wh = orders[0].warehouse
    pack = _packing_location(db, wh.id)
    lock_products(db, _product_ids(*orders))
    op = create_operation(db, "pick", me, wh, reference=", ".join(o.number for o in orders)[:80])
    count = 0
    for so in orders:
        for ln in so.lines:
            for r in _reservations(db, ln.id):
                if r.location_id == pack.id or (only is not None and r.id not in only):
                    continue
                qty = min(only[r.id], r.qty) if only is not None else r.qty
                p, lot = db.get(Product, r.product_id), db.get(Lot, r.lot_id) if r.lot_id else None
                if is_expired(lot):
                    raise StockError(f"{p.sku} lot {lot.code} on {so.number} expired on {lot.expiry_date.isoformat()}. "
                                     "Press Reserve again on the order to hold a fresh lot.")
                post_move(db, op, p, qty, db.get(Location, r.location_id), pack, lot=lot, user=me,
                          release_reserved=qty, so_line_id=ln.id)
                reserve(db, p.id, pack.id, r.lot_id, qty)
                held = db.scalar(select(Reservation).where(Reservation.so_line_id == ln.id, Reservation.location_id == pack.id,
                                                          Reservation.lot_id.is_(None) if r.lot_id is None else Reservation.lot_id == r.lot_id))
                if held:
                    held.qty += qty
                else:
                    db.add(Reservation(so_line_id=ln.id, product_id=p.id, location_id=pack.id, lot_id=r.lot_id, qty=qty))
                r.qty -= qty
                if r.qty <= 0:
                    db.delete(r)
                ln.qty_reserved -= qty
                ln.qty_picked += qty
                count += 1
        if any(ln.qty_picked > 0 for ln in so.lines) and so.status in ("confirmed", "partial", "picking", "packed"):
            _set_progress(so)
        db.flush()
    if not count:
        raise StockError("There is nothing reserved left to pick.")
    return op


class PickLineIn(BaseModel):
    reservation_id: int
    qty: Decimal = Field(gt=0)


class PickIn(BaseModel):
    lines: list[PickLineIn] | None = None  # to pick part; empty = everything reserved


@router.post("/sales-orders/{sid}/pick")
def pick_order(sid: int, body: PickIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    so = _so(db, sid, lock=True)
    check_warehouse(me, so.warehouse_id)
    if so.status not in ("confirmed", "picking", "partial", "packed"):
        raise HTTPException(409, f"An order that is {so.status} can't be picked.")
    only = {x.reservation_id: x.qty for x in body.lines} if body.lines else None
    try:
        op = _pick(db, [so], me, only)
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    audit.record(db, me, "post", "operation", op.id, f"{op.number}: picked {so.number}", request=request)
    db.commit()
    return {**get_so(so.id, db, me), "operation_id": op.id}


# ---------------------------------------------------------------- waves


def wave_out(db: Session, w: PickWave, full: bool = True) -> dict:
    orders = list(db.scalars(select(SalesOrder).where(SalesOrder.wave_id == w.id).order_by(SalesOrder.id)))
    d = {"id": w.id, "number": w.number, "warehouse_id": w.warehouse_id, "warehouse": w.warehouse.code, "status": w.status,
         "created_at": iso(w.created_at), "done_at": iso(w.done_at), "orders": [so_out(o, full=False) for o in orders]}
    if full:
        rows = pick_rows(db, orders)
        d["pick_list"] = rows
        d["to_pick"] = sum(1 for r in rows if not r["picked"])
    return d


class WaveIn(BaseModel):
    warehouse_id: int
    order_ids: list[int] = Field(min_length=1)


@router.get("/waves")
def list_waves(status: str = "", db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(PickWave).order_by(PickWave.id.desc()).limit(100)
    if status:
        stmt = stmt.where(PickWave.status == status)
    return [wave_out(db, w, full=False) for w in db.scalars(stmt)]


@router.post("/waves")
def create_wave(body: WaveIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    check_warehouse(me, body.warehouse_id)
    orders = list(db.scalars(select(SalesOrder).where(SalesOrder.id.in_(body.order_ids)).order_by(SalesOrder.id)
                             .with_for_update(of=SalesOrder)))
    if len(orders) != len(set(body.order_ids)):
        raise HTTPException(422, "Some of those orders don't exist.")
    for so in orders:
        if so.warehouse_id != body.warehouse_id:
            raise HTTPException(422, f"{so.number} ships from another warehouse.")
        if so.status not in ("confirmed", "picking", "partial"):
            raise HTTPException(422, f"{so.number} is {so.status}; confirm it first.")
        if so.wave_id:
            raise HTTPException(422, f"{so.number} is already in a wave.")
    w = PickWave(number=next_doc_number(db, "WAVE"), warehouse_id=body.warehouse_id, created_by_id=me.id)
    db.add(w)
    db.flush()
    for so in orders:
        so.wave_id = w.id
    audit.record(db, me, "create", "wave", w.id, f"{w.number}: {len(orders)} orders", request=request)
    db.commit()
    return wave_out(db, w)


@router.get("/waves/{wid}")
def get_wave(wid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    w = db.get(PickWave, wid)
    if w is None:
        raise HTTPException(404, "That wave doesn't exist.")
    return wave_out(db, w)


@router.post("/waves/{wid}/cancel")
def cancel_wave(wid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    """Drop a wave that wasn't picked. Its orders go back to the list and keep their stock."""
    w = db.scalar(select(PickWave).where(PickWave.id == wid).with_for_update(of=PickWave))
    if w is None or w.status != "open":
        raise HTTPException(409, "Only an open wave can be cancelled.")
    check_warehouse(me, w.warehouse_id)
    for so in db.scalars(select(SalesOrder).where(SalesOrder.wave_id == w.id).order_by(SalesOrder.id).with_for_update(of=SalesOrder)):
        so.wave_id = None
    w.status, w.done_at = "cancelled", datetime.now(UTC)
    audit.record(db, me, "cancel", "wave", w.id, f"{w.number}: cancelled", request=request)
    db.commit()
    return wave_out(db, w)


@router.post("/waves/{wid}/pick")
def pick_wave(wid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    w = db.scalar(select(PickWave).where(PickWave.id == wid).with_for_update(of=PickWave))
    if w is None or w.status != "open":
        raise HTTPException(409, "Only an open wave can be picked.")
    check_warehouse(me, w.warehouse_id)
    orders = list(db.scalars(select(SalesOrder).where(SalesOrder.wave_id == w.id).order_by(SalesOrder.id)
                             .with_for_update(of=SalesOrder).execution_options(populate_existing=True)))
    try:
        op = _pick(db, orders, me)
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    w.status, w.done_at = "done", datetime.now(UTC)
    audit.record(db, me, "post", "operation", op.id, f"{op.number}: picked wave {w.number}", request=request)
    db.commit()
    return wave_out(db, w)


# ---------------------------------------------------------------- packing and shipping


def shipment_out(sh: Shipment, full: bool = True) -> dict:
    url = None
    if sh.carrier and sh.carrier.tracking_url and sh.tracking_number:
        url = sh.carrier.tracking_url.replace("{tracking}", sh.tracking_number)
    d = {"id": sh.id, "number": sh.number, "sales_order_id": sh.sales_order_id, "order": sh.order.number,
         "customer": sh.order.customer.name, "customer_id": sh.order.customer_id, "warehouse_id": sh.warehouse_id,
         "status": sh.status, "carrier_id": sh.carrier_id, "carrier": sh.carrier.name if sh.carrier else None,
         "service": sh.service, "tracking_number": sh.tracking_number, "tracking_url": url, "incoterm": sh.incoterm,
         "incoterm_place": sh.incoterm_place, "ship_to": sh.ship_to, "shipping_cost": num(sh.shipping_cost),
         "created_at": iso(sh.created_at), "shipped_at": iso(sh.shipped_at), "delivered_at": iso(sh.delivered_at),
         "received_by": sh.received_by, "status_note": sh.status_note, "packages": len(sh.packages),
         "weight_kg": num(sum((p.weight_kg or 0 for p in sh.packages), Decimal(0)))}
    if full:
        d["package_list"] = [{"id": p.id, "sscc": p.sscc, "kind": p.kind, "weight_kg": num(p.weight_kg),
                              "dims": [num(p.length_cm), num(p.width_cm), num(p.height_cm)],
                              "lines": [{"so_line_id": pl.so_line_id, "product_id": pl.product_id, "sku": pl.product.sku,
                                         "product": pl.product.name, "uom": pl.product.uom.symbol,
                                         "lot": pl.lot.code if pl.lot else None,
                                         "expiry": iso(pl.lot.expiry_date) if pl.lot else None, "qty": num(pl.qty)}
                                        for pl in p.lines]} for p in sh.packages]
    return d


def new_sscc(db: Session) -> str:
    prefix = app_settings(db).gs1_company_prefix or "0000000"
    serial = next_number(db, "SSCC")
    body = "0" + prefix + str(serial).zfill(16 - len(prefix))
    return gs1.with_check_digit(body[-17:])


class PackageLineIn(BaseModel):
    so_line_id: int
    qty: Decimal = Field(gt=0)


class PackageIn(BaseModel):
    kind: str = "carton"
    weight_kg: Decimal | None = Field(default=None, ge=0)
    length_cm: Decimal | None = Field(default=None, ge=0)
    width_cm: Decimal | None = Field(default=None, ge=0)
    height_cm: Decimal | None = Field(default=None, ge=0)
    lines: list[PackageLineIn] | None = None  # in base units; none = everything picked


class ShipmentIn(BaseModel):
    carrier_id: int | None = None
    service: str = ""
    tracking_number: str = ""
    shipping_cost: Decimal | None = Field(default=None, ge=0)
    packages: list[PackageIn] = Field(default_factory=lambda: [PackageIn()])


@router.post("/sales-orders/{sid}/shipments")
def pack(sid: int, body: ShipmentIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("fulfil"))):
    """Pack picked goods into packages (each gets an SSCC). The shipment is ready to hand to the carrier."""
    so = _so(db, sid, lock=True)
    check_warehouse(me, so.warehouse_id)
    pack_loc = _packing_location(db, so.warehouse_id)
    if body.carrier_id and not db.get(Carrier, body.carrier_id):
        raise HTTPException(422, "Pick a carrier.")
    # what is picked and not yet in a package
    in_open = {}
    for sh in db.scalars(select(Shipment).where(Shipment.sales_order_id == so.id, Shipment.status.in_(("packing", "ready")))):
        for p in sh.packages:
            for pl in p.lines:
                in_open[(pl.so_line_id, pl.lot_id)] = in_open.get((pl.so_line_id, pl.lot_id), ZERO) + pl.qty
    free = {}  # so_line_id -> [(lot_id, qty)]
    for ln in so.lines:
        for r in db.scalars(select(Reservation).where(Reservation.so_line_id == ln.id, Reservation.location_id == pack_loc.id)):
            q = r.qty - in_open.get((ln.id, r.lot_id), ZERO)
            if q > 0:
                free.setdefault(ln.id, []).append([r.lot_id, q])
    if not free:
        raise HTTPException(409, "Nothing picked is waiting to be packed. Pick the order first.")
    sh = Shipment(number=next_doc_number(db, "SHIP"), sales_order_id=so.id, warehouse_id=so.warehouse_id, status="ready",
                  carrier_id=body.carrier_id or so.carrier_id, service=clean_text(body.service, 60, "Service") or None,
                  tracking_number=clean_text(body.tracking_number, 80, "Tracking number") or None,
                  incoterm=so.incoterm, incoterm_place=so.incoterm_place, ship_to=so.ship_to,
                  shipping_cost=body.shipping_cost, created_by_id=me.id)
    db.add(sh)
    for pk in body.packages:
        if pk.kind not in ("carton", "pallet", "envelope", "crate", "bag"):
            raise HTTPException(422, "A package is a carton, pallet, envelope, crate or bag.")
        p = Package(sscc=new_sscc(db), kind=pk.kind, weight_kg=pk.weight_kg, length_cm=pk.length_cm,
                    width_cm=pk.width_cm, height_cm=pk.height_cm)
        wanted = ({x.so_line_id: x.qty for x in pk.lines} if pk.lines
                  else {lid: sum((q for _l, q in lots), ZERO) for lid, lots in free.items()})
        for lid, qty in wanted.items():
            left = qty
            for slot in free.get(lid, []):
                take = min(slot[1], left)
                if take > 0:
                    ln = next(x for x in so.lines if x.id == lid)
                    p.lines.append(PackageLine(so_line_id=lid, product_id=ln.product_id, lot_id=slot[0], qty=take))
                    slot[1] -= take
                    left -= take
            if left > 0:
                raise HTTPException(422, "A package holds more than was picked for that line.")
        if not p.lines:
            raise HTTPException(422, "Each package needs something in it.")
        if p.weight_kg is None:
            p.weight_kg = sum((D(pl.qty) * D(db.get(Product, pl.product_id).weight_kg or 0) for pl in p.lines), ZERO) or None
        sh.packages.append(p)
    db.flush()
    audit.record(db, me, "create", "shipment", sh.id, f"{sh.number}: packed {len(sh.packages)} packages for {so.number}", request=request)
    db.commit()
    return shipment_out(sh)


@router.get("/shipments")
def list_shipments(q: str = "", status: str = "", page: int = 1, db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(Shipment).join(SalesOrder).join(Partner, SalesOrder.customer_id == Partner.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Shipment.number.ilike(like), Shipment.tracking_number.ilike(like), SalesOrder.number.ilike(like),
                              Partner.name.ilike(like)))
    if status == "open":
        stmt = stmt.where(Shipment.status.in_(("packing", "ready", "shipped", "in_transit")))
    elif status:
        stmt = stmt.where(Shipment.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Shipment.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [shipment_out(x, full=False) for x in rows]}


@router.get("/shipments/{shid}")
def get_shipment(shid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    sh = db.get(Shipment, shid)
    if sh is None:
        raise HTTPException(404, "That shipment doesn't exist.")
    return shipment_out(sh)


class ShipUpdate(BaseModel):
    status: str  # shipped, in_transit, delivered, failed, returned, cancelled
    carrier_id: int | None = None
    service: str | None = None
    tracking_number: str | None = None
    received_by: str | None = None
    note: str | None = None
    at: datetime | None = None


@router.post("/shipments/{shid}/status")
def update_shipment(shid: int, body: ShipUpdate, request: Request, db: Session = Depends(get_db), me: User = Depends(need("ship"))):
    order_id = db.scalar(select(Shipment.sales_order_id).where(Shipment.id == shid))
    if order_id is None:
        raise HTTPException(404, "That shipment doesn't exist.")
    so = _so(db, order_id, lock=True)  # the order first, then its shipment, like everywhere else
    sh = db.scalar(select(Shipment).where(Shipment.id == shid).with_for_update(of=Shipment)
                   .execution_options(populate_existing=True))
    check_warehouse(me, sh.warehouse_id)
    if body.status not in SHIP_STATUS:
        raise HTTPException(422, "Pick a status.")
    if body.carrier_id is not None:
        sh.carrier_id = body.carrier_id or None
    if body.service is not None:
        sh.service = clean_text(body.service, 60, "Service") or None
    if body.tracking_number is not None:
        sh.tracking_number = clean_text(body.tracking_number, 80, "Tracking number") or None
    now = body.at or datetime.now(UTC)
    flow = {"ready": ("shipped", "cancelled"), "shipped": ("in_transit", "delivered", "failed", "returned"),
            "in_transit": ("delivered", "failed", "returned"), "failed": ("in_transit", "delivered", "returned")}
    if body.status != sh.status and body.status not in flow.get(sh.status, ()):
        raise HTTPException(409, f"A shipment that is {sh.status.replace('_', ' ')} can't become {body.status.replace('_', ' ')}.")
    if body.status == "shipped" and sh.status == "ready":
        try:
            _ship(db, sh, so, me, now)
        except StockError as e:
            db.rollback()
            raise HTTPException(422, str(e))
    elif body.status == "cancelled":
        pass  # packed goods stay in the packing area, still held for the order
    elif body.status == "delivered":
        sh.delivered_at = now
        sh.received_by = clean_text(body.received_by, 120, "Received by") or sh.received_by
        events.emit(db, "shipment.delivered", {"id": sh.id, "number": sh.number, "order": so.number,
                                               "received_by": sh.received_by})
    sh.status = body.status
    if body.note:
        sh.status_note = clean_text(body.note, 300, "Note")
    audit.record(db, me, "update", "shipment", sh.id, f"{sh.number}: {body.status.replace('_', ' ')}", request=request)
    db.commit()
    return shipment_out(sh)


def _ship(db: Session, sh: Shipment, so: SalesOrder, me: User, now: datetime) -> None:
    if not sh.packages:
        raise StockError("This shipment has no packages.")
    pack_loc = _packing_location(db, so.warehouse_id)
    lock_products(db, _product_ids(so))
    customer = virtual_location(db, "customer")
    op = create_operation(db, "shipment", me, so.warehouse, partner=so.customer.name,
                          reference=(sh.tracking_number or sh.number), note=f"{sh.number} for {so.number}", at=now)
    op.source_type, op.source_id = "shipment", sh.id
    lines = {ln.id: ln for ln in so.lines}
    for p in sh.packages:
        for pl in p.lines:
            ln = lines[pl.so_line_id]
            r = db.scalar(select(Reservation).where(Reservation.so_line_id == ln.id, Reservation.location_id == pack_loc.id,
                                                    Reservation.lot_id.is_(None) if pl.lot_id is None else Reservation.lot_id == pl.lot_id))
            if r is None or r.qty < pl.qty:
                raise StockError(f"{ln.product.sku}: the packed goods are no longer in the packing area.")
            post_move(db, op, db.get(Product, pl.product_id), pl.qty, pack_loc, customer,
                      lot=db.get(Lot, pl.lot_id) if pl.lot_id else None, user=me, at=now, release_reserved=pl.qty,
                      so_line_id=ln.id, note=f"SSCC {p.sscc}")
            r.qty -= pl.qty
            if r.qty <= 0:
                db.delete(r)
            ln.qty_picked -= pl.qty
            ln.qty_shipped += pl.qty
    sh.operation_id, sh.shipped_at = op.id, now
    db.flush()
    _set_progress(so)
    events.emit(db, "shipment.shipped", {"id": sh.id, "number": sh.number, "order": so.number,
                                         "carrier": sh.carrier.name if sh.carrier else None, "tracking": sh.tracking_number})
    events.operation_posted(db, op)


_ = (can,)
