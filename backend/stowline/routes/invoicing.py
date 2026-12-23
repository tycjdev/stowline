"""Sales invoices and credit notes, payments in and out, and the aging of what is owed."""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from stowline import audit, events
from stowline.auth import need
from stowline.db import get_db
from stowline.models import (
    Invoice, InvoiceLine, Package, Partner, Payment, PaymentAllocation, SalesOrder, SalesOrderLine, Shipment,
    SupplierBill, User,
)
from stowline.money import D, ZERO, base_currency, currency, fx_for, next_doc_number, round_to
from stowline.routes.common import app_settings, clean_text, iso, num
from stowline.routes.partners import unapplied_payments
from stowline.routes.lines import LineIn, doc_money, due, line_out, money_out, set_lines

router = APIRouter(prefix="/api", tags=["invoicing"])


def invoice_out(inv: Invoice, full: bool = True) -> dict:
    today = date.today()
    open_amt = inv.total - inv.amount_paid
    d = {"id": inv.id, "kind": inv.kind, "number": inv.number, "status": inv.status, "customer_id": inv.customer_id,
         "customer": inv.customer.name, "sales_order_id": inv.sales_order_id, "shipment_id": inv.shipment_id,
         "credit_for_id": inv.credit_for_id, "invoice_date": iso(inv.invoice_date), "due_date": iso(inv.due_date),
         "customer_ref": inv.customer_ref, "bill_to": inv.bill_to, "customer_tax_id": inv.customer_tax_id,
         "reason": inv.reason, "amount_paid": num(inv.amount_paid), "open": num(open_amt),
         "overdue_days": (today - inv.due_date).days if inv.due_date and inv.status in ("posted", "partial") and inv.kind == "invoice" and inv.due_date < today else 0,
         "posted_at": iso(inv.posted_at), "created_at": iso(inv.created_at), **money_out(inv)}
    if full:
        d["lines"] = [{**line_out(ln), "so_line_id": ln.so_line_id, "credit_line_id": ln.credit_line_id} for ln in inv.lines]
    return d


def _inv(db: Session, iid: int, lock: bool = False) -> Invoice:
    stmt = select(Invoice).where(Invoice.id == iid)
    inv = db.scalar(stmt.with_for_update(of=Invoice).execution_options(populate_existing=True) if lock else stmt)
    if inv is None:
        raise HTTPException(404, "That invoice doesn't exist.")
    return inv


def _lock_invoices(db: Session, *ids: int) -> dict[int, Invoice]:
    """Lock several invoices, lowest id first, so two people can't block each other."""
    return {i: _inv(db, i, lock=True) for i in sorted(set(ids))}


def _credited(db: Session, inv: Invoice, *, skip: int | None = None, posted_only: bool = False) -> dict[int, tuple[Decimal, Decimal]]:
    """Quantity and amount already credited, per line of the invoice."""
    stmt = (select(InvoiceLine.credit_line_id, func.sum(InvoiceLine.qty), func.sum(InvoiceLine.line_total))
            .join(Invoice, InvoiceLine.invoice_id == Invoice.id)
            .where(Invoice.credit_for_id == inv.id, InvoiceLine.credit_line_id.is_not(None)).group_by(InvoiceLine.credit_line_id))
    if skip:
        stmt = stmt.where(Invoice.id != skip)
    if posted_only:
        stmt = stmt.where(Invoice.status != "draft")
    return {k: (q, a) for k, q, a in db.execute(stmt)}


def _check_credit(db: Session, cn: Invoice, inv: Invoice, posted_only: bool = False) -> None:
    """All credit notes of an invoice together can't be more than the invoice, line by line."""
    before = _credited(db, inv, skip=cn.id, posted_only=posted_only)
    lines = {x.id: x for x in inv.lines}
    for x in cn.lines:
        orig = lines.get(x.credit_line_id)
        if orig is None:
            raise HTTPException(422, f"“{x.description}” isn't on {inv.number}. A credit note only holds lines of its invoice.")
        qty, amount = before.get(orig.id, (ZERO, ZERO))
        if qty + x.qty > orig.qty:
            raise HTTPException(409, f"“{orig.description}”: {orig.qty.normalize():f} invoiced, {qty.normalize():f} already credited. "
                                     f"You can credit {max(ZERO, orig.qty - qty).normalize():f} more.")
        if amount + x.line_total > orig.line_total + Decimal("0.05"):  # a few cents for rounding split credits
            raise HTTPException(409, f"“{orig.description}”: that credits more money than was invoiced ({orig.line_total} {inv.currency}).")
        before[orig.id] = (qty + x.qty, amount + x.line_total)


