"""Purchase orders (approval, sending, receiving), supplier bills with three-way match, and landed costs."""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stowline import audit, events
from stowline.auth import can, check_warehouse, need, require_user
from stowline.db import get_db
from stowline.models import (
    INCOTERMS, CostLayer, LandedCost, Location, Partner, Product, PurchaseOrder, PurchaseOrderLine, StockMove,
    StockOperation, SupplierBill, SupplierBillLine, User, Warehouse,
)
from stowline.money import D, ZERO, base_currency, next_doc_number, price_line, round_to, tax_or_default, to_base, total_doc
from stowline.routes.common import app_settings, clean_text, iso, num
from stowline.routes.lines import LineIn, doc_money, due, line_out, money_out, set_lines
from stowline.stock import StockError, cost4, create_operation, fmt_qty, lock_products, lot_for, on_hand, post_move, virtual_location

router = APIRouter(prefix="/api", tags=["purchasing"])
RECEIVABLE = ("approved", "sent", "partial")


def _po(db: Session, pid: int, lock: bool = False) -> PurchaseOrder:
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == pid)
    po = db.scalar(stmt.with_for_update(of=PurchaseOrder).execution_options(populate_existing=True) if lock else stmt)
    if po is None:
        raise HTTPException(404, "That purchase order doesn't exist.")
    return po


PRICES = ("fx_rate", "subtotal", "tax_total", "total")
LINE_PRICES = ("unit_price", "discount_pct", "tax_id", "tax_name", "tax_kind", "tax_rate", "line_subtotal", "line_tax", "line_total")


def sees_prices(user: User | None) -> bool:
    return user is None or can(user, "costs.view") or can(user, "purchase.edit")


def po_out(po: PurchaseOrder, user: User | None = None, full: bool = True) -> dict:
    d = {"id": po.id, "number": po.number, "status": po.status, "supplier_id": po.supplier_id,
         "supplier": po.supplier.name, "warehouse_id": po.warehouse_id, "warehouse": po.warehouse.code,
         "order_date": iso(po.order_date), "expected_date": iso(po.expected_date), "supplier_ref": po.supplier_ref,
         "incoterm": po.incoterm, "incoterm_place": po.incoterm_place, "payment_terms_days": po.payment_terms_days,
         "created_at": iso(po.created_at), "submitted_at": iso(po.submitted_at), "approved_at": iso(po.approved_at),
         "sent_at": iso(po.sent_at), "closed_at": iso(po.closed_at), **money_out(po)}
    lines = po.lines
    d["received_pct"] = round(100 * float(sum(ln.qty_received for ln in lines) / (sum(ln.qty_base for ln in lines) or 1)))
    if full:
        d["lines"] = [{**line_out(ln), "qty_received": num(ln.qty_received), "qty_billed": num(ln.qty_billed),
                       "qty_returned": num(ln.qty_returned), "qty_open": num(max(ZERO, ln.qty_base - ln.qty_received))}
                      for ln in lines]
    d["prices_hidden"] = not sees_prices(user)
    if d["prices_hidden"]:  # the warehouse needs to know what is coming, not what it costs
        d.update(dict.fromkeys(PRICES))
        for x in d.get("lines", []):
            x.update(dict.fromkeys(LINE_PRICES))
    return d


class POIn(BaseModel):
    supplier_id: int | None = None
    warehouse_id: int | None = None
    order_date: date | None = None
    expected_date: date | None = None
    supplier_ref: str | None = None
    currency: str | None = None
    fx_rate: Decimal | None = None
    prices_include_tax: bool | None = None
    incoterm: str | None = None
    incoterm_place: str | None = None
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = None
    lines: list[LineIn] | None = None


