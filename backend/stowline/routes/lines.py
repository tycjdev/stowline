"""Shared pieces for priced documents: line input, pricing and output."""

from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from stowline.models import Packaging, Product, Tax
from stowline.money import D, base_currency, currency, fx_for, price_line, round_to, tax_or_default, total_doc
from stowline.routes.common import iso, num


class LineIn(BaseModel):
    id: int | None = None
    product_id: int | None = None
    description: str = ""
    qty: Decimal = Field(gt=0)
    packaging_id: int | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)
    discount_pct: Decimal = Field(default=Decimal(0), ge=0, le=100)
    tax_id: int | None = None


def fill_line(db: Session, line, li: LineIn, *, side: str, partner_tax: int | None, include_tax: bool,
              decimals: int, fx_rate: Decimal, need_product: bool = True) -> None:
    """Copy one input line onto a document line and price it."""
    p = db.get(Product, li.product_id) if li.product_id else None
    if need_product and p is None:
        raise HTTPException(422, "Pick a product for every line.")
    if li.product_id and p is None:
        raise HTTPException(422, "One of the products doesn't exist.")
    if p is not None and not p.is_active:
        raise HTTPException(422, f"{p.sku} is archived.")
    pack = None
    if li.packaging_id:
        pack = next((k for k in (p.packagings if p else []) if k.id == li.packaging_id), None)
        if pack is None:
            raise HTTPException(422, "That packaging doesn't belong to the product.")
    if p is not None:
        line.product_id = p.id
        line.packaging_id = pack.id if pack else None
    line.description = (li.description or "").strip()[:300] or (f"{p.name}" if p else "")
    if not line.description:
        raise HTTPException(422, "Every line needs a product or a description.")
    line.qty = li.qty
    line.qty_base = li.qty * (pack.qty if pack else 1)
    if p is not None and p.uom.decimals == 0 and line.qty_base != line.qty_base.to_integral():
        raise HTTPException(422, f"{p.sku} is counted in whole {p.uom.name.lower()}s.")
    if li.unit_price is None:
        base_price = (p.sale_price if side == "sales" else (p.standard_cost or p.avg_cost)) if p else None
        unit = D(base_price) * (pack.qty if pack else 1) / D(fx_rate) if base_price else Decimal(0)
        line.unit_price = round_to(unit, 4)
    else:
        line.unit_price = li.unit_price
    line.discount_pct = li.discount_pct
    fallback = (p.sales_tax_id if side == "sales" else p.purchase_tax_id) if p else None
    tax = tax_or_default(db, li.tax_id, side=side, fallbacks=(partner_tax, fallback))
    price_line(line, tax, include_tax, decimals)


def set_lines(db: Session, doc, line_cls, lines_in: list[LineIn], **kw) -> None:
    """Replace a draft's lines with the input, keeping ids of lines that stay."""
    keep = {ln.id: ln for ln in doc.lines}
    new = []
    for li in lines_in:
        ln = keep.pop(li.id, None) if li.id else None
        ln = ln or line_cls()
        fill_line(db, ln, li, **kw)
        new.append(ln)
    doc.lines[:] = new
    total_doc(doc)


def doc_money(db: Session, code: str | None, rate) -> tuple[str, Decimal, int]:
    c = currency(db, code or base_currency(db))
    return c.code, fx_for(db, c.code, rate), c.decimals


def line_out(ln) -> dict:
    d = {"id": ln.id, "product_id": getattr(ln, "product_id", None), "description": ln.description, "qty": num(ln.qty),
         "qty_base": num(ln.qty_base), "unit_price": num(ln.unit_price), "discount_pct": num(ln.discount_pct),
         "tax_id": ln.tax_id, "tax_name": ln.tax_name, "tax_kind": ln.tax_kind, "tax_rate": num(ln.tax_rate),
         "line_subtotal": num(ln.line_subtotal), "line_tax": num(ln.line_tax), "line_total": num(ln.line_total),
         "packaging_id": getattr(ln, "packaging_id", None)}
    p = getattr(ln, "product", None)
    if p is not None:
        d.update(sku=p.sku, uom=p.uom.symbol, tracking=p.tracking, track_expiry=p.track_expiry)
    pack = getattr(ln, "packaging", None)
    d["packaging"] = pack.name if pack else None
    d["packaging_qty"] = num(pack.qty) if pack else None
    return d


def money_out(doc) -> dict:
    return {"currency": doc.currency, "fx_rate": num(doc.fx_rate), "prices_include_tax": doc.prices_include_tax,
            "subtotal": num(doc.subtotal), "tax_total": num(doc.tax_total), "total": num(doc.total), "notes": doc.notes}


def due(d: date | None, days: int | None):
    from datetime import timedelta
    return (d + timedelta(days=days or 0)) if d else None


_ = (Packaging, Tax, iso)