@router.get("/invoices")
def list_invoices(q: str = "", status: str = "", kind: str = "", customer_id: int | None = None, page: int = 1,
                  db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    stmt = select(Invoice).join(Partner, Invoice.customer_id == Partner.id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Invoice.number.ilike(like), Partner.name.ilike(like), Invoice.customer_ref.ilike(like)))
    if kind:
        stmt = stmt.where(Invoice.kind == kind)
    if status == "open":
        stmt = stmt.where(Invoice.status.in_(("posted", "partial")))
    elif status == "overdue":
        stmt = stmt.where(Invoice.status.in_(("posted", "partial")), Invoice.kind == "invoice", Invoice.due_date < date.today())
    elif status:
        stmt = stmt.where(Invoice.status == status)
    if customer_id:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Invoice.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [invoice_out(i, full=False) for i in rows]}


class InvoiceLineIn(LineIn):
    so_line_id: int | None = None
    credit_line_id: int | None = None  # credit notes: the invoice line being credited


class InvoiceIn(BaseModel):
    customer_id: int | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    customer_ref: str | None = None
    bill_to: str | None = None
    customer_tax_id: str | None = None
    currency: str | None = None
    fx_rate: Decimal | None = None
    prices_include_tax: bool | None = None
    notes: str | None = None
    reason: str | None = None
    lines: list[InvoiceLineIn] | None = None


def _apply(db: Session, inv: Invoice, body: InvoiceIn) -> None:
    if body.customer_id is not None:
        c = db.get(Partner, body.customer_id)
        if c is None or not c.is_customer:
            raise HTTPException(422, "Pick a customer.")
        if inv.customer_id != c.id:
            if inv.sales_order_id or inv.credit_for_id:
                raise HTTPException(422, "The customer comes from the order or invoice this was made from.")
            inv.customer_id = c.id
            inv.bill_to = c.billing_address
            inv.customer_tax_id = c.tax_id
    c = db.get(Partner, inv.customer_id)
    if body.invoice_date is not None:
        inv.invoice_date = body.invoice_date
    for k, n in (("customer_ref", 80), ("bill_to", 1000), ("customer_tax_id", 40), ("notes", 4000), ("reason", 200)):
        v = getattr(body, k)
        if v is not None:
            setattr(inv, k, clean_text(v, n, k.replace("_", " ").capitalize()) or (None if k in ("customer_ref", "customer_tax_id", "reason") else ""))
    so = db.get(SalesOrder, inv.sales_order_id) if inv.sales_order_id else None
    terms = (so.payment_terms_days if so and so.payment_terms_days is not None else
             c.payment_terms_days if c.payment_terms_days is not None else app_settings(db).payment_terms_days)
    inv.due_date = body.due_date if "due_date" in body.model_fields_set and body.due_date else due(inv.invoice_date, terms)
    if inv.kind == "credit_note":
        inv.due_date = None
    if inv.credit_for_id and body.currency and body.currency != inv.currency:
        raise HTTPException(422, "A credit note keeps the currency of its invoice.")
    code = body.currency or inv.currency or (so.currency if so else None) or c.currency
    inv.currency, inv.fx_rate, decimals = doc_money(db, code, body.fx_rate or (so.fx_rate if so and not inv.currency else None))
    if body.prices_include_tax is not None:
        inv.prices_include_tax = body.prices_include_tax
    if body.lines is not None:
        if not body.lines:
            raise HTTPException(422, "Add at least one line.")
        so_lines = {ln.id: ln for ln in (so.lines if so else [])}
        for li in body.lines:
            if li.so_line_id and li.so_line_id not in so_lines:
                raise HTTPException(422, "A line points to another order.")
        set_lines(db, inv, InvoiceLine, body.lines, side="sales", partner_tax=c.tax_id_default,
                  include_tax=inv.prices_include_tax, decimals=decimals, fx_rate=inv.fx_rate, need_product=False)
        for ln, li in zip(inv.lines, body.lines, strict=True):
            ln.so_line_id = li.so_line_id
            if inv.credit_for_id:
                ln.credit_line_id = li.credit_line_id or ln.credit_line_id