def _apply_po(db: Session, po: PurchaseOrder, body: POIn, me: User) -> None:
    s = app_settings(db)
    if body.supplier_id is not None:
        sup = db.get(Partner, body.supplier_id)
        if sup is None or not sup.is_supplier or not sup.is_active:
            raise HTTPException(422, "Pick a supplier.")
        if po.supplier_id != sup.id:
            po.supplier_id = sup.id
            po.incoterm = po.incoterm or sup.incoterm
            po.incoterm_place = po.incoterm_place or sup.incoterm_place
            if po.payment_terms_days is None:
                po.payment_terms_days = sup.payment_terms_days
    if body.warehouse_id is not None:
        if not db.get(Warehouse, body.warehouse_id):
            raise HTTPException(422, "Pick a warehouse.")
        check_warehouse(me, body.warehouse_id)
        po.warehouse_id = body.warehouse_id
    for k in ("order_date", "expected_date", "payment_terms_days"):
        if k in body.model_fields_set:
            setattr(po, k, getattr(body, k))
    if body.supplier_ref is not None:
        po.supplier_ref = clean_text(body.supplier_ref, 80, "Supplier reference") or None
    if body.incoterm is not None:
        inc = body.incoterm.upper() or None
        if inc and inc not in INCOTERMS:
            raise HTTPException(422, "Pick an Incoterm from the list.")
        po.incoterm = inc
    if body.incoterm_place is not None:
        po.incoterm_place = clean_text(body.incoterm_place, 80, "Incoterm place") or None
    if body.notes is not None:
        po.notes = clean_text(body.notes, 4000, "Notes")
    sup = db.get(Partner, po.supplier_id)
    code = body.currency or po.currency or sup.currency
    po.currency, po.fx_rate, decimals = doc_money(db, code, body.fx_rate if body.fx_rate else (po.fx_rate if po.currency == (code or "").upper() else None))
    if body.prices_include_tax is not None:
        po.prices_include_tax = body.prices_include_tax
    elif po.id is None:
        po.prices_include_tax = s.prices_include_tax
    if body.lines is not None:
        if not body.lines:
            raise HTTPException(422, "Add at least one line.")
        set_lines(db, po, PurchaseOrderLine, body.lines, side="purchases", partner_tax=sup.tax_id_default,
                  include_tax=po.prices_include_tax, decimals=decimals, fx_rate=po.fx_rate)
    else:
        for ln in po.lines:
            price_line(ln, tax_or_default(db, ln.tax_id, side="purchases"), po.prices_include_tax, decimals)
        total_doc(po)


@router.get("/purchase-orders")
def list_pos(q: str = "", status: str = "", supplier_id: int | None = None, page: int = 1,
             db: Session = Depends(get_db), user: User = Depends(require_user)):
    stmt = select(PurchaseOrder).join(Partner, PurchaseOrder.supplier_id == Partner.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(PurchaseOrder.number.ilike(like), Partner.name.ilike(like), PurchaseOrder.supplier_ref.ilike(like)))
    if status == "open":
        stmt = stmt.where(PurchaseOrder.status.in_(("draft", "to_approve", "approved", "sent", "partial")))
    elif status:
        stmt = stmt.where(PurchaseOrder.status == status)
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(PurchaseOrder.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [po_out(p, user, full=False) for p in rows]}


@router.post("/purchase-orders")
def create_po(body: POIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("purchase.edit"))):
    if not body.supplier_id or not body.warehouse_id or not body.lines:
        raise HTTPException(422, "Pick a supplier and a warehouse, and add at least one line.")
    po = PurchaseOrder(number=next_doc_number(db, "PO"), status="draft", order_date=body.order_date or date.today(),
                       created_by_id=me.id, currency="", lines=[])
    _apply_po(db, po, body, me)
    db.add(po)
    db.flush()
    audit.record(db, me, "create", "purchase_order", po.id, f"Created {po.number} for {po.supplier.name}", request=request)
    db.commit()
    return po_out(po, me)


