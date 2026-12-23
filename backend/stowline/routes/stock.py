"""Stock operations (receive, transfer, adjust, issue), the ledger, balances, lots, low stock and scanning."""

import csv
import io
import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from stowline import audit, events, gs1
from stowline.auth import can, check_warehouse, need, require_user
from stowline.db import get_db
from stowline.models import (
    Location, Lot, Packaging, Product, ReorderRule, StockMove, StockOperation, StockQuant, User, Warehouse,
)
from stowline.routes.common import app_settings, clean_text, iso, num
from stowline.stock import (
    D, StockError, create_operation, fmt_qty, lock_products, lot_for, on_hand, post_move, to_base_qty, virtual_location,
)

router = APIRouter(prefix="/api", tags=["stock"])

ADJUST_REASONS = {"count": "Count correction", "damaged": "Damaged", "expired": "Expired", "lost": "Lost or stolen",
                  "found": "Found", "sample": "Sample / internal use", "other": "Other"}
TO_SCRAP = {"damaged", "expired"}


def _fail(e: StockError):
    raise HTTPException(422, str(e))


def _product(db: Session, pid: int) -> Product:
    p = db.get(Product, pid)
    if p is None:
        raise HTTPException(422, "One of the lines has no product. Pick a product for every line.")
    return p


def _location(db: Session, lid: int | None, what: str = "location") -> Location:
    loc = db.get(Location, lid or 0)
    if loc is None or loc.usage != "internal":
        raise HTTPException(422, f"Pick a {what}.")
    return loc


def _base_cost(product: Product, unit_cost, pack: Packaging | None):
    if unit_cost is None:
        return None
    return D(unit_cost) / pack.qty if pack else D(unit_cost)


def allocate(db: Session, product: Product, qty: Decimal, *, location_id: int | None = None,
             warehouse_id: int | None = None, lot_id: int | None = None, allow_expired: bool = False,
             partial: bool = False, lock: bool = True) -> list[tuple[StockQuant, Decimal]]:
    """Choose where to take stock from: first expiring first (FEFO), then first in (FIFO), then pick route.

    Expired lots are left out unless one is named or allow_expired is set (scrapping, sending back to a supplier).
    partial returns what there is instead of refusing."""
    if lock:
        lock_products(db, [product.id])
    db.flush()
    stmt = (select(StockQuant).join(Location, StockQuant.location_id == Location.id)
            .outerjoin(Lot, StockQuant.lot_id == Lot.id)
            .where(StockQuant.product_id == product.id, StockQuant.qty > StockQuant.reserved_qty, Location.is_active,
                   Location.usage == "internal"))
    if location_id:
        stmt = stmt.where(StockQuant.location_id == location_id)
    else:  # never pick automatically from quarantine, or from goods already picked for other orders
        stmt = stmt.where(Location.role.not_in(("quarantine", "packing", "shipping")))
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == warehouse_id)
    if lot_id:
        stmt = stmt.where(StockQuant.lot_id == lot_id)
    fresh = or_(Lot.expiry_date.is_(None), Lot.expiry_date >= date.today())
    usable = stmt if allow_expired or lot_id else stmt.where(fresh)
    usable = usable.order_by(Lot.expiry_date.asc().nulls_last(), StockQuant.in_date, Location.pick_sequence.nulls_last(),
                             Location.code).execution_options(populate_existing=True)
    out, left = [], qty
    for qt in db.scalars(usable):
        take = min(qt.qty - qt.reserved_qty, left)
        if product.tracking == "serial":
            take = min(take, Decimal(1))
        if take > 0:
            out.append((qt, take))
            left -= take
        if left <= 0:
            return out
    if partial:
        return out
    where = db.get(Location, location_id).full_code if location_id else (db.get(Warehouse, warehouse_id).code if warehouse_id else "stock")
    have = qty - left
    expired = Decimal(0)
    if not (allow_expired or lot_id):
        expired = sum((q.qty - q.reserved_qty for q in db.scalars(stmt.where(~fresh))), Decimal(0))
    raise StockError(f"Only {fmt_qty(have)} {product.uom.symbol} of {product.sku} available in {where} (needed {fmt_qty(qty)})."
                     + (f" Another {fmt_qty(expired)} there has expired; name the lot to move it, or scrap it." if expired else ""))


# ---------------------------------------------------------------- operation output


