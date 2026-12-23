"""Company settings: identity and branding, currencies, taxes, document numbering and carriers."""

import base64
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from haulbook import audit, presets
from haulbook.auth import need, require_user
from haulbook.db import get_db
from haulbook.models import COSTING, TAX_KINDS, Carrier, Currency, DocSeries, StockMove, Tax, User
from haulbook.money import preview_number
from haulbook.routes.common import app_settings, clean_text, iso, num, settings_out

router = APIRouter(prefix="/api", tags=["settings"])
admin = need("settings.edit")


def apply_preset(db: Session, country: str, currency: str = "") -> None:
    """Set country, base currency, formats and taxes from the setup step."""
    s = app_settings(db)
    p = presets.preset(country)
    code = (currency or p[1]).upper()
    if code not in presets.CURRENCIES:
        raise HTTPException(422, "Pick a currency from the list.")
    s.country = country.upper() or None
    s.currency = code
    s.locale, s.date_format, s.tax_label, s.tax_id_label, s.prices_include_tax = p[2], p[3], p[4], p[5], p[6]
    s.setup_done = True
    for c in db.scalars(select(Currency)):
        db.delete(c)
    db.flush()
    db.add(Currency(code=code, name=presets.CURRENCIES[code][0], decimals=presets.CURRENCIES[code][1], rate=1))
    if not db.scalar(select(func.count(Tax.id))):
        for name, rate, kind, ds, dp, note in p[7]:
            db.add(Tax(name=name, rate=Decimal(str(rate)), kind=kind, is_default_sales=ds, is_default_purchases=dp, note=note))


@router.get("/presets")
def get_presets():
    """Countries, currencies, locales and date formats for the setup step (no sign-in needed)."""
    return {"countries": presets.countries(), "locales": presets.LOCALES, "date_formats": presets.DATE_FORMATS,
            "currencies": [{"code": k, "name": v[0], "decimals": v[1]} for k, v in sorted(presets.CURRENCIES.items())]}


# ---------------------------------------------------------------- company settings


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), _=Depends(require_user)):
    return settings_out(app_settings(db), db)


class SettingsIn(BaseModel):
    company_name: str | None = None
    legal_name: str | None = None
    address: str | None = None
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    country: str | None = None
    tax_id_label: str | None = None
    tax_id: str | None = None
    tax_label: str | None = None
    prices_include_tax: bool | None = None
    locale: str | None = None
    date_format: str | None = None
    default_costing: str | None = None
    expiry_warning_days: int | None = None
    gs1_company_prefix: str | None = None
    brand_color: str | None = None
    doc_footer: str | None = None
    bank_details: str | None = None
    payment_terms_days: int | None = Field(default=None, ge=0, le=365)
    po_approval_limit: Decimal | None = Field(default=None, ge=0)
    match_qty_tolerance_pct: Decimal | None = Field(default=None, ge=0, le=100)
    match_price_tolerance_pct: Decimal | None = Field(default=None, ge=0, le=100)
    logo_data: str | None = None  # data:image/png;base64,... ; "" removes it