@router.get("/purchase-orders/{pid}")
def get_po(pid: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    po = _po(db, pid)
    d = po_out(po, user)
    d["receipts"] = [{"id": o.id, "number": o.number, "done_at": iso(o.done_at), "reference": o.reference}
                     for o in db.scalars(select(StockOperation).where(StockOperation.source_type == "purchase_order",
                                                                      StockOperation.source_id == po.id).order_by(StockOperation.id))]
    d["bills"] = [] if d["prices_hidden"] else [{"id": b.id, "number": b.number, "supplier_invoice_no": b.supplier_invoice_no, "status": b.status,
                   "total": num(b.total), "match_status": b.match_status, "on_hold": b.on_hold}
                  for b in db.scalars(select(SupplierBill).where(SupplierBill.purchase_order_id == po.id).order_by(SupplierBill.id))]
    d["needs_approval"] = _needs_approval(db, po)
    return d


@router.patch("/purchase-orders/{pid}")
def update_po(pid: int, body: POIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("purchase.edit"))):
    po = _po(db, pid, lock=True)
    if po.status != "draft":
        raise HTTPException(409, "Only a draft can be changed. Send it back to draft first.")
    check_warehouse(me, po.warehouse_id)
    _apply_po(db, po, body, me)
    audit.record(db, me, "update", "purchase_order", po.id, f"Changed {po.number}", request=request)
    db.commit()
    return get_po(po.id, db, me)


def _needs_approval(db: Session, po: PurchaseOrder) -> bool:
    limit = app_settings(db).po_approval_limit
    return limit is not None and to_base(po.total, po.fx_rate) > limit


class ActionIn(BaseModel):
    action: str  # submit, approve, reject, send, cancel, close, reopen
    note: str = ""


@router.post("/purchase-orders/{pid}/action")
def po_action(pid: int, body: ActionIn, request: Request, db: Session = Depends(get_db), me: User = Depends(require_user)):
    po = _po(db, pid, lock=True)
    a, now = body.action, datetime.now(UTC)
    check_warehouse(me, po.warehouse_id)
    edit, approve = can(me, "purchase.edit"), can(me, "purchase.approve")
    if not (edit or approve):
        raise HTTPException(403, "Your role can't change purchase orders.")
    received = any(ln.qty_received > 0 for ln in po.lines)
    if a == "submit" and po.status == "draft":
        if not po.lines:
            raise HTTPException(422, "Add at least one line.")
        po.submitted_at = now
        if _needs_approval(db, po) and not approve:
            po.status = "to_approve"
        else:
            po.status, po.approved_by_id, po.approved_at = "approved", me.id, now
    elif a == "approve" and po.status == "to_approve":
        if not approve:
            raise HTTPException(403, "Only an admin can approve purchase orders over the limit.")
        po.status, po.approved_by_id, po.approved_at = "approved", me.id, now
    elif a == "reject" and po.status == "to_approve":
        if not approve:
            raise HTTPException(403, "Only an admin can reject purchase orders.")
        po.status = "draft"
    elif a == "send" and po.status in ("approved", "sent", "partial"):
        po.sent_at = now
        if po.status == "approved":
            po.status = "sent"
    elif a == "reopen" and po.status in ("to_approve", "approved", "sent") and not received:
        po.status, po.approved_at, po.approved_by_id = "draft", None, None
    elif a == "cancel" and po.status in ("draft", "to_approve", "approved", "sent"):
        if received:
            raise HTTPException(409, "Goods were already received on this order. Close it instead.")
        po.status = "cancelled"
    elif a == "close" and po.status in ("sent", "approved", "partial", "received"):
        po.status, po.closed_at = "closed", now
    else:
        raise HTTPException(409, f"You can't {a} a purchase order that is {po.status.replace('_', ' ')}.")
    if po.status == "approved" and a in ("submit", "approve"):
        events.emit(db, "purchase_order.approved", {"id": po.id, "number": po.number, "total": str(po.total), "currency": po.currency})
    audit.record(db, me, a, "purchase_order", po.id, f"{po.number}: {a}" + (f" ({body.note})" if body.note else ""), request=request)
    db.commit()
    return get_po(po.id, db, me)


# ---------------------------------------------------------------- receive against the order


class POReceiveLine(BaseModel):
    po_line_id: int
    qty: Decimal = Field(gt=0)  # in the line's unit (its packaging, if any)
    lot_code: str | None = None
    expiry_date: date | None = None
    serials: list[str] | None = None
    location_id: int | None = None