def move_out(m: StockMove, user: User) -> dict:
    d = {"id": m.id, "operation_id": m.operation_id, "kind": m.kind, "at": iso(m.created_at),
         "product_id": m.product_id, "sku": m.product.sku, "product": m.product.name, "uom": m.product.uom.symbol,
         "lot": m.lot.code if m.lot else None, "lot_id": m.lot_id, "expiry": iso(m.lot.expiry_date) if m.lot else None,
         "qty": num(m.qty), "entered_qty": num(m.entered_qty), "packaging": m.packaging.name if m.packaging else None,
         "from": m.from_location.full_code, "from_id": m.from_location_id, "from_usage": m.from_location.usage,
         "to": m.to_location.full_code, "to_id": m.to_location_id, "to_usage": m.to_location.usage,
         "by": m.created_by.name if m.created_by else None, "note": m.note}
    if can(user, "costs.view"):
        d.update(unit_cost=num(m.unit_cost), value=num(m.value))
    return d


def op_out(op: StockOperation, user: User, with_moves: bool = True) -> dict:
    d = {"id": op.id, "number": op.number, "kind": op.kind, "status": op.status,
         "warehouse": op.warehouse.code if op.warehouse else None, "warehouse_id": op.warehouse_id,
         "partner": op.partner, "reference": op.reference, "reason": op.reason,
         "reason_label": ADJUST_REASONS.get(op.reason or "", op.reason), "note": op.note,
         "by": op.created_by.name if op.created_by else None, "created_at": iso(op.created_at), "done_at": iso(op.done_at)}
    if with_moves:
        d["moves"] = [move_out(m, user) for m in op.moves]
    return d


def _finish(db: Session, op: StockOperation, me: User, request: Request, summary: str) -> dict:
    events.operation_posted(db, op)
    audit.record(db, me, "post", "operation", op.id, f"{op.number}: {summary}", request=request)
    db.commit()
    db.refresh(op)
    return op_out(op, me)


# ---------------------------------------------------------------- receive


class ReceiptLine(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0)
    packaging_id: int | None = None
    unit_cost: Decimal | None = Field(default=None, ge=0)  # per entered unit (packaging when one is chosen)
    lot_code: str | None = None
    expiry_date: date | None = None
    production_date: date | None = None
    serials: list[str] | None = None
    location_id: int | None = None  # put straight away into a bin (else the receipt location)


class ReceiptIn(BaseModel):
    warehouse_id: int
    location_id: int | None = None
    partner: str = ""
    reference: str = ""
    note: str = ""
    lines: list[ReceiptLine] = Field(min_length=1, max_length=500)