def _from_order(so: SalesOrder, basis: str, shipment: Shipment | None) -> list[InvoiceLineIn]:
    """Lines not yet invoiced: what was shipped (default), what was ordered, or what one shipment held."""
    shipped_in = {}
    if shipment is not None:
        for p in shipment.packages:
            for pl in p.lines:
                shipped_in[pl.so_line_id] = shipped_in.get(pl.so_line_id, ZERO) + pl.qty
    out = []
    for ln in so.lines:
        if shipment is not None:
            qty_base = min(shipped_in.get(ln.id, ZERO), ln.qty_base - ln.qty_invoiced)
        else:
            qty_base = (ln.qty_shipped if basis == "shipped" else ln.qty_base) - ln.qty_invoiced
        if qty_base <= 0:
            continue
        per = ln.qty_base / ln.qty if ln.qty else Decimal(1)
        out.append(InvoiceLineIn(so_line_id=ln.id, product_id=ln.product_id, description=ln.description, qty=qty_base / per,
                                 packaging_id=ln.packaging_id, unit_price=ln.unit_price, discount_pct=ln.discount_pct,
                                 tax_id=ln.tax_id))
    return out


class FromOrderIn(BaseModel):
    sales_order_id: int | None = None
    shipment_id: int | None = None
    basis: str = "shipped"  # shipped or ordered