class POReceiveIn(BaseModel):
    location_id: int | None = None
    reference: str = ""  # delivery note or ASN number
    note: str = ""
    lines: list[POReceiveLine] = Field(min_length=1)


def line_base_cost(ln: PurchaseOrderLine, po: PurchaseOrder) -> Decimal:
    """Cost of one base unit in the base currency, net of discount and tax."""
    per_entered = D(ln.line_subtotal) / D(ln.qty) if ln.qty else ZERO
    return cost4(per_entered * D(ln.qty) / D(ln.qty_base) * D(po.fx_rate))


@router.post("/purchase-orders/{pid}/receive")
def receive_po(pid: int, body: POReceiveIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("stock.receive"))):
    po = _po(db, pid, lock=True)
    if po.status not in RECEIVABLE:
        raise HTTPException(409, "Receive only against an approved purchase order." if po.status in ("draft", "to_approve")
                            else f"This purchase order is {po.status}.")
    check_warehouse(me, po.warehouse_id)
    s = app_settings(db)
    if body.location_id:
        dest = db.get(Location, body.location_id)
        if dest is None or dest.warehouse_id != po.warehouse_id:
            raise HTTPException(422, f"Pick a location in {po.warehouse.code}.")
    else:
        dest = db.scalar(select(Location).where(Location.warehouse_id == po.warehouse_id, Location.role == "receiving",
                                                Location.is_active).order_by(Location.id))
        if dest is None:
            raise HTTPException(422, f"{po.warehouse.code} has no receiving location.")
    supplier = virtual_location(db, "supplier")
    lines = {ln.id: ln for ln in po.lines}
    try:
        lock_products(db, [ln.product_id for ln in po.lines])
        op = create_operation(db, "receipt", me, po.warehouse, partner=po.supplier.name,
                              reference=clean_text(body.reference, 80, "Reference") or po.number,
                              note=clean_text(body.note, 2000, "Note"))
        op.source_type, op.source_id = "purchase_order", po.id
        for r in body.lines:
            ln = lines.get(r.po_line_id)
            if ln is None:
                raise StockError("A line doesn't belong to this purchase order.")
            p = db.get(Product, ln.product_id)
            per = (ln.qty_base / ln.qty) if ln.qty else Decimal(1)
            qty = r.qty * per
            limit = ln.qty_base * (1 + D(s.match_qty_tolerance_pct) / 100)
            if ln.qty_received + qty > limit:
                raise StockError(f"{p.sku}: that would receive {fmt_qty(ln.qty_received + qty)} {p.uom.symbol}, more than the "
                                 f"{fmt_qty(ln.qty_base)} ordered. Change the order first if the supplier sent more.")
            to = db.get(Location, r.location_id) if r.location_id else dest
            if to is None or to.warehouse_id != po.warehouse_id:
                raise StockError(f"Pick a location in {po.warehouse.code}.")
            cost = line_base_cost(ln, po)
            if p.tracking == "serial":
                serials = [x.strip() for x in (r.serials or []) if x.strip()]
                if Decimal(len(serials)) != qty or len(set(serials)) != len(serials):
                    raise StockError(f"{p.sku}: enter {fmt_qty(qty)} different serial numbers.")
                for sn in serials:
                    post_move(db, op, p, 1, supplier, to, lot=lot_for(db, p, sn, expiry=r.expiry_date), unit_cost=cost,
                              user=me, po_line_id=ln.id)
            else:
                post_move(db, op, p, qty, supplier, to, lot=lot_for(db, p, r.lot_code, expiry=r.expiry_date), unit_cost=cost,
                          user=me, packaging=ln.packaging, entered_qty=r.qty if ln.packaging else None, po_line_id=ln.id)
            ln.qty_received += qty
    except StockError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    po.status = "received" if all(ln.qty_received >= ln.qty_base for ln in po.lines) else "partial"
    events.emit(db, "purchase_order.received", {"id": po.id, "number": po.number, "receipt": op.number, "status": po.status})
    events.operation_posted(db, op)
    audit.record(db, me, "post", "operation", op.id, f"{op.number}: received against {po.number}", request=request)
    db.commit()
    return {"operation_id": op.id, "number": op.number, "purchase_order": get_po(po.id, db, me)}


