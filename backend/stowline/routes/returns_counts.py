"""Returns (RMA) from customers and to suppliers, counting sessions, and transfers through In transit."""

from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stowline import audit, events
from stowline.auth import check_warehouse, need, require_user
from stowline.db import get_db
from stowline.models import (
    Location, Lot, Partner, Product, PurchaseOrder, PurchaseOrderLine, Return, ReturnLine, SalesOrder, SalesOrderLine,
    Invoice, StockCount, StockCountLine, StockMove, StockOperation, StockQuant, User, Warehouse,
)
from stowline.money import D, ZERO, next_doc_number
from stowline.routes.common import clean_text, iso, num
from stowline.routes.stock import allocate, op_out
from stowline.stock import StockError, create_operation, fmt_qty, lock_products, lot_for, post_move, virtual_location

router = APIRouter(prefix="/api", tags=["returns, counts, transit"])


def _role_loc(db: Session, wh_id: int, role: str) -> Location | None:
    return db.scalar(select(Location).where(Location.warehouse_id == wh_id, Location.role == role, Location.is_active)
                     .order_by(Location.id))


# ---------------------------------------------------------------- returns


def return_out(r: Return) -> dict:
    return {"id": r.id, "number": r.number, "kind": r.kind, "status": r.status, "partner_id": r.partner_id,
            "partner": r.partner.name, "sales_order_id": r.sales_order_id, "purchase_order_id": r.purchase_order_id,
            "warehouse_id": r.warehouse_id, "warehouse": r.warehouse.code, "reason": r.reason, "notes": r.notes,
            "operation_id": r.operation_id, "credit_note_id": r.credit_note_id, "created_at": iso(r.created_at),
            "done_at": iso(r.done_at),
            "lines": [{"id": ln.id, "product_id": ln.product_id, "sku": ln.product.sku, "product": ln.product.name,
                       "uom": ln.product.uom.symbol, "tracking": ln.product.tracking, "lot_code": ln.lot_code,
                       "qty": num(ln.qty), "disposition": ln.disposition, "location_id": ln.location_id,
                       "so_line_id": ln.so_line_id, "po_line_id": ln.po_line_id} for ln in r.lines]}


def _codes(p: Product, text: str | None) -> list[str | None]:
    """The lot, or the serial numbers one by one."""
    if p.tracking == "serial":
        return [s.strip() for s in (text or "").replace(",", "\n").split("\n") if s.strip()]
    return [text]


def _check_returnable(db: Session, kind: str, lines, skip_return_id: int | None = None) -> None:
    """Lock the order lines and refuse to take back more than was shipped (or send back more than was received),
    counting this return and every other open one."""
    cls, col, done = ((SalesOrderLine, ReturnLine.so_line_id, "qty_shipped") if kind == "customer"
                      else (PurchaseOrderLine, ReturnLine.po_line_id, "qty_received"))
    wanted: dict[int, Decimal] = {}
    for ln in lines:
        key = ln.so_line_id if kind == "customer" else ln.po_line_id
        if key:
            wanted[key] = wanted.get(key, ZERO) + ln.qty
    if not wanted:
        return
    parent = SalesOrder if kind == "customer" else PurchaseOrder  # the orders first, like picking and receiving do
    db.scalars(select(parent.id).where(parent.id.in_(select(cls.order_id).where(cls.id.in_(wanted)))).order_by(parent.id)
               .with_for_update()).all()
    rows = {x.id: x for x in db.scalars(select(cls).where(cls.id.in_(wanted)).order_by(cls.id).with_for_update(of=cls)
                                        .execution_options(populate_existing=True))}
    pending = select(col, func.sum(ReturnLine.qty)).join(Return, ReturnLine.return_id == Return.id).where(
        col.in_(wanted), Return.status == "open").group_by(col)
    if skip_return_id:
        pending = pending.where(Return.id != skip_return_id)
    other = dict(db.execute(pending).all())
    for key, qty in wanted.items():
        x = rows[key]
        left = getattr(x, done) - x.qty_returned - (other.get(key, ZERO) if skip_return_id is None else ZERO)
        if qty > left:
            word = "shipped" if kind == "customer" else "received"
            raise HTTPException(422, f"{x.product.sku}: only {fmt_qty(max(ZERO, left))} {word} and not yet returned"
                                     + (" (another open return already covers the rest)." if other.get(key) and skip_return_id is None else "."))


