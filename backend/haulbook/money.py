"""Currencies, taxes, document totals and gap-free document numbers."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from haulbook.models import AppSettings, Currency, DocSeries, Tax

ZERO = Decimal(0)
TAXED = ("standard", "reduced")


def D(v) -> Decimal:
    if v is None or v == "":
        return ZERO
    return v if isinstance(v, Decimal) else Decimal(str(v))


def base_currency(db: Session) -> str:
    return db.get(AppSettings, 1).currency


def currency(db: Session, code: str | None) -> Currency:
    code = (code or base_currency(db)).upper()
    c = db.get(Currency, code)
    if c is None or not c.is_active:
        raise HTTPException(422, f"Currency {code} isn't set up. Add it under Settings > Currencies.")
    return c


def round_to(v: Decimal, decimals: int) -> Decimal:
    return D(v).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)


def fx_for(db: Session, code: str, rate=None) -> Decimal:
    """Rate to the base currency: the one given, else the currency's current rate."""
    if code == base_currency(db):
        return Decimal(1)
    if rate not in (None, ""):
        r = D(rate)
        if r <= 0:
            raise HTTPException(422, "The exchange rate must be more than zero.")
        return r
    return currency(db, code).rate


def to_base(amount, fx_rate) -> Decimal:
    return round_to(D(amount) * D(fx_rate), 2)


def tax_or_default(db: Session, tax_id: int | None, *, side: str, fallbacks: tuple = ()) -> Tax | None:
    """The tax for a line: the one picked, else the first fallback (product, partner), else the company default."""
    for tid in (tax_id, *fallbacks):
        if tid:
            t = db.get(Tax, tid)
            if t is None or not t.is_active:
                raise HTTPException(422, "Pick a tax from the list.")
            return t
    col = Tax.is_default_sales if side == "sales" else Tax.is_default_purchases
    return db.scalar(select(Tax).where(col, Tax.is_active).order_by(Tax.id))


def price_line(line, tax: Tax | None, include_tax: bool, decimals: int) -> None:
    """Fill a document line's tax fields and amounts. Works for any LineMixin row."""
    line.tax_id = tax.id if tax else None
    line.tax_name = tax.name if tax else "No tax"
    line.tax_kind = tax.kind if tax else "exempt"
    line.tax_rate = tax.rate if tax else ZERO
    rate = (D(line.tax_rate) / 100) if line.tax_kind in TAXED else ZERO
    gross = D(line.qty) * D(line.unit_price) * (1 - D(line.discount_pct) / 100)
    if include_tax:
        total = round_to(gross, decimals)
        tax_amt = round_to(total - total / (1 + rate), decimals) if rate else ZERO
        line.line_subtotal, line.line_tax, line.line_total = total - tax_amt, tax_amt, total
    else:
        sub = round_to(gross, decimals)
        tax_amt = round_to(sub * rate, decimals)
        line.line_subtotal, line.line_tax, line.line_total = sub, tax_amt, sub + tax_amt


def total_doc(doc) -> None:
    doc.subtotal = sum((D(ln.line_subtotal) for ln in doc.lines), ZERO)
    doc.tax_total = sum((D(ln.line_tax) for ln in doc.lines), ZERO)
    doc.total = sum((D(ln.line_total) for ln in doc.lines), ZERO)


def tax_summary(doc, db: Session | None = None) -> list[dict]:
    """Taxable amount and tax per tax, plus the notes to print (reverse charge, exempt...)."""
    rows: dict[str, dict] = {}
    for ln in doc.lines:
        r = rows.setdefault(ln.tax_name, {"name": ln.tax_name, "kind": ln.tax_kind, "rate": float(ln.tax_rate),
                                          "base": ZERO, "tax": ZERO, "note": None})
        r["base"] += D(ln.line_subtotal)
        r["tax"] += D(ln.line_tax)
        if db is not None and ln.tax_id and r["note"] is None:
            t = db.get(Tax, ln.tax_id)
            r["note"] = t.note if t else None
    return [{**r, "base": float(r["base"]), "tax": float(r["tax"])} for r in rows.values()]


def next_doc_number(db: Session, doc_type: str, on: date | None = None) -> str:
    """Take the next number of a series. Call inside the transaction that saves the document:
    the row lock makes concurrent callers wait, and a rollback gives the number back, so there are no gaps."""
    s = db.scalar(select(DocSeries).where(DocSeries.doc_type == doc_type).with_for_update())
    if s is None:
        raise HTTPException(500, f"Numbering for {doc_type} is missing.")
    on = on or date.today()
    if s.yearly_reset and s.current_year != on.year:
        s.current_year, s.next_number = on.year, 1
    n = s.next_number
    s.next_number = n + 1
    prefix = s.prefix.replace("{YYYY}", f"{on.year:04d}").replace("{YY}", f"{on.year % 100:02d}")
    return f"{prefix}{n:0{s.padding}d}"


def preview_number(s: DocSeries, on: date | None = None) -> str:
    on = on or date.today()
    n = 1 if s.yearly_reset and s.current_year != on.year else s.next_number
    return f"{s.prefix.replace('{YYYY}', f'{on.year:04d}').replace('{YY}', f'{on.year % 100:02d}')}{n:0{s.padding}d}"