@router.patch("/settings")
def update_settings(body: SettingsIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    s = app_settings(db)
    data = body.model_dump(exclude_unset=True)
    texts = {"company_name": 120, "legal_name": 200, "address": 1000, "phone": 60, "email": 254, "website": 200,
             "tax_id_label": 30, "tax_id": 40, "tax_label": 30, "doc_footer": 2000, "bank_details": 1000}
    for k, n in texts.items():
        if k in data:
            data[k] = clean_text(data[k], n, k.replace("_", " ").capitalize(), required=k in ("company_name", "tax_id_label", "tax_label"))
            if k in ("legal_name", "phone", "email", "website", "tax_id"):
                data[k] = data[k] or None
    if "country" in data:
        data["country"] = (data["country"] or "").upper()[:2] or None
    if data.get("locale") is not None and data["locale"] not in presets.LOCALES:
        raise HTTPException(422, "Pick a number format from the list.")
    if data.get("date_format") is not None and data["date_format"] not in presets.DATE_FORMATS:
        raise HTTPException(422, "Pick a date format from the list.")
    if data.get("default_costing") is not None and data["default_costing"] not in COSTING:
        raise HTTPException(422, "Costing must be fifo or average.")
    if data.get("expiry_warning_days") is not None and not 0 <= data["expiry_warning_days"] <= 3650:
        raise HTTPException(422, "Expiry warning must be 0 to 3650 days.")
    if "gs1_company_prefix" in data:
        v = (data["gs1_company_prefix"] or "").strip()
        if v and not (v.isdigit() and 6 <= len(v) <= 12):
            raise HTTPException(422, "A GS1 company prefix is 6 to 12 digits.")
        data["gs1_company_prefix"] = v or None
    if data.get("brand_color") is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", data["brand_color"]):
        raise HTTPException(422, "The brand colour must look like #0b6e8a.")
    if "logo_data" in data:
        v = data["logo_data"] or ""
        if v:
            m = re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)", v)
            if not m:
                raise HTTPException(422, "The logo must be a PNG or JPEG image.")
            if len(base64.b64decode(m.group(2))) > 300_000:
                raise HTTPException(422, "The logo is too big. Use an image under 300 KB.")
        data["logo_data"] = v or None
    for k in list(data):
        if data[k] is None and k in ("prices_include_tax", "locale", "date_format", "default_costing",
                                     "expiry_warning_days", "brand_color", "payment_terms_days",
                                     "match_qty_tolerance_pct", "match_price_tolerance_pct"):
            del data[k]
    changes = audit.diff(s, data)
    if "logo_data" in changes:
        changes["logo_data"] = ["…", "changed"]
    if changes:
        audit.record(db, me, "update", "settings", 1, f"Changed settings: {', '.join(changes)}", changes, request)
    db.commit()
    return settings_out(s, db)


# ---------------------------------------------------------------- currencies


def currency_out(c: Currency, base: str) -> dict:
    return {"code": c.code, "name": c.name, "decimals": c.decimals, "rate": num(c.rate), "is_active": c.is_active,
            "is_base": c.code == base, "updated_at": iso(c.updated_at)}


@router.get("/currencies")
def list_currencies(db: Session = Depends(get_db), _=Depends(require_user)):
    base = app_settings(db).currency
    return [currency_out(c, base) for c in db.scalars(select(Currency).order_by(Currency.code))]


class CurrencyIn(BaseModel):
    code: str | None = None
    rate: Decimal | None = Field(default=None, gt=0)
    is_active: bool | None = None