class ReturnLineIn(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0)
    lot_code: str | None = None
    disposition: str = "restock"
    location_id: int | None = None
    so_line_id: int | None = None
    po_line_id: int | None = None


class ReturnIn(BaseModel):
    kind: str  # customer or supplier
    partner_id: int | None = None
    sales_order_id: int | None = None
    purchase_order_id: int | None = None
    warehouse_id: int | None = None
    reason: str = ""
    notes: str = ""
    lines: list[ReturnLineIn] = Field(min_length=1)


@router.get("/returns")
def list_returns(kind: str = "", status: str = "", db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(Return).order_by(Return.id.desc()).limit(200)
    if kind:
        stmt = stmt.where(Return.kind == kind)
    if status:
        stmt = stmt.where(Return.status == status)
    return [return_out(r) for r in db.scalars(stmt)]


@router.post("/returns")
def create_return(body: ReturnIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("returns.edit"))):
    if body.kind not in ("customer", "supplier"):
        raise HTTPException(422, "A return is from a customer or to a supplier.")
    so = db.get(SalesOrder, body.sales_order_id) if body.sales_order_id else None
    po = db.get(PurchaseOrder, body.purchase_order_id) if body.purchase_order_id else None
    partner = db.get(Partner, body.partner_id or (so.customer_id if so else po.supplier_id if po else 0))
    if partner is None:
        raise HTTPException(422, "Pick the customer or supplier.")
    wh_id = body.warehouse_id or (so.warehouse_id if so else po.warehouse_id if po else None)
    if not wh_id or not db.get(Warehouse, wh_id):
        raise HTTPException(422, "Pick a warehouse.")
    check_warehouse(me, wh_id)
    r = Return(number=next_doc_number(db, "RMA"), kind=body.kind, partner_id=partner.id, sales_order_id=so.id if so else None,
               purchase_order_id=po.id if po else None, warehouse_id=wh_id, reason=clean_text(body.reason, 200, "Reason"),
               notes=clean_text(body.notes, 2000, "Notes"), created_by_id=me.id)
    for li in body.lines:
        p = db.get(Product, li.product_id)
        if p is None:
            raise HTTPException(422, "Pick a product for every line.")
        if li.disposition not in ("restock", "quarantine", "scrap"):
            raise HTTPException(422, "Each line goes back to stock, to quarantine or to scrap.")
        if li.so_line_id:
            sl = db.get(SalesOrderLine, li.so_line_id)
            if sl is None or (so and sl.order_id != so.id) or sl.product_id != p.id:
                raise HTTPException(422, "A line points to another order.")
        if li.po_line_id:
            pl = db.get(PurchaseOrderLine, li.po_line_id)
            if pl is None or (po and pl.order_id != po.id) or pl.product_id != p.id:
                raise HTTPException(422, "A line points to another order.")
        if li.location_id:
            at = db.get(Location, li.location_id)
            if at is None or at.warehouse_id != wh_id:
                raise HTTPException(422, "Pick a location in the warehouse of the return.")
        r.lines.append(ReturnLine(product_id=p.id, qty=li.qty, lot_code=(li.lot_code or "").strip() or None,
                                  disposition=li.disposition, location_id=li.location_id, so_line_id=li.so_line_id,
                                  po_line_id=li.po_line_id))
    _check_returnable(db, body.kind, body.lines)
    db.add(r)
    db.flush()
    audit.record(db, me, "create", "return", r.id, f"{r.number}: {r.kind} return, {partner.name}", request=request)
    db.commit()
    return return_out(r)


@router.get("/returns/{rid}")
def get_return(rid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    r = db.get(Return, rid)
    if r is None:
        raise HTTPException(404, "That return doesn't exist.")
    return return_out(r)


@router.post("/returns/{rid}/cancel")
def cancel_return(rid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("returns.edit"))):
    r = db.scalar(select(Return).where(Return.id == rid).with_for_update(of=Return))
    if r is None or r.status != "open":
        raise HTTPException(409, "Only an open return can be cancelled.")
    check_warehouse(me, r.warehouse_id)
    r.status = "cancelled"
    audit.record(db, me, "cancel", "return", r.id, f"{r.number}: cancelled", request=request)
    db.commit()
    return return_out(r)