# ---------------------------------------------------------------- supplier bills and three-way match


def bill_out(b: SupplierBill, full: bool = True) -> dict:
    d = {"id": b.id, "number": b.number, "supplier_invoice_no": b.supplier_invoice_no, "supplier_id": b.supplier_id,
         "supplier": b.supplier.name, "purchase_order_id": b.purchase_order_id, "status": b.status,
         "bill_date": iso(b.bill_date), "due_date": iso(b.due_date), "amount_paid": num(b.amount_paid),
         "open": num(b.total - b.amount_paid), "match_status": b.match_status, "match_notes": b.match_notes,
         "on_hold": b.on_hold, "posted_at": iso(b.posted_at), "created_at": iso(b.created_at), **money_out(b)}
    if b.purchase_order_id:
        d["po_number"] = None
    if full:
        d["lines"] = [{**line_out(ln), "po_line_id": ln.po_line_id} for ln in b.lines]
    return d


class BillLineIn(LineIn):
    po_line_id: int | None = None


class BillIn(BaseModel):
    supplier_id: int | None = None
    purchase_order_id: int | None = None
    supplier_invoice_no: str | None = None
    bill_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    fx_rate: Decimal | None = None
    prices_include_tax: bool | None = None
    notes: str | None = None
    lines: list[BillLineIn] | None = None


def _bill(db: Session, bid: int) -> SupplierBill:
    """Lock a bill (and first its order, whose billed quantities may change)."""
    order_id = db.scalar(select(SupplierBill.purchase_order_id).where(SupplierBill.id == bid))
    if order_id:
        _po(db, order_id, lock=True)
    b = db.scalar(select(SupplierBill).where(SupplierBill.id == bid).with_for_update(of=SupplierBill)
                  .execution_options(populate_existing=True))
    if b is None:
        raise HTTPException(404, "That bill doesn't exist.")
    return b


