"""Customers and suppliers."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from stowline import audit
from stowline.auth import need, require_user
from stowline.db import get_db
from stowline.models import INCOTERMS, Currency, Invoice, Partner, Payment, PaymentAllocation, SupplierBill, Tax, User
from stowline.money import next_doc_number
from stowline.routes.common import clean_email, clean_text, iso, num

router = APIRouter(prefix="/api", tags=["partners"])


def partner_out(p: Partner, balance=None) -> dict:
    return {"id": p.id, "code": p.code, "name": p.name, "is_customer": p.is_customer, "is_supplier": p.is_supplier,
            "tax_id": p.tax_id, "contact_name": p.contact_name, "email": p.email, "phone": p.phone,
            "billing_address": p.billing_address, "shipping_address": p.shipping_address, "country": p.country,
            "currency": p.currency, "payment_terms_days": p.payment_terms_days, "tax_id_default": p.tax_id_default,
            "lead_time_days": p.lead_time_days, "incoterm": p.incoterm, "incoterm_place": p.incoterm_place,
            "credit_limit": num(p.credit_limit), "notes": p.notes, "is_active": p.is_active,
            "created_at": iso(p.created_at), "balance": balance}


def unapplied_payments(db: Session, direction: str, partner_id: int | None = None) -> list[tuple[Payment, Decimal]]:
    """Payments with money not yet set against an invoice or bill, and how much."""
    used = (select(PaymentAllocation.payment_id, func.sum(PaymentAllocation.amount).label("used"))
            .group_by(PaymentAllocation.payment_id).subquery())
    left = Payment.amount - func.coalesce(used.c.used, 0)
    stmt = select(Payment, left).outerjoin(used, used.c.payment_id == Payment.id).where(
        Payment.voided_at.is_(None), Payment.direction == direction, left > 0).order_by(Payment.id)
    if partner_id:
        stmt = stmt.where(Payment.partner_id == partner_id)
    return [(p, x) for p, x in db.execute(stmt)]


def open_balance(db: Session, partner_id: int) -> dict:
    """What the customer owes us and what we owe the supplier, in each document's currency, plus base totals."""
    ar = db.execute(select(Invoice.currency, Invoice.kind, func.sum(Invoice.total - Invoice.amount_paid),
                           func.sum((Invoice.total - Invoice.amount_paid) * Invoice.fx_rate))
                    .where(Invoice.customer_id == partner_id, Invoice.status.in_(("posted", "partial")))
                    .group_by(Invoice.currency, Invoice.kind)).all()
    ap = db.execute(select(SupplierBill.currency, func.sum(SupplierBill.total - SupplierBill.amount_paid),
                           func.sum((SupplierBill.total - SupplierBill.amount_paid) * SupplierBill.fx_rate))
                    .where(SupplierBill.supplier_id == partner_id, SupplierBill.status.in_(("posted", "partial")))
                    .group_by(SupplierBill.currency)).all()
    recv = sum((float(b) * (-1 if k == "credit_note" else 1) for _c, k, _a, b in ar), 0.0)
    pay = sum((float(b) for _c, _a, b in ap), 0.0)
    recv -= sum(float(x * p.fx_rate) for p, x in unapplied_payments(db, "in", partner_id))
    pay -= sum(float(x * p.fx_rate) for p, x in unapplied_payments(db, "out", partner_id))
    return {"receivable_base": round(recv, 2), "payable_base": round(pay, 2)}


@router.get("/partners")
def list_partners(q: str = "", role: str = "", include_inactive: bool = False, page: int = 1, per_page: int = 50,
                  db: Session = Depends(get_db), _=Depends(require_user)):
    per_page = max(1, min(per_page, 500))
    stmt = select(Partner)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Partner.name.ilike(like), Partner.code.ilike(like), Partner.email.ilike(like),
                              Partner.tax_id.ilike(like)))
    if role == "customer":
        stmt = stmt.where(Partner.is_customer)
    elif role == "supplier":
        stmt = stmt.where(Partner.is_supplier)
    if not include_inactive:
        stmt = stmt.where(Partner.is_active)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Partner.name).offset((max(page, 1) - 1) * per_page).limit(per_page))
    return {"total": total, "page": page, "per_page": per_page, "items": [partner_out(p) for p in rows]}