@router.post("/returns/{rid}/process")
def process_return(rid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("returns.edit"))):
    """Customer return: book the goods in (to stock, quarantine or scrap). Supplier return: send them out."""
    r = db.scalar(select(Return).where(Return.id == rid).with_for_update(of=Return))
    if r is None or r.status != "open":
        raise HTTPException(409, "Only an open return can be processed.")
    check_warehouse(me, r.warehouse_id)
    wh = db.get(Warehouse, r.warehouse_id)
    _check_returnable(db, r.kind, r.lines, skip_return_id=r.id)
    try:
        lock_products(db, [ln.product_id for ln in r.lines])
        op = create_operation(db, "return", me, wh, partner=r.partner.name, reference=r.number, note=r.reason)
        op.source_type, op.source_id = "return", r.id
        if r.kind == "customer":
            customer, scrap = virtual_location(db, "customer"), virtual_location(db, "scrap")
            for ln in r.lines:
                p = db.get(Product, ln.product_id)
                if ln.disposition == "restock":
                    dest = db.get(Location, ln.location_id) if ln.location_id else (_role_loc(db, wh.id, "storage") or _role_loc(db, wh.id, "receiving"))
                else:
                    dest = _role_loc(db, wh.id, "quarantine")
                if dest is None or dest.warehouse_id != wh.id:
                    raise StockError(f"{wh.code} needs a {'storage' if ln.disposition == 'restock' else 'quarantine'} location for returns.")
                cost = p.avg_cost
                if ln.so_line_id:
                    last = db.scalar(select(StockMove).where(StockMove.so_line_id == ln.so_line_id, StockMove.kind == "shipment")
                                     .order_by(StockMove.id.desc()))
                    cost = last.unit_cost if last else cost
                lots = _codes(p, ln.lot_code)
                if p.tracking == "serial" and Decimal(len(lots)) != ln.qty:
                    raise StockError(f"{p.sku}: enter the {fmt_qty(ln.qty)} serial numbers coming back.")
                for code in lots:
                    lot = lot_for(db, p, code) if p.tracking != "none" else None
                    q = 1 if p.tracking == "serial" else ln.qty
                    post_move(db, op, p, q, customer, dest, lot=lot, unit_cost=cost, user=me, so_line_id=ln.so_line_id,
                              note=f"{r.number}: {ln.disposition}")
                    if ln.disposition == "scrap":
                        post_move(db, op, p, q, dest, scrap, lot=lot, user=me, note=f"{r.number}: scrapped on return")
                if ln.so_line_id:
                    db.get(SalesOrderLine, ln.so_line_id).qty_returned += ln.qty
        else:
            supplier = virtual_location(db, "supplier")
            for ln in r.lines:
                p = db.get(Product, ln.product_id)
                codes = _codes(p, ln.lot_code)
                if p.tracking == "serial" and Decimal(len(codes)) != ln.qty:
                    raise StockError(f"{p.sku}: enter the {fmt_qty(ln.qty)} serial numbers going back.")
                plan = []
                for code in codes:
                    lot = lot_for(db, p, code, create=False) if p.tracking != "none" else None
                    plan += allocate(db, p, Decimal(1) if p.tracking == "serial" else ln.qty, location_id=ln.location_id,
                                     warehouse_id=wh.id, lot_id=lot.id if lot else None, allow_expired=True)
                for qt, take in plan:
                    post_move(db, op, p, take, db.get(Location, qt.location_id), supplier,
                              lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=me, po_line_id=ln.po_line_id,
                              note=f"{r.number}: back to supplier")
                if ln.po_line_id:
                    db.get(PurchaseOrderLine, ln.po_line_id).qty_returned += ln.qty
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    r.status, r.done_at, r.operation_id = "done", datetime.now(UTC), op.id
    events.operation_posted(db, op)
    events.emit(db, "return.received", {"id": r.id, "number": r.number, "kind": r.kind, "operation": op.number})
    audit.record(db, me, "post", "return", r.id, f"{r.number}: processed ({op.number})", request=request)
    db.commit()
    return return_out(r)


# ---------------------------------------------------------------- counting sessions


def _system(ln: StockCountLine) -> Decimal:
    """What the system had when the line was counted. Sales and receipts after that must not look like count differences."""
    return ln.expected_qty if ln.system_qty is None else ln.system_qty