@router.get("/bills")
def list_bills(q: str = "", status: str = "", supplier_id: int | None = None, page: int = 1,
               db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    stmt = select(SupplierBill).join(Partner, SupplierBill.supplier_id == Partner.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(SupplierBill.number.ilike(like), SupplierBill.supplier_invoice_no.ilike(like), Partner.name.ilike(like)))
    if status == "open":
        stmt = stmt.where(SupplierBill.status.in_(("posted", "partial")))
    elif status == "held":
        stmt = stmt.where(SupplierBill.on_hold)
    elif status:
        stmt = stmt.where(SupplierBill.status == status)
    if supplier_id:
        stmt = stmt.where(SupplierBill.supplier_id == supplier_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(SupplierBill.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [bill_out(b, full=False) for b in rows]}


def _apply_bill(db: Session, b: SupplierBill, body: BillIn) -> None:
    if body.supplier_id is not None:
        sup = db.get(Partner, body.supplier_id)
        if sup is None or not sup.is_supplier:
            raise HTTPException(422, "Pick a supplier.")
        b.supplier_id = sup.id
    sup = db.get(Partner, b.supplier_id)
    if body.supplier_invoice_no is not None:
        b.supplier_invoice_no = clean_text(body.supplier_invoice_no, 80, "Supplier's invoice number", True)
    if body.bill_date is not None:
        b.bill_date = body.bill_date
    if "due_date" in body.model_fields_set:
        b.due_date = body.due_date
    if b.due_date is None:
        b.due_date = due(b.bill_date, sup.payment_terms_days if sup.payment_terms_days is not None else app_settings(db).payment_terms_days)
    if body.notes is not None:
        b.notes = clean_text(body.notes, 4000, "Notes")
    po = db.get(PurchaseOrder, b.purchase_order_id) if b.purchase_order_id else None
    code = body.currency or b.currency or (po.currency if po else None) or sup.currency
    b.currency, b.fx_rate, decimals = doc_money(db, code, body.fx_rate or (po.fx_rate if po and not b.currency else None))
    if body.prices_include_tax is not None:
        b.prices_include_tax = body.prices_include_tax
    if body.lines is not None:
        if not body.lines:
            raise HTTPException(422, "Add at least one line.")
        po_lines = {ln.id: ln for ln in (po.lines if po else [])}
        for li in body.lines:
            if li.po_line_id and li.po_line_id not in po_lines:
                raise HTTPException(422, "A bill line points to another purchase order.")
            if li.po_line_id and not li.product_id:
                li.product_id = po_lines[li.po_line_id].product_id
        set_lines(db, b, SupplierBillLine, body.lines, side="purchases", partner_tax=sup.tax_id_default,
                  include_tax=b.prices_include_tax, decimals=decimals, fx_rate=b.fx_rate, need_product=False)
        for ln, li in zip(b.lines, body.lines, strict=True):
            ln.po_line_id = li.po_line_id


@router.post("/bills")
def create_bill(body: BillIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("bill.edit"))):
    """A draft bill. With purchase_order_id and no lines, the lines are what was received but not yet billed."""
    po = None
    if body.purchase_order_id:
        po = _po(db, body.purchase_order_id)
        body.supplier_id = po.supplier_id
        if body.lines is None:
            body.lines = [BillLineIn(po_line_id=ln.id, product_id=ln.product_id, description=ln.description,
                                     qty=(ln.qty_received - ln.qty_billed) * ln.qty / ln.qty_base, packaging_id=ln.packaging_id,
                                     unit_price=ln.unit_price, discount_pct=ln.discount_pct, tax_id=ln.tax_id)
                          for ln in po.lines if ln.qty_received > ln.qty_billed]
            if not body.lines:
                raise HTTPException(409, "Everything received on this order is already billed.")
        if body.prices_include_tax is None:
            body.prices_include_tax = po.prices_include_tax
    if not body.supplier_id or not body.supplier_invoice_no:
        raise HTTPException(422, "Pick the supplier and enter their invoice number.")
    b = SupplierBill(supplier_id=body.supplier_id, purchase_order_id=po.id if po else None, status="draft",
                     bill_date=body.bill_date or date.today(), currency="", created_by_id=me.id, lines=[],
                     prices_include_tax=bool(body.prices_include_tax))
    _apply_bill(db, b, body)
    db.add(b)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "A bill with that supplier invoice number already exists.")
    audit.record(db, me, "create", "bill", b.id, f"Draft bill {b.supplier_invoice_no} from {b.supplier.name}", request=request)
    db.commit()
    return get_bill(b.id, db, me)


@router.get("/bills/{bid}")
def get_bill(bid: int, db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    b = db.get(SupplierBill, bid)
    if b is None:
        raise HTTPException(404, "That bill doesn't exist.")
    d = bill_out(b)
    if b.purchase_order_id:
        po = db.get(PurchaseOrder, b.purchase_order_id)
        d["po_number"] = po.number
        d["match"] = match_table(db, po, b)
    return d


@router.patch("/bills/{bid}")
def update_bill(bid: int, body: BillIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("bill.edit"))):
    b = _bill(db, bid)
    if b.status != "draft":
        raise HTTPException(409, "A posted bill can't be changed.")
    _apply_bill(db, b, body)
    audit.record(db, me, "update", "bill", b.id, f"Changed draft bill {b.supplier_invoice_no}", request=request)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "A bill with that supplier invoice number already exists.")
    return get_bill(b.id, db, me)


@router.delete("/bills/{bid}")
def delete_bill(bid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("bill.edit"))):
    b = _bill(db, bid)
    if b.status != "draft":
        raise HTTPException(409, "Only a draft bill can be deleted.")
    audit.record(db, me, "delete", "bill", b.id, f"Deleted draft bill {b.supplier_invoice_no}", request=request)
    db.delete(b)
    db.commit()
    return {"ok": True}