@router.post("/currencies")
def add_currency(body: CurrencyIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    code = (body.code or "").upper()
    if code not in presets.CURRENCIES:
        raise HTTPException(422, "Pick a currency from the list.")
    if db.get(Currency, code):
        raise HTTPException(409, f"{code} is already set up.")
    if not body.rate:
        raise HTTPException(422, f"Enter how much one {code} is worth in {app_settings(db).currency}.")
    c = Currency(code=code, name=presets.CURRENCIES[code][0], decimals=presets.CURRENCIES[code][1], rate=body.rate)
    db.add(c)
    audit.record(db, me, "create", "currency", code, f"Added currency {code} at {body.rate}", request=request)
    db.commit()
    return currency_out(c, app_settings(db).currency)


@router.patch("/currencies/{code}")
def update_currency(code: str, body: CurrencyIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    c = db.get(Currency, code.upper())
    if c is None:
        raise HTTPException(404, "That currency isn't set up.")
    base = app_settings(db).currency
    if c.code == base and (body.rate not in (None, 1) or body.is_active is False):
        raise HTTPException(422, "The base currency always has rate 1 and stays on.")
    data = {k: v for k, v in body.model_dump(exclude_unset=True, exclude={"code"}).items() if v is not None}
    changes = audit.diff(c, data)
    if changes:
        audit.record(db, me, "update", "currency", c.code, f"Changed currency {c.code}: {', '.join(changes)}", changes, request)
    db.commit()
    return currency_out(c, base)


class BaseCurrencyIn(BaseModel):
    code: str


@router.post("/currencies/base")
def change_base(body: BaseCurrencyIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    """Only before any stock has been booked, since all costs are kept in the base currency."""
    if db.scalar(select(func.count(StockMove.id))):
        raise HTTPException(409, "Stock has already been booked in the base currency, so it can't change now.")
    code = body.code.upper()
    if code not in presets.CURRENCIES:
        raise HTTPException(422, "Pick a currency from the list.")
    s = app_settings(db)
    old = s.currency
    s.currency = code
    for c in db.scalars(select(Currency)):
        db.delete(c)
    db.flush()
    db.add(Currency(code=code, name=presets.CURRENCIES[code][0], decimals=presets.CURRENCIES[code][1], rate=1))
    audit.record(db, me, "update", "settings", 1, f"Changed base currency from {old} to {code}", request=request)
    db.commit()
    return settings_out(s, db)


# ---------------------------------------------------------------- taxes


def tax_out(t: Tax) -> dict:
    return {"id": t.id, "name": t.name, "rate": num(t.rate), "kind": t.kind, "applies_to": t.applies_to,
            "is_default_sales": t.is_default_sales, "is_default_purchases": t.is_default_purchases,
            "note": t.note, "is_active": t.is_active}


@router.get("/taxes")
def list_taxes(db: Session = Depends(get_db), _=Depends(require_user)):
    return [tax_out(t) for t in db.scalars(select(Tax).order_by(Tax.is_active.desc(), Tax.rate.desc(), Tax.name))]


class TaxIn(BaseModel):
    name: str | None = None
    rate: Decimal | None = Field(default=None, ge=0, lt=100)
    kind: str | None = None
    applies_to: str | None = None
    is_default_sales: bool | None = None
    is_default_purchases: bool | None = None
    note: str | None = None
    is_active: bool | None = None


def _clean_tax(db: Session, body: TaxIn, t: Tax | None) -> dict:
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "note"}
    if "name" in data:
        data["name"] = clean_text(data["name"], 60, "Name", True)
    if "kind" in data and data["kind"] not in TAX_KINDS:
        raise HTTPException(422, "Pick the kind of tax.")
    if "applies_to" in data and data["applies_to"] not in ("sales", "purchases", "both"):
        raise HTTPException(422, "Pick where the tax applies.")
    if "note" in data:
        data["note"] = clean_text(data["note"], 200, "Note") or None
    kind = data.get("kind", t.kind if t else "standard")
    if kind not in ("standard", "reduced"):
        data["rate"] = Decimal(0)
    for flag, col in (("is_default_sales", Tax.is_default_sales), ("is_default_purchases", Tax.is_default_purchases)):
        if data.get(flag):
            for other in db.scalars(select(Tax).where(col)):
                setattr(other, flag, False)
    return data


@router.post("/taxes")
def add_tax(body: TaxIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    if not body.name:
        raise HTTPException(422, "Name is required.")
    t = Tax(**_clean_tax(db, body, None))
    db.add(t)
    db.flush()
    audit.record(db, me, "create", "tax", t.id, f"Added tax {t.name}", request=request)
    db.commit()
    return tax_out(t)


@router.patch("/taxes/{tid}")
def update_tax(tid: int, body: TaxIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    t = db.get(Tax, tid)
    if t is None:
        raise HTTPException(404, "That tax doesn't exist.")
    changes = audit.diff(t, _clean_tax(db, body, t))
    if changes:
        audit.record(db, me, "update", "tax", t.id, f"Changed tax {t.name}: {', '.join(changes)}", changes, request)
    db.commit()
    return tax_out(t)


# ---------------------------------------------------------------- numbering

SERIES_LABEL = {"PO": "Purchase orders", "SO": "Sales orders", "INV": "Invoices", "CN": "Credit notes",
                "BILL": "Supplier bills", "PAY": "Payments", "SHIP": "Shipments", "RMA": "Returns",
                "CNT": "Stock counts", "WAVE": "Pick waves", "LC": "Landed costs", "PART": "Partner codes"}


def series_out(s: DocSeries) -> dict:
    return {"doc_type": s.doc_type, "label": SERIES_LABEL.get(s.doc_type, s.doc_type), "prefix": s.prefix,
            "padding": s.padding, "next_number": s.next_number, "yearly_reset": s.yearly_reset,
            "example": preview_number(s)}


@router.get("/doc-series")
def list_series(db: Session = Depends(get_db), _=Depends(admin)):
    return [series_out(s) for s in db.scalars(select(DocSeries).order_by(DocSeries.doc_type))]


class SeriesIn(BaseModel):
    prefix: str | None = None
    padding: int | None = Field(default=None, ge=1, le=10)
    next_number: int | None = Field(default=None, ge=1)
    yearly_reset: bool | None = None


@router.patch("/doc-series/{doc_type}")
def update_series(doc_type: str, body: SeriesIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    s = db.scalar(select(DocSeries).where(DocSeries.doc_type == doc_type).with_for_update())
    if s is None:
        raise HTTPException(404, "No such numbering.")
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "prefix" in data:
        p = data["prefix"].strip()
        if len(p) > 30 or not re.fullmatch(r"[A-Za-z0-9/_.{}-]*", p):
            raise HTTPException(422, "A prefix can use letters, numbers, / _ . - and {YYYY} or {YY}.")
        data["prefix"] = p
    if "next_number" in data and data["next_number"] < s.next_number:
        raise HTTPException(422, f"Numbers can only move forward (the next one is {s.next_number}), so none is used twice.")
    changes = audit.diff(s, data)
    if changes:
        audit.record(db, me, "update", "numbering", doc_type, f"Changed {SERIES_LABEL.get(doc_type, doc_type)} numbering", changes, request)
    db.commit()
    return series_out(s)


# ---------------------------------------------------------------- carriers


def carrier_out(c: Carrier) -> dict:
    return {"id": c.id, "name": c.name, "tracking_url": c.tracking_url, "is_active": c.is_active}


@router.get("/carriers")
def list_carriers(db: Session = Depends(get_db), _=Depends(require_user)):
    return [carrier_out(c) for c in db.scalars(select(Carrier).order_by(Carrier.is_active.desc(), Carrier.name))]


class CarrierIn(BaseModel):
    name: str | None = None
    tracking_url: str | None = None
    is_active: bool | None = None


def _clean_carrier(body: CarrierIn) -> dict:
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "tracking_url"}
    if "name" in data:
        data["name"] = clean_text(data["name"], 80, "Name", True)
    if "tracking_url" in data:
        u = (data["tracking_url"] or "").strip()
        if u and (not u.startswith(("https://", "http://")) or "{tracking}" not in u):
            raise HTTPException(422, "A tracking link starts with https:// and has {tracking} where the number goes.")
        data["tracking_url"] = u or None
    return data


@router.post("/carriers")
def add_carrier(body: CarrierIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    if not body.name:
        raise HTTPException(422, "Name is required.")
    data = _clean_carrier(body)
    if db.scalar(select(Carrier).where(func.lower(Carrier.name) == data["name"].lower())):
        raise HTTPException(409, "That carrier already exists.")
    c = Carrier(**data)
    db.add(c)
    db.flush()
    audit.record(db, me, "create", "carrier", c.id, f"Added carrier {c.name}", request=request)
    db.commit()
    return carrier_out(c)


@router.patch("/carriers/{cid}")
def update_carrier(cid: int, body: CarrierIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    c = db.get(Carrier, cid)
    if c is None:
        raise HTTPException(404, "That carrier doesn't exist.")
    changes = audit.diff(c, _clean_carrier(body))
    if changes:
        audit.record(db, me, "update", "carrier", c.id, f"Changed carrier {c.name}", changes, request)
    db.commit()
    return carrier_out(c)