@router.post("/operations/receipt")
def receive(body: ReceiptIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.receive"))):
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None or not wh.is_active:
        raise HTTPException(422, "Pick a warehouse.")
    check_warehouse(me, wh.id)
    if body.location_id:
        dest = _location(db, body.location_id)
    else:
        dest = db.scalar(select(Location).where(Location.warehouse_id == wh.id, Location.role == "receiving",
                                                Location.is_active).order_by(Location.id))
        if dest is None:
            raise HTTPException(422, f"{wh.code} has no receiving location. Pick where to put the goods.")
    supplier = virtual_location(db, "supplier")
    show_cost = can(me, "costs.view")
    try:
        lock_products(db, [ln.product_id for ln in body.lines])
        op = create_operation(db, "receipt", me, wh, partner=clean_text(body.partner, 120, "Supplier"),
                              reference=clean_text(body.reference, 80, "Reference"), note=clean_text(body.note, 2000, "Note"))
        units = Decimal(0)
        for ln in body.lines:
            p = _product(db, ln.product_id)
            to = _location(db, ln.location_id) if ln.location_id else dest
            if to.warehouse_id != wh.id:
                raise StockError(f"{to.full_code} is not in {wh.code}.")
            qty, pack = to_base_qty(p, ln.qty, ln.packaging_id)
            cost = _base_cost(p, ln.unit_cost, pack) if show_cost else None
            if p.tracking == "serial":
                serials = [s.strip() for s in (ln.serials or []) if s.strip()]
                if len(set(serials)) != len(serials):
                    raise StockError(f"{p.sku}: the same serial number is listed twice.")
                if Decimal(len(serials)) != qty:
                    raise StockError(f"{p.sku}: enter {fmt_qty(qty)} serial numbers, one per item (you entered {len(serials)}).")
                for s in serials:
                    lot = lot_for(db, p, s, expiry=ln.expiry_date, production=ln.production_date)
                    post_move(db, op, p, 1, supplier, to, lot=lot, unit_cost=cost, user=me)
            else:
                lot = lot_for(db, p, ln.lot_code, expiry=ln.expiry_date, production=ln.production_date)
                post_move(db, op, p, qty, supplier, to, lot=lot, unit_cost=cost, user=me, packaging=pack,
                          entered_qty=ln.qty if pack else None)
            units += qty
    except StockError as e:
        db.rollback()
        _fail(e)
    return _finish(db, op, me, request, f"received {len(body.lines)} lines into {wh.code}")


# ---------------------------------------------------------------- transfer


class TransferLine(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0)
    packaging_id: int | None = None
    lot_id: int | None = None
    from_location_id: int
    to_location_id: int


class TransferIn(BaseModel):
    reference: str = ""
    note: str = ""
    lines: list[TransferLine] = Field(min_length=1, max_length=500)


@router.post("/operations/transfer")
def transfer(body: TransferIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.move"))):
    try:
        for ln in body.lines:
            for lid, what in ((ln.from_location_id, "location to move from"), (ln.to_location_id, "location to move to")):
                check_warehouse(me, _location(db, lid, what).warehouse_id)
        first = _location(db, body.lines[0].from_location_id, "location to move from")
        lock_products(db, [ln.product_id for ln in body.lines])
        op = create_operation(db, "transfer", me, first.warehouse, reference=clean_text(body.reference, 80, "Reference"),
                              note=clean_text(body.note, 2000, "Note"))
        for ln in body.lines:
            p = _product(db, ln.product_id)
            src = _location(db, ln.from_location_id, "location to move from")
            dst = _location(db, ln.to_location_id, "location to move to")
            qty, pack = to_base_qty(p, ln.qty, ln.packaging_id)
            if p.tracking == "none":
                post_move(db, op, p, qty, src, dst, user=me, packaging=pack, entered_qty=ln.qty if pack else None)
                continue
            for quant, take in allocate(db, p, qty, location_id=src.id, lot_id=ln.lot_id):
                post_move(db, op, p, take, src, dst, lot=db.get(Lot, quant.lot_id), user=me)
    except StockError as e:
        db.rollback()
        _fail(e)
    return _finish(db, op, me, request, f"moved {len(body.lines)} lines")


# ---------------------------------------------------------------- adjust


class AdjustLine(BaseModel):
    product_id: int
    lot_id: int | None = None
    lot_code: str | None = None  # for stock found with a lot we have not seen yet
    expiry_date: date | None = None
    new_qty: Decimal | None = Field(default=None, ge=0)  # set the quantity to this (a count)
    delta: Decimal | None = None  # or add/remove this much
    unit_cost: Decimal | None = Field(default=None, ge=0)


class AdjustIn(BaseModel):
    location_id: int
    reason: str
    note: str = ""
    lines: list[AdjustLine] = Field(min_length=1, max_length=500)


@router.post("/operations/adjustment")
def adjust(body: AdjustIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.adjust"))):
    loc = _location(db, body.location_id)
    check_warehouse(me, loc.warehouse_id)
    if body.reason not in ADJUST_REASONS:
        raise HTTPException(422, "Pick a reason for the adjustment.")
    if body.reason == "other" and not body.note.strip():
        raise HTTPException(422, "Say what happened in the note when the reason is Other.")
    adj = virtual_location(db, "adjustment")
    scrap = virtual_location(db, "scrap")
    show_cost = can(me, "costs.view")
    changed = 0
    try:
        lock_products(db, [ln.product_id for ln in body.lines])
        op = create_operation(db, "adjustment", me, loc.warehouse, reason=body.reason, note=clean_text(body.note, 2000, "Note"))
        for ln in body.lines:
            p = _product(db, ln.product_id)
            if (ln.new_qty is None) == (ln.delta is None):
                raise StockError(f"{p.sku}: give either the new quantity or the change, not both.")
            lot = None
            if p.tracking != "none":
                if ln.lot_id:
                    lot = db.get(Lot, ln.lot_id)
                    if lot is None or lot.product_id != p.id:
                        raise StockError(f"{p.sku}: that lot belongs to another product.")
                else:
                    lot = lot_for(db, p, ln.lot_code, expiry=ln.expiry_date)
            elif ln.lot_id or ln.lot_code:
                raise StockError(f"{p.sku} is not tracked by lot.")
            current = db.scalar(select(func.coalesce(func.sum(StockQuant.qty), 0)).where(
                StockQuant.product_id == p.id, StockQuant.location_id == loc.id,
                StockQuant.lot_id == lot.id if lot else StockQuant.lot_id.is_(None)))
            delta = (D(ln.new_qty) - D(current)) if ln.new_qty is not None else D(ln.delta)
            if delta == 0:
                continue
            note = f"Counted {fmt_qty(ln.new_qty)} (was {fmt_qty(current)})" if ln.new_qty is not None else None
            if delta > 0:
                post_move(db, op, p, delta, adj, loc, lot=lot, unit_cost=ln.unit_cost if show_cost else None,
                          user=me, note=note)
            else:
                post_move(db, op, p, -delta, loc, scrap if body.reason in TO_SCRAP else adj, lot=lot, user=me, note=note)
            changed += 1
        if changed == 0:
            raise StockError("Nothing to change: the quantities already match.")
    except StockError as e:
        db.rollback()
        _fail(e)
    return _finish(db, op, me, request, f"adjusted {changed} lines at {loc.full_code} ({ADJUST_REASONS[body.reason]})")


# ---------------------------------------------------------------- issue / scrap


class IssueLine(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0)
    packaging_id: int | None = None
    lot_id: int | None = None
    from_location_id: int | None = None  # empty: pick from the warehouse, first expiring first


class IssueIn(BaseModel):
    warehouse_id: int
    kind: str = "issue"  # issue (to a customer or for use) or scrap
    partner: str = ""
    reference: str = ""
    note: str = ""
    lines: list[IssueLine] = Field(min_length=1, max_length=500)


@router.post("/operations/issue")
def issue(body: IssueIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.issue"))):
    if body.kind not in ("issue", "scrap"):
        raise HTTPException(422, "Kind must be issue or scrap.")
    if body.kind == "scrap" and not can(me, "stock.adjust"):
        raise HTTPException(403, "Your role can't scrap stock. Ask warehouse staff or an admin.")
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None:
        raise HTTPException(422, "Pick a warehouse.")
    check_warehouse(me, wh.id)
    dest = virtual_location(db, "customer" if body.kind == "issue" else "scrap")
    try:
        lock_products(db, [ln.product_id for ln in body.lines])
        op = create_operation(db, body.kind, me, wh, partner=clean_text(body.partner, 120, "Customer"),
                              reference=clean_text(body.reference, 80, "Reference"), note=clean_text(body.note, 2000, "Note"))
        for ln in body.lines:
            p = _product(db, ln.product_id)
            qty, pack = to_base_qty(p, ln.qty, ln.packaging_id)
            src = _location(db, ln.from_location_id) if ln.from_location_id else None
            if src and src.warehouse_id != wh.id:
                raise StockError(f"{src.full_code} is not in {wh.code}.")
            plan = allocate(db, p, qty, location_id=src.id if src else None, warehouse_id=wh.id, lot_id=ln.lot_id,
                            allow_expired=body.kind == "scrap")
            single = len(plan) == 1 and p.tracking == "none"
            for quant, take in plan:
                post_move(db, op, p, take, db.get(Location, quant.location_id), dest,
                          lot=db.get(Lot, quant.lot_id) if quant.lot_id else None, user=me,
                          packaging=pack if single else None, entered_qty=ln.qty if single and pack else None)
    except StockError as e:
        db.rollback()
        _fail(e)
    return _finish(db, op, me, request, f"{'issued' if body.kind == 'issue' else 'scrapped'} {len(body.lines)} lines from {wh.code}")


# ---------------------------------------------------------------- plan (preview a FEFO pick)


@router.get("/allocate")
def preview_allocation(product_id: int, qty: Decimal, warehouse_id: int | None = None, location_id: int | None = None,
                       db: Session = Depends(get_db), _=Depends(require_user)):
    p = _product(db, product_id)
    try:
        plan = allocate(db, p, qty, location_id=location_id, warehouse_id=warehouse_id, lock=False)
    except StockError as e:
        _fail(e)
    out = []
    for qt, take in plan:
        loc, lot = db.get(Location, qt.location_id), db.get(Lot, qt.lot_id) if qt.lot_id else None
        out.append({"location_id": loc.id, "location": loc.full_code, "lot_id": lot.id if lot else None,
                    "lot": lot.code if lot else None, "expiry": iso(lot.expiry_date) if lot else None, "qty": num(take)})
    return out


# ---------------------------------------------------------------- lists


def _dt_range(stmt, col, date_from: date | None, date_to: date | None):
    if date_from:
        stmt = stmt.where(col >= datetime.combine(date_from, time.min, UTC))
    if date_to:
        stmt = stmt.where(col < datetime.combine(date_to + timedelta(days=1), time.min, UTC))
    return stmt


@router.get("/operations")
def list_operations(kind: str = "", warehouse_id: int | None = None, q: str = "", date_from: date | None = None,
                    date_to: date | None = None, page: int = 1, db: Session = Depends(get_db),
                    user: User = Depends(require_user)):
    stmt = select(StockOperation)
    if kind:
        stmt = stmt.where(StockOperation.kind == kind)
    if warehouse_id:
        stmt = stmt.where(StockOperation.warehouse_id == warehouse_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(StockOperation.number.ilike(like), StockOperation.partner.ilike(like),
                              StockOperation.reference.ilike(like), StockOperation.note.ilike(like)))
    stmt = _dt_range(stmt, StockOperation.done_at, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    ops = list(db.scalars(stmt.order_by(StockOperation.done_at.desc(), StockOperation.id.desc())
                          .offset((max(page, 1) - 1) * 50).limit(50)))
    counts = {}
    if ops:
        counts = {oid: (n, q) for oid, n, q in db.execute(
            select(StockMove.operation_id, func.count(), func.sum(StockMove.qty))
            .where(StockMove.operation_id.in_([o.id for o in ops])).group_by(StockMove.operation_id))}
    items = []
    for o in ops:
        d = op_out(o, user, with_moves=False)
        d["lines"], d["units"] = counts.get(o.id, (0, 0))[0], num(counts.get(o.id, (0, 0))[1])
        items.append(d)
    return {"total": total, "page": page, "per_page": 50, "items": items}


@router.get("/operations/{oid}")
def get_operation(oid: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    op = db.get(StockOperation, oid)
    if op is None:
        raise HTTPException(404, "That operation doesn't exist.")
    return op_out(op, user)


_NUMBER = re.compile(r"[+-]?\d+(\.\d+)?")


def _cell(v):
    """A text cell that starts like a formula gets a leading apostrophe, so a spreadsheet shows it and never runs it."""
    if v is None:
        return ""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and not _NUMBER.fullmatch(v):
        return "'" + v
    return v


def _csv(name: str, header: list[str], rows) -> StreamingResponse:
    buf = io.StringIO()
    buf.write("\ufeff")  # so Excel reads UTF-8
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow([_cell(v) for v in r])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/moves")
def ledger(product_id: int | None = None, warehouse_id: int | None = None, location_id: int | None = None,
           lot_id: int | None = None, kind: str = "", q: str = "", date_from: date | None = None,
           date_to: date | None = None, page: int = 1, format: str = "json", db: Session = Depends(get_db),
           user: User = Depends(require_user)):
    stmt = select(StockMove).join(Product, StockMove.product_id == Product.id)
    if product_id:
        stmt = stmt.where(StockMove.product_id == product_id)
    if lot_id:
        stmt = stmt.where(StockMove.lot_id == lot_id)
    if location_id:
        stmt = stmt.where(or_(StockMove.from_location_id == location_id, StockMove.to_location_id == location_id))
    if warehouse_id:
        locs = select(Location.id).where(Location.warehouse_id == warehouse_id)
        stmt = stmt.where(or_(StockMove.from_location_id.in_(locs), StockMove.to_location_id.in_(locs)))
    if kind:
        stmt = stmt.where(StockMove.kind == kind)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.join(StockOperation).where(or_(Product.sku.ilike(like), Product.name.ilike(like),
                                                   StockOperation.number.ilike(like), StockOperation.reference.ilike(like),
                                                   StockOperation.partner.ilike(like)))
    stmt = _dt_range(stmt, StockMove.created_at, date_from, date_to)
    order = (StockMove.created_at.desc(), StockMove.id.desc())
    if format == "csv":
        costs = can(user, "costs.view")
        moves = db.scalars(stmt.order_by(*order).limit(100000))
        header = ["date", "operation", "kind", "sku", "product", "lot", "expiry", "qty", "unit", "from", "to", "by", "note"]
        if costs:
            header += ["unit_cost", "value"]
        def rows():
            for m in moves:
                r = [iso(m.created_at), m.operation.number, m.kind, m.product.sku, m.product.name,
                     m.lot.code if m.lot else "", iso(m.lot.expiry_date) if m.lot else "", fmt_qty(m.qty),
                     m.product.uom.symbol, m.from_location.full_code, m.to_location.full_code,
                     m.created_by.name if m.created_by else "", m.note or ""]
                if costs:
                    r += [m.unit_cost, m.value]
                yield r
        return _csv(f"stock-ledger-{date.today().isoformat()}.csv", header, rows())
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    moves = db.scalars(stmt.order_by(*order).offset((max(page, 1) - 1) * 100).limit(100))
    items = []
    for m in moves:
        d = move_out(m, user)
        d["operation"] = m.operation.number
        d["partner"] = m.operation.partner
        d["reference"] = m.operation.reference
        items.append(d)
    return {"total": total, "page": page, "per_page": 100, "items": items}


@router.get("/products/{pid}/card")
def stock_card(pid: int, warehouse_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Every move of one product, oldest first, with the running balance (company-wide or for one warehouse)."""
    p = _product(db, pid)
    stmt = select(StockMove).where(StockMove.product_id == pid)
    inside = None
    if warehouse_id:
        inside = set(db.scalars(select(Location.id).where(Location.warehouse_id == warehouse_id)))
        stmt = stmt.where(or_(StockMove.from_location_id.in_(inside), StockMove.to_location_id.in_(inside)))
    rows, bal = [], Decimal(0)
    for m in db.scalars(stmt.order_by(StockMove.created_at, StockMove.id)):
        src_in = m.from_location.usage == "internal" and (inside is None or m.from_location_id in inside)
        dst_in = m.to_location.usage == "internal" and (inside is None or m.to_location_id in inside)
        change = (m.qty if dst_in else 0) - (m.qty if src_in else 0)
        bal += change
        d = move_out(m, user)
        d.update(operation=m.operation.number, partner=m.operation.partner, change=num(change), balance=num(bal))
        rows.append(d)
    rows.reverse()
    return {"product": {"id": p.id, "sku": p.sku, "name": p.name, "uom": p.uom.symbol}, "balance": num(bal), "moves": rows[:1000]}


@router.get("/stock")
def stock_on_hand(warehouse_id: int | None = None, location_id: int | None = None, product_id: int | None = None,
                  q: str = "", expiring_days: int | None = None, page: int = 1, format: str = "json",
                  db: Session = Depends(get_db), user: User = Depends(require_user)):
    stmt = (select(StockQuant, Product, Location, Lot).join(Product, StockQuant.product_id == Product.id)
            .join(Location, StockQuant.location_id == Location.id).outerjoin(Lot, StockQuant.lot_id == Lot.id)
            .where(StockQuant.qty > 0))
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == warehouse_id)
    if location_id:
        stmt = stmt.where(StockQuant.location_id == location_id)
    if product_id:
        stmt = stmt.where(StockQuant.product_id == product_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Product.sku.ilike(like), Product.name.ilike(like), Lot.code.ilike(like), Location.code.ilike(like)))
    if expiring_days is not None:
        stmt = stmt.where(Lot.expiry_date.is_not(None), Lot.expiry_date <= date.today() + timedelta(days=expiring_days))
    order = (Product.sku, Location.warehouse_id, Location.code, Lot.expiry_date.asc().nulls_last())
    costs = can(user, "costs.view")
    today = date.today()

    def row(qt, p, loc, lot):
        d = {"product_id": p.id, "sku": p.sku, "product": p.name, "uom": p.uom.symbol, "location_id": loc.id,
             "location": loc.full_code, "warehouse_id": loc.warehouse_id, "role": loc.role,
             "lot_id": lot.id if lot else None, "lot": lot.code if lot else None, "tracking": p.tracking,
             "expiry": iso(lot.expiry_date) if lot else None,
             "days_left": (lot.expiry_date - today).days if lot and lot.expiry_date else None,
             "qty": num(qt.qty), "reserved": num(qt.reserved_qty), "available": num(qt.qty - qt.reserved_qty),
             "in_date": iso(qt.in_date)}
        if costs:
            d["value_estimate"] = num(round(qt.qty * p.avg_cost, 2))
        return d

    if format == "csv":
        res = db.execute(stmt.order_by(*order).limit(200000))
        header = ["sku", "product", "location", "lot", "expiry", "qty", "reserved", "available", "unit"]
        return _csv(f"stock-on-hand-{today.isoformat()}.csv", header + (["avg_cost", "value"] if costs else []),
                    ([p.sku, p.name, loc.full_code, lot.code if lot else "", iso(lot.expiry_date) if lot else "",
                      fmt_qty(qt.qty), fmt_qty(qt.reserved_qty), fmt_qty(qt.qty - qt.reserved_qty), p.uom.symbol]
                     + ([p.avg_cost, round(qt.qty * p.avg_cost, 2)] if costs else []) for qt, p, loc, lot in res))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    res = db.execute(stmt.order_by(*order).offset((max(page, 1) - 1) * 100).limit(100))
    return {"total": total, "page": page, "per_page": 100, "items": [row(*r) for r in res]}


@router.get("/lots")
def list_lots(product_id: int | None = None, q: str = "", in_stock: bool = True, db: Session = Depends(get_db),
              _=Depends(require_user)):
    qty = func.coalesce(func.sum(StockQuant.qty), 0)
    stmt = (select(Lot, Product, qty).join(Product, Lot.product_id == Product.id)
            .outerjoin(StockQuant, StockQuant.lot_id == Lot.id).group_by(Lot.id, Product.id))
    if product_id:
        stmt = stmt.where(Lot.product_id == product_id)
    if q:
        stmt = stmt.where(Lot.code.ilike(f"%{q.strip()}%"))
    if in_stock:
        stmt = stmt.having(qty > 0)
    rows = db.execute(stmt.order_by(Lot.expiry_date.asc().nulls_last(), Lot.code).limit(500))
    return [{"id": lot.id, "code": lot.code, "product_id": p.id, "sku": p.sku, "product": p.name,
             "expiry": iso(lot.expiry_date), "production_date": iso(lot.production_date), "qty": num(q)}
            for lot, p, q in rows]


# ---------------------------------------------------------------- low stock


def low_stock_rows(db: Session) -> list[dict]:
    out = []
    wh_qty = {(p, w): q for p, w, q in db.execute(
        select(StockQuant.product_id, Location.warehouse_id, func.sum(StockQuant.qty))
        .join(Location).group_by(StockQuant.product_id, Location.warehouse_id))}
    totals = {}
    for (p, _w), q in wh_qty.items():
        totals[p] = totals.get(p, 0) + q
    for r, p, w in db.execute(select(ReorderRule, Product, Warehouse).join(Product, ReorderRule.product_id == Product.id)
                              .join(Warehouse, ReorderRule.warehouse_id == Warehouse.id).where(Product.is_active)):
        have = wh_qty.get((p.id, w.id), Decimal(0))
        if have < r.min_qty:
            out.append({"product_id": p.id, "sku": p.sku, "product": p.name, "uom": p.uom.symbol, "warehouse_id": w.id,
                        "warehouse": w.code, "on_hand": num(have), "min": num(r.min_qty), "max": num(r.max_qty),
                        "suggested": num(r.max_qty - have), "rule": "warehouse", "out_of_stock": have <= 0})
    for p in db.scalars(select(Product).where(Product.is_active, Product.reorder_point.is_not(None))):
        have = totals.get(p.id, Decimal(0))
        if have <= p.reorder_point:
            sug = p.reorder_qty if p.reorder_qty else (p.reorder_point - have) + p.reorder_point
            out.append({"product_id": p.id, "sku": p.sku, "product": p.name, "uom": p.uom.symbol, "warehouse_id": None,
                        "warehouse": "All", "on_hand": num(have), "min": num(p.reorder_point), "max": None,
                        "suggested": num(sug), "rule": "company", "out_of_stock": have <= 0})
    out.sort(key=lambda d: (not d["out_of_stock"], (d["on_hand"] or 0) / (d["min"] or 1), d["sku"]))
    return out


@router.get("/low-stock")
def low_stock(format: str = "json", db: Session = Depends(get_db), _=Depends(require_user)):
    rows = low_stock_rows(db)
    if format == "csv":
        return _csv(f"low-stock-{date.today().isoformat()}.csv",
                    ["sku", "product", "warehouse", "on_hand", "min", "max", "suggested_order", "unit"],
                    ([r["sku"], r["product"], r["warehouse"], r["on_hand"], r["min"], r["max"], r["suggested"], r["uom"]]
                     for r in rows))
    return rows


# ---------------------------------------------------------------- scanning


@router.get("/scan")
def scan(code: str, db: Session = Depends(get_db), user: User = Depends(require_user)):
    """Work out what a scanned barcode is: a GS1 label, a product, a packaging, a location or a lot."""
    raw = code.strip()
    out: dict = {"code": raw, "gs1": None, "product": None, "packaging": None, "location": None, "lot": None,
                 "lots": [], "qty": None}
    g = gs1.parse(raw)
    gtin = None
    if g:
        out["gs1"] = {k: (iso(v) if isinstance(v, date) else v) for k, v in g.items()}
        gtin = g.get("gtin") or g.get("content_gtin")
    elif re.fullmatch(r"\d{8}|\d{12,14}", raw) and gs1.valid_gtin(raw):
        gtin = raw
    product = pack = None
    if gtin:
        gtin = gs1.normalize_gtin(gtin)
        product = db.scalar(select(Product).where(Product.gtin == gtin))
        if product is None:
            pack = db.scalar(select(Packaging).where(Packaging.gtin == gtin))
            product = pack.product if pack else None
    if product is None and not g:
        product = db.scalar(select(Product).where(or_(func.upper(Product.sku) == raw.upper(), Product.barcode == raw)))
        if product is None:
            loc = db.scalar(select(Location).where(Location.usage == "internal", Location.barcode == raw))
            if loc is None and "/" in raw:
                whc, _, lc = raw.upper().partition("/")
                loc = db.scalar(select(Location).join(Warehouse).where(Warehouse.code == whc, Location.code == lc))
            if loc:
                out["location"] = {"id": loc.id, "full_code": loc.full_code, "warehouse_id": loc.warehouse_id}
                return out
            lots = list(db.scalars(select(Lot).where(Lot.code == raw).limit(10)))
            out["lots"] = [{"id": x.id, "code": x.code, "product_id": x.product_id, "expiry": iso(x.expiry_date)} for x in lots]
            if len(lots) == 1:
                product = db.get(Product, lots[0].product_id)
                out["lot"] = out["lots"][0]
    if product:
        out["product"] = {"id": product.id, "sku": product.sku, "name": product.name, "tracking": product.tracking,
                          "track_expiry": product.track_expiry, "uom": product.uom.symbol}
        if pack:
            out["packaging"] = {"id": pack.id, "name": pack.name, "qty": num(pack.qty)}
        if g:
            lot_code = g.get("serial") if product.tracking == "serial" else g.get("lot")
            if lot_code:
                lot = db.scalar(select(Lot).where(Lot.product_id == product.id, Lot.code == lot_code))
                out["lot"] = {"id": lot.id if lot else None, "code": lot_code,
                              "expiry": iso(lot.expiry_date) if lot and lot.expiry_date else iso(g.get("expiry")),
                              "new": lot is None}
            out["qty"] = g.get("count") or g.get("content_count")
    return out


# ---------------------------------------------------------------- dashboard


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), user: User = Depends(require_user)):
    s = app_settings(db)
    today = date.today()
    soon = today + timedelta(days=s.expiry_warning_days)
    lot_qty = (select(Lot.id, Lot.expiry_date, func.sum(StockQuant.qty).label("q")).join(StockQuant)
               .where(Lot.expiry_date.is_not(None)).group_by(Lot.id).having(func.sum(StockQuant.qty) > 0).subquery())
    expired = db.scalar(select(func.count()).select_from(lot_qty).where(lot_qty.c.expiry_date < today))
    expiring = db.scalar(select(func.count()).select_from(lot_qty).where(lot_qty.c.expiry_date >= today,
                                                                         lot_qty.c.expiry_date <= soon))
    since = datetime.now(UTC) - timedelta(days=13)
    start = datetime.combine(since.date(), time.min, UTC)
    day = func.date(func.timezone("UTC", StockMove.created_at))
    def flow(col):
        return db.execute(select(day, func.sum(StockMove.qty)).join(Location, col == Location.id)
                          .where(StockMove.created_at >= start, Location.usage != "internal").group_by(day)).all()

    series = {(start.date() + timedelta(days=i)).isoformat(): {"in": 0.0, "out": 0.0} for i in range(14)}
    for key, col in (("in", StockMove.from_location_id), ("out", StockMove.to_location_id)):
        for d, q in flow(col):
            if d and d.isoformat() in series:
                series[d.isoformat()][key] += float(q or 0)
    recent = db.scalars(select(StockOperation).order_by(StockOperation.done_at.desc(), StockOperation.id.desc()).limit(8))
    low = low_stock_rows(db)
    out = {
        "products": db.scalar(select(func.count()).where(Product.is_active)),
        "warehouses": db.scalar(select(func.count()).where(Warehouse.is_active)),
        "units": num(db.scalar(select(func.coalesce(func.sum(StockQuant.qty), 0)))),
        "low_stock": len(low), "out_of_stock": sum(1 for r in low if r["out_of_stock"]),
        "low_items": low[:8], "expired_lots": expired, "expiring_lots": expiring,
        "expiry_warning_days": s.expiry_warning_days,
        "moves_7d": db.scalar(select(func.count()).where(StockMove.created_at >= datetime.now(UTC) - timedelta(days=7))),
        "flow": [{"day": k, **v} for k, v in series.items()],
        "recent": [op_out(o, user, with_moves=False) for o in recent],
    }
    if can(user, "costs.view"):
        from stowline.routes.reports import valuation_total
        out["stock_value"], out["value_by_warehouse"] = valuation_total(db)
    from stowline.models import Invoice, PurchaseOrder, SalesOrder, Shipment, SupplierBill
    out["work"] = {
        "to_pick": db.scalar(select(func.count()).where(SalesOrder.status.in_(("confirmed", "picking", "partial")))),
        "to_ship": db.scalar(select(func.count()).where(Shipment.status == "ready")),
        "draft_orders": db.scalar(select(func.count()).where(SalesOrder.status == "draft")),
        "po_to_approve": db.scalar(select(func.count()).where(PurchaseOrder.status == "to_approve")),
        "po_open": db.scalar(select(func.count()).where(PurchaseOrder.status.in_(("approved", "sent", "partial")))),
        "po_late": db.scalar(select(func.count()).where(PurchaseOrder.status.in_(("approved", "sent", "partial")),
                                                        PurchaseOrder.expected_date < today)),
    }
    if can(user, "finance.view"):
        overdue = list(db.execute(select(Invoice.total - Invoice.amount_paid, Invoice.fx_rate).where(
            Invoice.kind == "invoice", Invoice.status.in_(("posted", "partial")), Invoice.due_date < today)))
        out["work"].update(
            overdue_invoices=len(overdue), overdue_amount=num(round(sum((a * r for a, r in overdue), Decimal(0)), 2)),
            draft_invoices=db.scalar(select(func.count()).where(Invoice.status == "draft")),
            bills_on_hold=db.scalar(select(func.count()).where(SupplierBill.on_hold)),
            bills_due=db.scalar(select(func.count()).where(SupplierBill.status.in_(("posted", "partial")),
                                                          SupplierBill.due_date <= today + timedelta(days=7))))
    return out