@router.post("/invoices")
def create_invoice(body: InvoiceIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    """A draft invoice typed in by hand."""
    if not body.customer_id or not body.lines:
        raise HTTPException(422, "Pick a customer and add at least one line.")
    inv = Invoice(kind="invoice", status="draft", customer_id=0, invoice_date=body.invoice_date or date.today(),
                  currency="", created_by_id=me.id, lines=[], bill_to="", prices_include_tax=bool(
                      body.prices_include_tax if body.prices_include_tax is not None else app_settings(db).prices_include_tax))
    _apply(db, inv, body)
    db.add(inv)
    db.flush()
    audit.record(db, me, "create", "invoice", inv.id, f"Draft invoice for {inv.customer.name}", request=request)
    db.commit()
    return invoice_out(inv)


@router.post("/invoices/from-order")
def invoice_from_order(body: FromOrderIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    sh = db.get(Shipment, body.shipment_id) if body.shipment_id else None
    so = db.get(SalesOrder, sh.sales_order_id if sh else (body.sales_order_id or 0))
    if so is None:
        raise HTTPException(422, "Pick an order or a shipment.")
    if so.status in ("draft", "cancelled"):
        raise HTTPException(409, "Confirm the order before invoicing it.")
    lines = _from_order(so, body.basis, sh)
    if not lines:
        raise HTTPException(409, "Nothing on this order is left to invoice" + (" yet: ship it first, or invoice what was ordered." if body.basis == "shipped" else "."))
    inv = Invoice(kind="invoice", status="draft", customer_id=so.customer_id, sales_order_id=so.id,
                  shipment_id=sh.id if sh else None, invoice_date=date.today(), currency="", created_by_id=me.id,
                  lines=[], bill_to=so.customer.billing_address, customer_tax_id=so.customer.tax_id,
                  customer_ref=so.customer_ref, prices_include_tax=so.prices_include_tax)
    _apply(db, inv, InvoiceIn(lines=lines, currency=so.currency, fx_rate=so.fx_rate))
    db.add(inv)
    db.flush()
    audit.record(db, me, "create", "invoice", inv.id, f"Draft invoice from {so.number}" + (f" / {sh.number}" if sh else ""), request=request)
    db.commit()
    return invoice_out(inv)


@router.get("/invoices/{iid}")
def get_invoice(iid: int, db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    inv = _inv(db, iid)
    d = invoice_out(inv)
    d["payments"] = [{"payment_id": p.id, "number": p.number, "date": iso(p.payment_date), "amount": num(a.amount),
                      "method": p.method, "reference": p.reference}
                     for a, p in db.execute(select(PaymentAllocation, Payment).join(Payment)
                                            .where(PaymentAllocation.invoice_id == inv.id).order_by(Payment.id))]
    d["credit_notes"] = [{"id": c.id, "number": c.number, "total": num(c.total), "status": c.status}
                         for c in db.scalars(select(Invoice).where(Invoice.credit_for_id == inv.id))]
    if inv.credit_for_id:
        d["credit_for_number"] = db.get(Invoice, inv.credit_for_id).number
    if inv.sales_order_id:
        d["order_number"] = db.get(SalesOrder, inv.sales_order_id).number
    return d


@router.patch("/invoices/{iid}")
def update_invoice(iid: int, body: InvoiceIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    first = _inv(db, iid)
    inv = _lock_invoices(db, *(i for i in (iid, first.credit_for_id) if i))[iid]
    if inv.status != "draft":
        raise HTTPException(409, "A posted invoice can't be changed. Issue a credit note to correct it.")
    _apply(db, inv, body)
    if inv.credit_for_id:
        db.flush()
        _check_credit(db, inv, _inv(db, inv.credit_for_id))
    audit.record(db, me, "update", "invoice", inv.id, f"Changed draft {'credit note' if inv.kind == 'credit_note' else 'invoice'}", request=request)
    db.commit()
    return get_invoice(inv.id, db, me)


@router.delete("/invoices/{iid}")
def delete_invoice(iid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    inv = _inv(db, iid, lock=True)
    if inv.status != "draft":
        raise HTTPException(409, "Posted invoices are kept for good. Issue a credit note to cancel one.")
    audit.record(db, me, "delete", "invoice", inv.id, f"Deleted a draft {inv.kind.replace('_', ' ')} for {inv.customer.name}", request=request)
    db.delete(inv)
    db.commit()
    return {"ok": True}


@router.post("/invoices/{iid}/post")
def post_invoice(iid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    """Give the invoice its number and make it final. Numbers come from one locked counter, so they never skip."""
    first = _inv(db, iid)
    so = None
    if first.sales_order_id:  # the order first, then the invoices: the same way round as everywhere else
        so = db.scalar(select(SalesOrder).where(SalesOrder.id == first.sales_order_id).with_for_update(of=SalesOrder)
                       .execution_options(populate_existing=True))
    inv = _lock_invoices(db, *(i for i in (iid, first.credit_for_id) if i))[iid]
    if inv.status != "draft":
        raise HTTPException(409, "This is already posted.")
    if not inv.lines or inv.total <= 0:
        raise HTTPException(422, "An invoice needs at least one line and a total above zero.")
    if inv.kind == "invoice" and so is not None and so.status in ("draft", "cancelled"):
        raise HTTPException(409, f"{so.number} is {so.status}. Confirm it before posting its invoice.")
    if inv.credit_for_id:
        _check_credit(db, inv, _inv(db, inv.credit_for_id), posted_only=True)
    so_lines = {ln.id: ln for ln in (so.lines if so else [])}
    sign = 1 if inv.kind == "invoice" else -1
    for x in inv.lines:
        if x.so_line_id:
            ln = so_lines[x.so_line_id]
            new = ln.qty_invoiced + sign * x.qty_base
            if inv.kind == "invoice" and new > ln.qty_base:
                raise HTTPException(409, f"{ln.product.sku}: that would invoice more than was ordered. Someone may have invoiced it already.")
            ln.qty_invoiced = max(ZERO, new)
    inv.number = next_doc_number(db, "INV" if inv.kind == "invoice" else "CN", inv.invoice_date)
    inv.status, inv.posted_at = "posted", datetime.now(UTC)
    if inv.kind == "credit_note" and inv.credit_for_id:
        target = _inv(db, inv.credit_for_id)
        _apply_credit(db, inv, target, min(inv.total, target.total - target.amount_paid))
    events.emit(db, "invoice.posted" if inv.kind == "invoice" else "credit_note.posted",
                {"id": inv.id, "number": inv.number, "customer": inv.customer.name, "total": str(inv.total), "currency": inv.currency})
    audit.record(db, me, "post", "invoice", inv.id, f"Posted {inv.number} for {inv.customer.name}: {inv.total} {inv.currency}", request=request)
    db.commit()
    return get_invoice(inv.id, db, me)


def _status(doc) -> None:
    if doc.amount_paid <= 0:
        doc.status = "posted"
    elif doc.amount_paid >= doc.total:
        doc.status = "paid"
    else:
        doc.status = "partial"


def _apply_credit(db: Session, cn: Invoice, inv: Invoice, amount: Decimal) -> None:
    if amount <= 0:
        return
    if cn.currency != inv.currency:
        raise HTTPException(422, "A credit note can only be set against an invoice in the same currency.")
    inv.amount_paid += amount
    cn.amount_paid += amount
    _status(inv)
    _status(cn)


class CreditLineIn(BaseModel):
    invoice_line_id: int
    qty: Decimal = Field(gt=0)


class CreditIn(BaseModel):
    reason: str
    lines: list[CreditLineIn] | None = None  # for a partial credit; none = whatever isn't credited yet
    return_id: int | None = None


@router.post("/invoices/{iid}/credit-note")
def credit_note(iid: int, body: CreditIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("invoice.edit"))):
    """A draft credit note against a posted invoice: all of it, or some lines and quantities."""
    inv = _inv(db, iid, lock=True)
    if inv.kind != "invoice" or inv.status not in ("posted", "partial", "paid"):
        raise HTTPException(409, "Credit notes are made from a posted invoice.")
    already = _credited(db, inv)
    wanted = {x.invoice_line_id: x.qty for x in body.lines} if body.lines else None
    if wanted and not set(wanted) <= {x.id for x in inv.lines}:
        raise HTTPException(422, "A line points to another invoice.")
    lines = []
    for x in inv.lines:
        q = wanted.get(x.id, ZERO) if wanted is not None else x.qty - already.get(x.id, (ZERO, ZERO))[0]
        if q <= 0:
            continue
        lines.append(InvoiceLineIn(so_line_id=x.so_line_id, credit_line_id=x.id, product_id=x.product_id,
                                   description=x.description, qty=q, packaging_id=x.packaging_id, unit_price=x.unit_price,
                                   discount_pct=x.discount_pct, tax_id=x.tax_id))
    if not lines:
        raise HTTPException(409, "Everything on this invoice has already been credited.")
    cn = Invoice(kind="credit_note", status="draft", customer_id=inv.customer_id, sales_order_id=inv.sales_order_id,
                 credit_for_id=inv.id, invoice_date=date.today(), currency=inv.currency, fx_rate=inv.fx_rate,
                 prices_include_tax=inv.prices_include_tax, bill_to=inv.bill_to, customer_tax_id=inv.customer_tax_id,
                 customer_ref=inv.customer_ref, created_by_id=me.id, lines=[])
    _apply(db, cn, InvoiceIn(lines=lines, reason=body.reason, fx_rate=inv.fx_rate, currency=inv.currency))
    if not (cn.reason or "").strip():
        raise HTTPException(422, "Say why you are crediting this invoice.")
    db.add(cn)
    db.flush()
    _check_credit(db, cn, inv)
    if body.return_id:
        from stowline.models import Return
        r = db.get(Return, body.return_id)
        if r is not None:
            r.credit_note_id = cn.id
    audit.record(db, me, "create", "invoice", cn.id, f"Draft credit note for {inv.number}", request=request)
    db.commit()
    return get_invoice(cn.id, db, me)


class ApplyCreditIn(BaseModel):
    invoice_id: int
    amount: Decimal = Field(gt=0)


@router.post("/invoices/{iid}/apply-credit")
def apply_credit(iid: int, body: ApplyCreditIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("payments.edit"))):
    docs = _lock_invoices(db, iid, body.invoice_id)
    cn, inv = docs[iid], docs[body.invoice_id]
    if cn.kind != "credit_note" or cn.status not in ("posted", "partial"):
        raise HTTPException(409, "Pick a posted credit note with credit left.")
    if inv.kind != "invoice" or inv.status not in ("posted", "partial") or inv.customer_id != cn.customer_id:
        raise HTTPException(422, "Pick an open invoice of the same customer.")
    amount = min(body.amount, cn.total - cn.amount_paid, inv.total - inv.amount_paid)
    _apply_credit(db, cn, inv, amount)
    audit.record(db, me, "update", "invoice", cn.id, f"Applied {amount} of {cn.number} to {inv.number}", request=request)
    db.commit()
    return get_invoice(cn.id, db, me)


# ---------------------------------------------------------------- payments


def payment_out(p: Payment) -> dict:
    left = ZERO if p.voided_at else p.amount - sum((a.amount for a in p.allocations), ZERO)
    return {"id": p.id, "number": p.number, "direction": p.direction, "partner_id": p.partner_id, "partner": p.partner.name,
            "date": iso(p.payment_date), "amount": num(p.amount), "currency": p.currency, "fx_rate": num(p.fx_rate),
            "method": p.method, "reference": p.reference, "notes": p.notes, "unallocated": num(left),
            "voided_at": iso(p.voided_at), "void_reason": p.void_reason,
            "allocations": [{"invoice_id": a.invoice_id, "bill_id": a.bill_id, "amount": num(a.amount)} for a in p.allocations],
            "created_at": iso(p.created_at)}


@router.get("/payments")
def list_payments(direction: str = "", partner_id: int | None = None, page: int = 1, db: Session = Depends(get_db),
                  _=Depends(need("finance.view"))):
    stmt = select(Payment)
    if direction:
        stmt = stmt.where(Payment.direction == direction)
    if partner_id:
        stmt = stmt.where(Payment.partner_id == partner_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Payment.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [payment_out(p) for p in rows]}


class AllocIn(BaseModel):
    invoice_id: int | None = None
    bill_id: int | None = None
    amount: Decimal = Field(gt=0)


class PaymentIn(BaseModel):
    direction: str  # in = from a customer, out = to a supplier
    partner_id: int
    payment_date: date | None = None
    amount: Decimal = Field(gt=0)
    currency: str | None = None
    fx_rate: Decimal | None = None
    method: str = "bank"
    reference: str = ""
    notes: str = ""
    allocations: list[AllocIn] | None = None  # none = oldest open documents first


METHODS = ("bank", "cash", "card", "cheque", "e-wallet", "other")


def _open_docs(db: Session, direction: str, partner_id: int, code: str) -> list:
    """The partner's open invoices (money in) or bills (money out) in this currency, locked, oldest due first."""
    if direction == "in":
        stmt = select(Invoice).where(Invoice.customer_id == partner_id, Invoice.kind == "invoice", Invoice.currency == code,
                                     Invoice.status.in_(("posted", "partial"))).order_by(Invoice.id).with_for_update(of=Invoice)
    else:
        stmt = select(SupplierBill).where(SupplierBill.supplier_id == partner_id, SupplierBill.currency == code,
                                          SupplierBill.status.in_(("posted", "partial"))
                                          ).order_by(SupplierBill.id).with_for_update(of=SupplierBill)
    docs = db.scalars(stmt.execution_options(populate_existing=True))
    return sorted(docs, key=lambda d: (d.due_date or date.max, d.id))


def _allocate(db: Session, pay: Payment, docs: list, plan: list[tuple[int | None, Decimal | None]] | None, left: Decimal,
              partner: str) -> Decimal:
    """Set a payment against documents: the ones in the plan, or the oldest first. Returns what is left over."""
    word, by_id, auto = "invoice" if pay.direction == "in" else "bill", {d.id: d for d in docs}, plan is None
    for doc_id, amt in ([(d.id, None) for d in docs] if auto else plan):
        doc = by_id.get(doc_id)
        if doc is None:
            raise HTTPException(422, f"Pick an open {word} of {partner} in {pay.currency}.")
        if pay.direction == "out" and doc.on_hold:
            if auto:
                continue
            raise HTTPException(409, f"Bill {doc.number} is on hold for match differences. Accept them first.")
        open_amt = doc.total - doc.amount_paid
        if amt is not None and amt > open_amt:
            raise HTTPException(422, f"{doc.number} only has {open_amt} left to pay.")
        if amt is not None and amt > left:
            raise HTTPException(422, f"Only {left} {pay.currency} of this payment is left to use.")
        take = min(open_amt, left) if amt is None else amt
        if take <= 0:
            continue
        db.add(PaymentAllocation(payment_id=pay.id, invoice_id=doc.id if pay.direction == "in" else None,
                                 bill_id=doc.id if pay.direction == "out" else None, amount=take))
        doc.amount_paid += take
        _status(doc)
        left -= take
    return left


@router.post("/payments")
def record_payment(body: PaymentIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("payments.edit"))):
    if body.direction not in ("in", "out"):
        raise HTTPException(422, "A payment is money in or money out.")
    if body.method not in METHODS:
        raise HTTPException(422, "Pick how it was paid.")
    partner = db.get(Partner, body.partner_id)
    if partner is None:
        raise HTTPException(422, "Pick who paid or who was paid.")
    cur = currency(db, body.currency or partner.currency)
    code = cur.code
    if round_to(body.amount, cur.decimals) != body.amount:
        raise HTTPException(422, f"{code} amounts have at most {cur.decimals} decimals.")
    docs = _open_docs(db, body.direction, partner.id, code)
    pay = Payment(number=next_doc_number(db, "PAY", body.payment_date), direction=body.direction, partner_id=partner.id,
                  payment_date=body.payment_date or date.today(), amount=body.amount, currency=code,
                  fx_rate=fx_for(db, code, body.fx_rate), method=body.method,
                  reference=clean_text(body.reference, 80, "Reference") or None, notes=clean_text(body.notes, 2000, "Notes"),
                  created_by_id=me.id)
    db.add(pay)
    db.flush()
    plan = ([(a.invoice_id if body.direction == "in" else a.bill_id, a.amount) for a in body.allocations]
            if body.allocations is not None else None)
    _allocate(db, pay, docs, plan, body.amount, partner.name)
    db.flush()
    db.refresh(pay)
    events.emit(db, "payment.recorded", {"id": pay.id, "number": pay.number, "direction": pay.direction,
                                         "partner": partner.name, "amount": str(pay.amount), "currency": code})
    audit.record(db, me, "create", "payment", pay.id,
                 f"{pay.number}: {'received' if pay.direction == 'in' else 'paid'} {pay.amount} {code} "
                 f"{'from' if pay.direction == 'in' else 'to'} {partner.name}", request=request)
    db.commit()
    return payment_out(pay)


def _payment(db: Session, pid: int) -> Payment:
    p = db.scalar(select(Payment).where(Payment.id == pid).with_for_update(of=Payment).execution_options(populate_existing=True))
    if p is None:
        raise HTTPException(404, "That payment doesn't exist.")
    if p.voided_at:
        raise HTTPException(409, f"{p.number} was voided.")
    return p


@router.get("/payments/{pid}")
def get_payment(pid: int, db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    p = db.get(Payment, pid)
    if p is None:
        raise HTTPException(404, "That payment doesn't exist.")
    return payment_out(p)


class UsePaymentIn(BaseModel):
    invoice_id: int | None = None
    bill_id: int | None = None
    amount: Decimal | None = Field(default=None, gt=0)  # none = as much as fits


@router.post("/payments/{pid}/allocate")
def allocate_payment(pid: int, body: UsePaymentIn, request: Request, db: Session = Depends(get_db),
                     me: User = Depends(need("payments.edit"))):
    """Use what is left of an advance payment. With no invoice or bill named, the oldest open ones are paid first."""
    p = _payment(db, pid)
    left = p.amount - sum((a.amount for a in p.allocations), ZERO)
    if left <= 0:
        raise HTTPException(409, f"All of {p.number} is already used.")
    doc_id = body.invoice_id if p.direction == "in" else body.bill_id
    after = _allocate(db, p, _open_docs(db, p.direction, p.partner_id, p.currency),
                      [(doc_id, body.amount)] if doc_id else None, left, p.partner.name)
    if after == left:
        raise HTTPException(409, f"{p.partner.name} has no open {'invoice' if p.direction == 'in' else 'bill'} in {p.currency}.")
    audit.record(db, me, "update", "payment", p.id, f"{p.number}: used {left - after} {p.currency}", request=request)
    db.commit()
    db.refresh(p)
    return payment_out(p)


class VoidIn(BaseModel):
    reason: str = ""


@router.post("/payments/{pid}/void")
def void_payment(pid: int, body: VoidIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("payments.edit"))):
    """Undo a payment entered by mistake. It stays on the list as voided and its invoices or bills are open again."""
    p = _payment(db, pid)
    cls, key = (Invoice, "invoice_id") if p.direction == "in" else (SupplierBill, "bill_id")
    docs = {d.id: d for d in db.scalars(select(cls).where(cls.id.in_([getattr(a, key) for a in p.allocations])).order_by(cls.id)
                                        .with_for_update(of=cls).execution_options(populate_existing=True))}
    for a in p.allocations:
        doc = docs[getattr(a, key)]
        doc.amount_paid -= a.amount
        _status(doc)
    freed = ", ".join(d.number for d in docs.values())
    p.allocations.clear()
    p.voided_at, p.voided_by_id = datetime.now(UTC), me.id
    p.void_reason = clean_text(body.reason, 200, "Reason") or None
    audit.record(db, me, "void", "payment", p.id, f"Voided {p.number} ({p.amount} {p.currency}, {p.partner.name})"
                 + (f"; open again: {freed}" if freed else ""), request=request)
    db.commit()
    return payment_out(p)


# ---------------------------------------------------------------- aging


BUCKETS = [("current", None, 0), ("1_30", 1, 30), ("31_60", 31, 60), ("61_90", 61, 90), ("over_90", 91, None)]


@router.get("/aging")
def aging(side: str = "receivable", as_of: date | None = None, db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    """What is owed, by how many days past due, per partner. Amounts in the base currency."""
    as_of = as_of or date.today()
    rows: dict[int, dict] = {}
    if side == "receivable":
        docs = db.scalars(select(Invoice).where(Invoice.status.in_(("posted", "partial"))))
    else:
        docs = db.scalars(select(SupplierBill).where(SupplierBill.status.in_(("posted", "partial"))))
    for d in docs:
        pid = d.customer_id if side == "receivable" else d.supplier_id
        partner = d.customer if side == "receivable" else d.supplier
        open_base = round_to(D(d.total - d.amount_paid) * D(d.fx_rate), 2)
        if getattr(d, "kind", "invoice") == "credit_note":
            open_base, days = -open_base, 0
        else:
            days = (as_of - (d.due_date or d.posted_at.date())).days if (d.due_date or d.posted_at) else 0
        r = rows.setdefault(pid, {"partner_id": pid, "partner": partner.name, "total": ZERO, **{b[0]: ZERO for b in BUCKETS},
                                  "documents": 0})
        key = next(b[0] for b in BUCKETS if (b[1] is None and days <= 0) or (b[1] is not None and days >= b[1] and (b[2] is None or days <= b[2])))
        r[key] += open_base
        r["total"] += open_base
        r["documents"] += 1
    for p, left in unapplied_payments(db, "in" if side == "receivable" else "out"):  # paid in advance: owed the other way
        r = rows.setdefault(p.partner_id, {"partner_id": p.partner_id, "partner": p.partner.name, "total": ZERO,
                                           **{b[0]: ZERO for b in BUCKETS}, "documents": 0})
        base = round_to(left * D(p.fx_rate), 2)
        r["current"] -= base
        r["total"] -= base
        r["documents"] += 1
    out = sorted(rows.values(), key=lambda r: -r["total"])
    totals = {b[0]: num(sum((r[b[0]] for r in out), ZERO)) for b in BUCKETS}
    totals["total"] = num(sum((r["total"] for r in out), ZERO))
    return {"side": side, "as_of": as_of.isoformat(), "currency": base_currency(db), "totals": totals,
            "items": [{k: num(v) if isinstance(v, Decimal) else v for k, v in r.items()} for r in out]}


_ = Package