def match_table(db: Session, po: PurchaseOrder, bill: SupplierBill | None = None) -> list[dict]:
    """Ordered vs received vs billed per order line (base units) with the prices, for three-way matching."""
    rows = []
    for ln in po.lines:
        this = [bl for bl in (bill.lines if bill else []) if bl.po_line_id == ln.id]
        billed_here = sum((bl.qty_base for bl in this), ZERO)
        prior = ln.qty_billed - (billed_here if bill and bill.status != "draft" else ZERO)
        unit_po = D(ln.line_subtotal) / D(ln.qty_base) if ln.qty_base else ZERO
        unit_bill = (sum((D(bl.line_subtotal) for bl in this), ZERO) / billed_here) if billed_here else None
        rows.append({"po_line_id": ln.id, "sku": ln.product.sku, "description": ln.description,
                     "ordered": num(ln.qty_base), "received": num(ln.qty_received), "billed_before": num(prior),
                     "billed_now": num(billed_here), "po_unit_price": num(round(unit_po, 4)),
                     "bill_unit_price": num(round(unit_bill, 4)) if unit_bill is not None else None})
    return rows


def _check_match(db: Session, b: SupplierBill) -> tuple[str, list[str]]:
    if not b.purchase_order_id:
        return "no_po", []
    s = app_settings(db)
    po = db.get(PurchaseOrder, b.purchase_order_id)
    qty_tol, price_tol = D(s.match_qty_tolerance_pct) / 100, D(s.match_price_tolerance_pct) / 100
    notes = []
    po_lines = {ln.id: ln for ln in po.lines}
    for bl in b.lines:
        if not bl.po_line_id:
            notes.append(f"“{bl.description}” is not on {po.number}.")
            continue
        ln = po_lines[bl.po_line_id]
        billed = ln.qty_billed + bl.qty_base
        if billed > ln.qty_received * (1 + qty_tol):
            notes.append(f"{ln.product.sku}: billed {fmt_qty(billed)} but only {fmt_qty(ln.qty_received)} received.")
        po_unit = D(ln.line_subtotal) / D(ln.qty_base)
        bill_unit = D(bl.line_subtotal) / D(bl.qty_base) * D(b.fx_rate) / D(po.fx_rate)
        if po_unit and abs(bill_unit - po_unit) / po_unit > price_tol:
            notes.append(f"{ln.product.sku}: billed at {round(bill_unit, 2)} per unit, ordered at {round(po_unit, 2)}.")
    return ("variance" if notes else "matched"), notes


@router.post("/bills/{bid}/post")
def post_bill(bid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("bill.edit"))):
    b = _bill(db, bid)
    if b.status != "draft":
        raise HTTPException(409, "Only a draft bill can be posted.")
    if not b.lines:
        raise HTTPException(422, "Add at least one line.")
    b.match_status, b.match_notes = _check_match(db, b)
    b.on_hold = b.match_status == "variance"
    if b.purchase_order_id:
        po_lines = {ln.id: ln for ln in db.get(PurchaseOrder, b.purchase_order_id).lines}
        for bl in b.lines:
            if bl.po_line_id:
                po_lines[bl.po_line_id].qty_billed += bl.qty_base
    b.number = next_doc_number(db, "BILL", b.bill_date)
    b.status, b.posted_at = "posted", datetime.now(UTC)
    events.emit(db, "bill.posted", {"id": b.id, "number": b.number, "total": str(b.total), "currency": b.currency,
                                    "match_status": b.match_status})
    audit.record(db, me, "post", "bill", b.id, f"Posted bill {b.number} ({b.supplier_invoice_no}), match: {b.match_status}",
                 {"match": [None, b.match_notes]} if b.match_notes else None, request)
    db.commit()
    return get_bill(b.id, db, me)


@router.post("/bills/{bid}/release")
def release_bill(bid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("purchase.approve"))):
    """Accept a bill's match differences so it can be paid."""
    b = _bill(db, bid)
    if not b.on_hold:
        raise HTTPException(409, "That bill isn't on hold.")
    b.on_hold, b.variance_approved_by_id = False, me.id
    audit.record(db, me, "approve", "bill", b.id, f"Accepted the differences on bill {b.number}", request=request)
    db.commit()
    return get_bill(b.id, db, me)