class PartnerIn(BaseModel):
    code: str | None = None
    name: str | None = None
    is_customer: bool | None = None
    is_supplier: bool | None = None
    tax_id: str | None = None
    contact_name: str | None = None
    email: str | None = None
    phone: str | None = None
    billing_address: str | None = None
    shipping_address: str | None = None
    country: str | None = None
    currency: str | None = None
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    tax_id_default: int | None = None
    lead_time_days: int | None = Field(default=None, ge=0, le=365)
    incoterm: str | None = None
    incoterm_place: str | None = None
    credit_limit: Decimal | None = Field(default=None, ge=0)
    notes: str | None = None
    is_active: bool | None = None


NULLABLE = {"tax_id", "contact_name", "email", "phone", "country", "currency", "payment_terms_days", "tax_id_default",
            "lead_time_days", "incoterm", "incoterm_place", "credit_limit"}


def _clean(db: Session, body: PartnerIn) -> dict:
    data = body.model_dump(exclude_unset=True)
    for k, n in (("name", 200), ("tax_id", 40), ("contact_name", 120), ("phone", 60), ("billing_address", 1000),
                 ("shipping_address", 1000), ("incoterm_place", 80), ("notes", 4000)):
        if k in data:
            data[k] = clean_text(data[k], n, k.replace("_", " ").capitalize(), required=k == "name")
    if data.get("email"):
        data["email"] = clean_email(data["email"])
    if "code" in data:
        data["code"] = clean_text(data["code"], 20, "Code").upper() or None
        if data["code"] is None:
            del data["code"]
    if "country" in data:
        data["country"] = (data["country"] or "").strip().upper()[:2] or None
    if data.get("currency"):
        data["currency"] = data["currency"].upper()
        if not db.get(Currency, data["currency"]):
            raise HTTPException(422, f"Currency {data['currency']} isn't set up. Add it under Settings first.")
    if data.get("incoterm"):
        data["incoterm"] = data["incoterm"].upper()
        if data["incoterm"] not in INCOTERMS:
            raise HTTPException(422, "Pick an Incoterm from the list.")
    if data.get("tax_id_default") and not db.get(Tax, data["tax_id_default"]):
        raise HTTPException(422, "Pick a tax from the list.")
    for k in list(data):
        if data[k] in ("", None) and k in NULLABLE:
            data[k] = None
        elif data[k] is None:
            del data[k]
    return data


@router.post("/partners")
def create_partner(body: PartnerIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("partners.edit"))):
    if not body.name:
        raise HTTPException(422, "Name is required.")
    data = _clean(db, body)
    if not data.get("is_customer") and not data.get("is_supplier"):
        raise HTTPException(422, "Tick customer, supplier or both.")
    data.setdefault("code", next_doc_number(db, "PART"))
    if db.scalar(select(Partner).where(Partner.code == data["code"])):
        raise HTTPException(409, "Another partner already uses that code.")
    p = Partner(**data)
    db.add(p)
    db.flush()
    audit.record(db, me, "create", "partner", p.id, f"Added {'customer' if p.is_customer else 'supplier'} {p.name}", request=request)
    db.commit()
    return partner_out(p)


@router.get("/partners/{pid}")
def get_partner(pid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    p = db.get(Partner, pid)
    if p is None:
        raise HTTPException(404, "That partner doesn't exist.")
    return partner_out(p, open_balance(db, p.id))


@router.patch("/partners/{pid}")
def update_partner(pid: int, body: PartnerIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("partners.edit"))):
    p = db.get(Partner, pid)
    if p is None:
        raise HTTPException(404, "That partner doesn't exist.")
    data = _clean(db, body)
    if data.get("code") and data["code"] != p.code and db.scalar(select(Partner).where(Partner.code == data["code"])):
        raise HTTPException(409, "Another partner already uses that code.")
    changes = audit.diff(p, data)
    if not p.is_customer and not p.is_supplier:
        raise HTTPException(422, "Tick customer, supplier or both.")
    if changes:
        audit.record(db, me, "update", "partner", p.id, f"Changed {p.name}: {', '.join(changes)}", changes, request)
    db.commit()
    return partner_out(p, open_balance(db, p.id))