def _quant_now(db: Session, ln: StockCountLine) -> Decimal:
    return D(db.scalar(select(StockQuant.qty).where(
        StockQuant.product_id == ln.product_id, StockQuant.location_id == ln.location_id,
        StockQuant.lot_id.is_(None) if ln.lot_id is None else StockQuant.lot_id == ln.lot_id)))


def count_out(c: StockCount, blind_for_user: bool) -> dict:
    lines = []
    for ln in c.lines:
        d = {"id": ln.id, "location_id": ln.location_id, "location": ln.location.full_code, "product_id": ln.product_id,
             "sku": ln.product.sku, "product": ln.product.name, "uom": ln.product.uom.symbol, "tracking": ln.product.tracking,
             "lot": ln.lot.code if ln.lot else None, "lot_id": ln.lot_id, "counted_qty": num(ln.counted_qty),
             "counted_at": iso(ln.counted_at), "pick_sequence": ln.location.pick_sequence or 0}
        if not blind_for_user:
            d["expected_qty"] = num(ln.expected_qty)
            d["difference"] = num(ln.counted_qty - _system(ln)) if ln.counted_qty is not None else None
            if ln.counted_qty is not None:
                d["expected_qty"] = num(_system(ln))
        lines.append(d)
    lines.sort(key=lambda x: (x["pick_sequence"], x["location"], x["sku"]))
    done = sum(1 for ln in c.lines if ln.counted_qty is not None)
    return {"id": c.id, "number": c.number, "warehouse_id": c.warehouse_id, "warehouse": c.warehouse.code, "status": c.status,
            "blind": c.blind, "scope": c.scope, "created_at": iso(c.created_at), "posted_at": iso(c.posted_at),
            "operation_id": c.operation_id, "lines_total": len(c.lines), "lines_counted": done, "lines": lines}


class CountIn(BaseModel):
    warehouse_id: int
    blind: bool = True
    zone: str | None = None
    location_ids: list[int] | None = None
    abc_class: str | None = None  # A, B or C from the ABC report
    product_ids: list[int] | None = None


@router.get("/counts")
def list_counts(db: Session = Depends(get_db), me: User = Depends(require_user)):
    return [{k: v for k, v in count_out(c, True).items() if k != "lines"}
            for c in db.scalars(select(StockCount).order_by(StockCount.id.desc()).limit(200))]