# ---------------------------------------------------------------- landed costs


class LandedIn(BaseModel):
    operation_id: int
    description: str
    amount: Decimal = Field(gt=0)
    currency: str | None = None
    fx_rate: Decimal | None = None
    split_by: str = "value"


@router.post("/landed-costs")
def add_landed_cost(body: LandedIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("bill.edit"))):
    """Spread freight, duty or insurance over the goods of one receipt. What is still in stock gets dearer;
    the share of goods already sold is reported as an adjustment to cost of sales."""
    op = db.get(StockOperation, body.operation_id)
    if op is None or op.kind != "receipt":
        raise HTTPException(422, "Pick a receipt.")
    if body.split_by not in ("value", "qty", "weight"):
        raise HTTPException(422, "Split by value, quantity or weight.")
    code, fx, _dec = doc_money(db, body.currency, body.fx_rate)
    base_amount = to_base(body.amount, fx)
    moves = [m for m in op.moves if m.qty > 0]
    products = lock_products(db, [m.product_id for m in moves])
    weights = {m.id: (D(m.value) if body.split_by == "value" else D(m.qty) if body.split_by == "qty"
                      else D(m.qty) * D(m.product.weight_kg or 0)) for m in moves}
    total_w = sum(weights.values(), ZERO)
    if total_w <= 0:
        raise HTTPException(422, "Those goods have no value or weight to split by. Pick another way to split.")
    alloc, left = [], base_amount
    for i, m in enumerate(moves):
        share = left if i == len(moves) - 1 else round_to(base_amount * weights[m.id] / total_w, 2)
        left -= share
        layer = db.scalar(select(CostLayer).where(CostLayer.move_id == m.id).with_for_update()
                          .execution_options(populate_existing=True))
        in_stock_frac = (layer.remaining_qty / layer.qty) if layer and layer.qty else ZERO
        p = products[m.product_id]
        if layer is not None:
            layer.unit_cost = cost4(layer.unit_cost + share / layer.qty)
        stocked = share * in_stock_frac
        qty_now = on_hand(db, p.id)
        if qty_now > 0:
            p.avg_cost = cost4(p.avg_cost + stocked / qty_now)
        db.flush()
        alloc.append({"move_id": m.id, "sku": m.product.sku, "qty": num(m.qty), "amount": num(share),
                      "to_stock": num(round_to(stocked, 2)), "to_cost_of_sales": num(round_to(share - stocked, 2))})
    lc = LandedCost(number=next_doc_number(db, "LC"), operation_id=op.id,
                    description=clean_text(body.description, 200, "Description", True), amount=body.amount,
                    currency=code, fx_rate=fx, split_by=body.split_by, allocation=alloc, created_by_id=me.id)
    db.add(lc)
    db.flush()
    audit.record(db, me, "post", "landed_cost", lc.id, f"{lc.number}: {lc.description} {body.amount} {code} on {op.number}",
                 request=request)
    db.commit()
    return landed_out(lc, base_currency(db))


def landed_out(lc: LandedCost, base: str) -> dict:
    return {"id": lc.id, "number": lc.number, "operation_id": lc.operation_id, "description": lc.description,
            "amount": num(lc.amount), "currency": lc.currency, "fx_rate": num(lc.fx_rate), "split_by": lc.split_by,
            "allocation": lc.allocation, "base_currency": base, "created_at": iso(lc.created_at)}


@router.get("/landed-costs")
def list_landed(operation_id: int | None = None, db: Session = Depends(get_db), _=Depends(need("costs.view"))):
    stmt = select(LandedCost).order_by(LandedCost.id.desc())
    if operation_id:
        stmt = stmt.where(LandedCost.operation_id == operation_id)
    base = base_currency(db)
    return [landed_out(x, base) for x in db.scalars(stmt.limit(200))]


_ = StockMove