@router.post("/counts")
def create_count(body: CountIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.adjust"))):
    """Start a count: one line for each product and lot now in the chosen locations."""
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None:
        raise HTTPException(422, "Pick a warehouse.")
    check_warehouse(me, wh.id)
    stmt = (select(StockQuant).join(Location).where(Location.warehouse_id == wh.id, Location.usage == "internal",
                                                    Location.is_active, StockQuant.qty > 0))
    scope = []
    if body.zone:
        stmt = stmt.where(Location.zone == body.zone.upper())
        scope.append(f"zone {body.zone.upper()}")
    if body.location_ids:
        stmt = stmt.where(Location.id.in_(body.location_ids))
        scope.append(f"{len(body.location_ids)} locations")
    pids = set(body.product_ids or [])
    if body.abc_class:
        from stowline.routes.reports import abc_classes
        cls = abc_classes(db)
        pids |= {pid for pid, c in cls.items() if c == body.abc_class.upper()}
        scope.append(f"class {body.abc_class.upper()} products")
        if not pids:
            raise HTTPException(422, f"No products are in class {body.abc_class.upper()} yet.")
    if pids:
        stmt = stmt.where(StockQuant.product_id.in_(pids))
        if body.product_ids:
            scope.append(f"{len(body.product_ids)} products")
    quants = list(db.scalars(stmt))
    if not quants and not body.location_ids:
        raise HTTPException(422, "Nothing is in stock in that part of the warehouse.")
    c = StockCount(number=next_doc_number(db, "CNT"), warehouse_id=wh.id, blind=body.blind,
                   scope=", ".join(scope) or "whole warehouse", created_by_id=me.id)
    for q in quants:
        c.lines.append(StockCountLine(location_id=q.location_id, product_id=q.product_id, lot_id=q.lot_id, expected_qty=q.qty))
    db.add(c)
    db.flush()
    audit.record(db, me, "create", "count", c.id, f"{c.number}: count of {wh.code} ({c.scope}), {len(c.lines)} lines", request=request)
    db.commit()
    return count_out(c, False)


@router.get("/counts/{cid}")
def get_count(cid: int, db: Session = Depends(get_db), me: User = Depends(require_user)):
    c = db.get(StockCount, cid)
    if c is None:
        raise HTTPException(404, "That count doesn't exist.")
    hide = c.blind and c.status == "open" and me.role not in ("admin",)
    return count_out(c, hide)


class CountEntry(BaseModel):
    id: int | None = None  # existing line
    location_id: int | None = None  # or a new line for something found
    product_id: int | None = None
    lot_code: str | None = None
    counted_qty: Decimal = Field(ge=0)


class CountEntries(BaseModel):
    lines: list[CountEntry]


@router.post("/counts/{cid}/entries")
def enter_counts(cid: int, body: CountEntries, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.adjust"))):
    c = db.scalar(select(StockCount).where(StockCount.id == cid).with_for_update(of=StockCount))
    if c is None or c.status not in ("open", "review"):
        raise HTTPException(409, "This count is closed.")
    check_warehouse(me, c.warehouse_id)
    now = datetime.now(UTC)
    by_id = {ln.id: ln for ln in c.lines}
    for e in body.lines:
        if e.id:
            ln = by_id.get(e.id)
            if ln is None:
                raise HTTPException(422, "A line isn't part of this count.")
        else:
            loc, p = db.get(Location, e.location_id or 0), db.get(Product, e.product_id or 0)
            if loc is None or loc.warehouse_id != c.warehouse_id or p is None:
                raise HTTPException(422, "For something found, pick its location in this warehouse and the product.")
            try:
                lot = lot_for(db, p, e.lot_code) if p.tracking != "none" else None
            except StockError as err:
                raise HTTPException(422, str(err))
            ln = next((x for x in c.lines if x.location_id == loc.id and x.product_id == p.id and x.lot_id == (lot.id if lot else None)), None)
            if ln is None:
                ln = StockCountLine(location_id=loc.id, product_id=p.id, lot_id=lot.id if lot else None, expected_qty=0)
                c.lines.append(ln)
        ln.counted_qty, ln.counted_by_id, ln.counted_at = e.counted_qty, me.id, now
        ln.system_qty = _quant_now(db, ln)
    db.commit()
    return get_count(c.id, db, me)


class CountAction(BaseModel):
    action: str  # review, post, cancel, reopen


@router.post("/counts/{cid}/action")
def count_action(cid: int, body: CountAction, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.adjust"))):
    c = db.scalar(select(StockCount).where(StockCount.id == cid).with_for_update(of=StockCount))
    if c is None:
        raise HTTPException(404, "That count doesn't exist.")
    check_warehouse(me, c.warehouse_id)
    if body.action == "review" and c.status == "open":
        c.status = "review"
    elif body.action == "reopen" and c.status == "review":
        c.status = "open"
    elif body.action == "cancel" and c.status in ("open", "review"):
        c.status = "cancelled"
    elif body.action == "post" and c.status == "review":
        uncounted = [ln for ln in c.lines if ln.counted_qty is None]
        if uncounted:
            raise HTTPException(422, f"{len(uncounted)} lines aren't counted yet. Count them or enter 0.")
        adj = virtual_location(db, "adjustment")
        try:
            lock_products(db, [ln.product_id for ln in c.lines])
            op = create_operation(db, "count", me, c.warehouse, reason="count", reference=c.number, note=f"Count {c.number} ({c.scope})")
            op.source_type, op.source_id = "count", c.id
            for ln in c.lines:
                diff = D(ln.counted_qty) - _system(ln)
                if diff == 0:
                    continue
                p, loc = db.get(Product, ln.product_id), db.get(Location, ln.location_id)
                lot = db.get(Lot, ln.lot_id) if ln.lot_id else None
                note = f"Counted {fmt_qty(ln.counted_qty)} (system had {fmt_qty(_system(ln))})"
                if diff > 0:
                    post_move(db, op, p, diff, adj, loc, lot=lot, user=me, note=note)
                else:
                    post_move(db, op, p, -diff, loc, adj, lot=lot, user=me, note=note)
        except StockError as e:
            db.rollback()
            raise HTTPException(422, str(e))
        c.status, c.posted_at, c.operation_id = "posted", datetime.now(UTC), op.id
        events.operation_posted(db, op)
        events.emit(db, "count.posted", {"id": c.id, "number": c.number, "operation": op.number, "differences": len(op.moves)})
    else:
        raise HTTPException(409, f"You can't {body.action} a count that is {c.status}.")
    audit.record(db, me, body.action, "count", c.id, f"{c.number}: {body.action}", request=request)
    db.commit()
    return get_count(c.id, db, me)


# ---------------------------------------------------------------- in transit between warehouses


class TransitLine(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0)
    from_location_id: int
    lot_id: int | None = None


class TransitIn(BaseModel):
    dest_warehouse_id: int
    reference: str = ""
    note: str = ""
    lines: list[TransitLine] = Field(min_length=1, max_length=500)


@router.post("/transit")
def send_transit(body: TransitIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.move"))):
    """Ship stock to another warehouse. It sits in In transit (still valued) until the other side receives it."""
    dest = db.get(Warehouse, body.dest_warehouse_id)
    if dest is None:
        raise HTTPException(422, "Pick the warehouse it is going to.")
    transit = virtual_location(db, "transit")
    try:
        first = db.get(Location, body.lines[0].from_location_id)
        if first is None or first.warehouse_id is None:
            raise StockError("Pick where the goods leave from.")
        if first.warehouse_id == dest.id:
            raise StockError("For a move inside one warehouse, use Move stock.")
        check_warehouse(me, first.warehouse_id)
        lock_products(db, [ln.product_id for ln in body.lines])
        op = create_operation(db, "transfer", me, first.warehouse, reference=clean_text(body.reference, 80, "Reference"),
                              note=clean_text(body.note, 2000, "Note") or f"To {dest.code}")
        op.status, op.dest_warehouse_id = "in_transit", dest.id
        for ln in body.lines:
            p, src = db.get(Product, ln.product_id), db.get(Location, ln.from_location_id)
            if p is None or src is None or src.warehouse_id != first.warehouse_id:
                raise StockError("All lines must leave from the same warehouse.")
            for qt, take in allocate(db, p, ln.qty, location_id=src.id, lot_id=ln.lot_id):
                post_move(db, op, p, take, src, transit, lot=db.get(Lot, qt.lot_id) if qt.lot_id else None, user=me,
                          note=f"To {dest.code}")
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    events.operation_posted(db, op)
    audit.record(db, me, "post", "operation", op.id, f"{op.number}: sent to {dest.code} via In transit", request=request)
    db.commit()
    db.refresh(op)
    return op_out(op, me)


@router.get("/transit")
def list_transit(db: Session = Depends(get_db), me: User = Depends(require_user)):
    rows = db.scalars(select(StockOperation).where(StockOperation.status == "in_transit").order_by(StockOperation.id))
    return [{**op_out(o, me), "dest_warehouse": o.dest_warehouse.code if o.dest_warehouse else None} for o in rows]


class TransitReceiveIn(BaseModel):
    location_id: int | None = None


@router.post("/transit/{oid}/receive")
def receive_transit(oid: int, body: TransitReceiveIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.receive"))):
    op = db.scalar(select(StockOperation).where(StockOperation.id == oid).with_for_update(of=StockOperation))
    if op is None or op.status != "in_transit":
        raise HTTPException(409, "That transfer isn't in transit.")
    check_warehouse(me, op.dest_warehouse_id)
    dest = db.get(Location, body.location_id) if body.location_id else _role_loc(db, op.dest_warehouse_id, "receiving")
    if dest is None or dest.warehouse_id != op.dest_warehouse_id:
        raise HTTPException(422, "Pick a location in the receiving warehouse.")
    transit = virtual_location(db, "transit")
    try:
        lock_products(db, [m.product_id for m in op.moves])
        rec = create_operation(db, "transfer", me, op.dest_warehouse, reference=op.number, note=f"Received from {op.warehouse.code}")
        for m in [m for m in op.moves if m.to_location_id == transit.id]:
            post_move(db, rec, m.product, m.qty, transit, dest, lot=m.lot, user=me, note=f"From {op.number}")
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    op.status, op.received_at = "done", datetime.now(UTC)
    events.operation_posted(db, rec)
    audit.record(db, me, "post", "operation", rec.id, f"{rec.number}: received {op.number} into {dest.full_code}", request=request)
    db.commit()
    db.refresh(rec)
    return op_out(rec, me)


_ = (func,)
