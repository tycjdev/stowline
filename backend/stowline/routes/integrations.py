"""CSV import, API keys and webhooks."""

import csv
import io
import secrets
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from stowline import audit, events, gs1
from stowline.auth import can, check_warehouse, need
from stowline.db import get_db
from stowline.models import (
    ROLES, ApiKey, Category, Location, Partner, Product, Uom, User, Warehouse, Webhook, WebhookDelivery,
)
from stowline.money import next_doc_number
from stowline.routes.common import app_settings, iso
from stowline.security import hash_password, hash_token
from stowline.stock import StockError, create_operation, lock_products, lot_for, post_move, virtual_location

router = APIRouter(prefix="/api", tags=["import and integrations"])

# ---------------------------------------------------------------- CSV import

TEMPLATES = {
    "products": ["sku", "name", "category", "unit", "gtin", "barcode", "tracking", "track_expiry", "shelf_life_days",
                 "costing_method", "standard_cost", "sale_price", "reorder_point", "reorder_qty", "weight_kg", "hs_code",
                 "country_of_origin", "description"],
    "partners": ["code", "name", "customer", "supplier", "tax_id", "contact_name", "email", "phone", "billing_address",
                 "shipping_address", "country", "currency", "payment_terms_days", "notes"],
    "locations": ["warehouse", "code", "name", "role", "zone", "barcode", "pick_sequence"],
    "opening_stock": ["sku", "warehouse", "location", "qty", "unit_cost", "lot", "expiry_date"],
}
EXAMPLES = {
    "products": ["BOLT-M8", "Hex bolt M8 x 40, zinc", "Hardware", "H87", "", "", "none", "no", "", "fifo", "2.50", "4.00", "500", "2000", "0.02", "7318", "CN", ""],
    "partners": ["", "Acme Supplies Ltd", "no", "yes", "", "Jo Lee", "orders@example.com", "", "1 Main St", "", "GB", "GBP", "30", ""],
    "locations": ["MAIN", "A-01-01-1", "", "storage", "A", "", "10"],
    "opening_stock": ["BOLT-M8", "MAIN", "A-01-01-1", "1200", "2.40", "", ""],
}
PERMS = {"products": "catalog.edit", "partners": "partners.edit", "locations": "places.edit", "opening_stock": "stock.adjust"}


@router.get("/import/{kind}/template.csv")
def template(kind: str, _=Depends(need("import"))):
    if kind not in TEMPLATES:
        raise HTTPException(404, "No such import.")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(TEMPLATES[kind])
    w.writerow(EXAMPLES[kind])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="stowline-{kind}-template.csv"'})


class ImportIn(BaseModel):
    csv: str = Field(max_length=5_000_000)
    dry_run: bool = True


def _yes(v: str) -> bool:
    return (v or "").strip().lower() in ("yes", "y", "true", "1", "x")


def _int(v: str, what: str) -> int:
    if not v.isdigit() or len(v) > 9:
        raise ValueError(f"{what} “{v}” is not a whole number")
    return int(v)


def _dec(v: str, what: str):
    v = (v or "").strip().replace(",", "")
    if not v:
        return None
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise ValueError(f"{what} “{v}” is not a number")
    if not d.is_finite():
        raise ValueError(f"{what} “{v}” is not a number")
    if d < 0:
        raise ValueError(f"{what} can't be negative")
    return d


@router.post("/import/{kind}")
def run_import(kind: str, body: ImportIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("import"))):
    """Check (dry_run) or load a CSV. Rows are all-or-nothing: if any row has a problem, nothing is saved."""
    if kind not in TEMPLATES:
        raise HTTPException(404, "No such import.")
    if not can(me, PERMS[kind]):
        raise HTTPException(403, "Your role can't import this.")
    text = body.csv.lstrip("\ufeff")
    try:
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames or not {"sku", "name", "code", "warehouse"} & {f.strip().lower() for f in reader.fieldnames}:
        raise HTTPException(422, "The first row must hold the column names. Download the template to see them.")
    rows = [{(k or "").strip().lower(): (v if isinstance(v, str) else "").strip() for k, v in r.items()} for r in reader]
    if len(rows) > 20000:
        raise HTTPException(422, "Import at most 20,000 rows at a time.")
    errors, created, updated = [], 0, 0
    handler = {"products": _import_product, "partners": _import_partner, "locations": _import_location,
               "opening_stock": None}[kind]
    op = None
    if kind == "opening_stock":
        lock_products(db, db.scalars(select(Product.id).where(Product.sku.in_({r.get("sku", "").upper() for r in rows}))).all())
    for n, r in enumerate(rows, start=2):
        if not any(r.values()):
            continue
        try:
            with db.begin_nested():
                if kind == "opening_stock":
                    if op is None:
                        op = create_operation(db, "adjustment", me, None, reason="found", note="Opening stock (CSV import)")
                    _import_stock(db, r, op, me)
                    created += 1
                else:
                    is_new = handler(db, r)
                    created += is_new
                    updated += not is_new
        except (ValueError, StockError) as e:
            errors.append({"row": n, "error": str(e)})
        except HTTPException as e:
            errors.append({"row": n, "error": str(e.detail)})
        except IntegrityError:
            errors.append({"row": n, "error": "a code, barcode or GTIN in this row is already used by something else"})
        except DataError:
            errors.append({"row": n, "error": "a value is too long, too big or not allowed"})
        if len(errors) >= 50:
            break
    if errors or body.dry_run:
        db.rollback()
        return {"ok": not errors, "dry_run": body.dry_run, "created": created, "updated": updated, "errors": errors}
    audit.record(db, me, "create", "import", None, f"Imported {kind.replace('_', ' ')}: {created} new, {updated} updated", request=request)
    db.commit()
    return {"ok": True, "dry_run": False, "created": created, "updated": updated, "errors": []}


def _import_product(db: Session, r: dict) -> bool:
    sku = r.get("sku", "").upper()
    if not sku or not r.get("name"):
        raise ValueError("sku and name are required")
    uom = db.scalar(select(Uom).where((Uom.code == r.get("unit", "H87").upper()) | (Uom.symbol == r.get("unit", ""))))
    if uom is None:
        raise ValueError(f"unknown unit “{r.get('unit')}” (use a code such as H87, KGM, LTR, MTR)")
    p = db.scalar(select(Product).where(Product.sku == sku))
    new = p is None
    if new:
        p = Product(sku=sku, uom_id=uom.id, costing_method=r.get("costing_method") or app_settings(db).default_costing)
        db.add(p)
    elif p.uom_id != uom.id:
        raise ValueError(f"{sku} already exists with another unit")
    p.name = r["name"][:200]
    p.description = r.get("description", "")[:5000]
    if r.get("category"):
        cat = db.scalar(select(Category).where(Category.name == r["category"][:80]))
        if cat is None:
            cat = Category(name=r["category"][:80])
            db.add(cat)
            db.flush()
        p.category_id = cat.id
    if r.get("gtin"):
        if not gs1.valid_gtin(r["gtin"]):
            raise ValueError(f"GTIN {r['gtin']} has a wrong check digit")
        p.gtin = gs1.normalize_gtin(r["gtin"])
    p.barcode = r.get("barcode") or p.barcode
    tracking = (r.get("tracking") or "none").lower()
    if tracking not in ("none", "lot", "serial"):
        raise ValueError("tracking is none, lot or serial")
    if new:
        p.tracking = tracking
    p.track_expiry = _yes(r.get("track_expiry", ""))
    p.shelf_life_days = _int(r["shelf_life_days"], "shelf_life_days") if r.get("shelf_life_days") else None
    if (r.get("costing_method") or p.costing_method) not in ("fifo", "average"):
        raise ValueError("costing_method is fifo or average")
    for k in ("standard_cost", "sale_price", "reorder_point", "reorder_qty", "weight_kg"):
        if r.get(k):
            setattr(p, k, _dec(r[k], k))
    p.hs_code = r.get("hs_code") or p.hs_code
    p.country_of_origin = (r.get("country_of_origin") or "")[:2].upper() or p.country_of_origin
    db.flush()
    return new


def _import_partner(db: Session, r: dict) -> bool:
    if not r.get("name"):
        raise ValueError("name is required")
    p = db.scalar(select(Partner).where(Partner.code == r["code"].upper())) if r.get("code") else None
    new = p is None
    if new:
        p = Partner(code=r.get("code", "").upper() or next_doc_number(db, "PART"), name=r["name"])
        db.add(p)
    p.name = r["name"][:200]
    p.is_customer, p.is_supplier = _yes(r.get("customer", "")), _yes(r.get("supplier", ""))
    if not p.is_customer and not p.is_supplier:
        raise ValueError("mark the partner as customer, supplier or both (yes/no)")
    for k, n in (("tax_id", 40), ("contact_name", 120), ("email", 254), ("phone", 60), ("billing_address", 1000),
                 ("shipping_address", 1000), ("notes", 4000)):
        if r.get(k):
            setattr(p, k, r[k][:n])
    p.country = (r.get("country") or "")[:2].upper() or p.country
    if r.get("currency"):
        from stowline.models import Currency
        if not db.get(Currency, r["currency"].upper()):
            raise ValueError(f"currency {r['currency']} isn't set up in Settings")
        p.currency = r["currency"].upper()
    if r.get("payment_terms_days"):
        p.payment_terms_days = _int(r["payment_terms_days"], "payment_terms_days")
    db.flush()
    return new


def _import_location(db: Session, r: dict) -> bool:
    w = db.scalar(select(Warehouse).where(Warehouse.code == r.get("warehouse", "").upper()))
    if w is None:
        raise ValueError(f"no warehouse with code “{r.get('warehouse')}”")
    code = r.get("code", "").upper()
    if not code:
        raise ValueError("code is required")
    role = r.get("role") or "storage"
    if role not in ("receiving", "storage", "picking", "packing", "shipping", "quarantine"):
        raise ValueError("role is receiving, storage, picking, packing, shipping or quarantine")
    loc = db.scalar(select(Location).where(Location.warehouse_id == w.id, Location.code == code))
    new = loc is None
    if new:
        loc = Location(warehouse_id=w.id, code=code, usage="internal", barcode=r.get("barcode") or f"{w.code}-{code}")
        db.add(loc)
    loc.name, loc.role, loc.zone = r.get("name", "")[:120], role, (r.get("zone") or "").upper() or None
    if r.get("pick_sequence"):
        loc.pick_sequence = _int(r["pick_sequence"], "pick_sequence")
    db.flush()
    return new


def _import_stock(db: Session, r: dict, op, me: User) -> None:
    p = db.scalar(select(Product).where(Product.sku == r.get("sku", "").upper()))
    if p is None:
        raise ValueError(f"no product with SKU “{r.get('sku')}”")
    w = db.scalar(select(Warehouse).where(Warehouse.code == r.get("warehouse", "").upper()))
    loc = db.scalar(select(Location).where(Location.warehouse_id == (w.id if w else 0), Location.code == r.get("location", "").upper()))
    if loc is None:
        raise ValueError(f"no location {r.get('warehouse')}/{r.get('location')}")
    check_warehouse(me, w.id)
    qty = _dec(r.get("qty"), "qty")
    if not qty:
        raise ValueError("qty is required")
    try:
        exp = date.fromisoformat(r["expiry_date"]) if r.get("expiry_date") else None
    except ValueError:
        raise ValueError(f"expiry_date “{r['expiry_date']}” should look like 2027-03-31")
    adj = virtual_location(db, "adjustment")
    if p.tracking == "serial":
        raise ValueError("load serialised products by receiving them, one serial number per item")
    lot = lot_for(db, p, r.get("lot") or None, expiry=exp)
    post_move(db, op, p, qty, adj, loc, lot=lot, unit_cost=_dec(r.get("unit_cost"), "unit_cost"), user=me, note="Opening stock")


# ---------------------------------------------------------------- API keys


def key_out(k: ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "role": k.role, "created_at": iso(k.created_at),
            "last_used_at": iso(k.last_used_at), "revoked_at": iso(k.revoked_at)}


@router.get("/api-keys")
def list_keys(db: Session = Depends(get_db), _=Depends(need("integrations"))):
    return [key_out(k) for k in db.scalars(select(ApiKey).order_by(ApiKey.id.desc()))]


class KeyIn(BaseModel):
    name: str
    role: str = "viewer"


@router.post("/api-keys")
def create_key(body: KeyIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    """The key is shown once. It acts as its own user with the role you pick."""
    if body.role not in ROLES:
        raise HTTPException(422, "Pick a role for the key.")
    name = (body.name or "").strip()[:80]
    if not name:
        raise HTTPException(422, "Give the key a name, such as the system that will use it.")
    prefix = secrets.token_hex(4)
    secret = f"sl_{prefix}_{secrets.token_urlsafe(32)}"
    u = User(email=f"api-{prefix}@keys.stowline.invalid", name=f"API: {name}", role=body.role,
             password_hash=hash_password(secrets.token_urlsafe(32)), is_api=True)
    db.add(u)
    db.flush()
    k = ApiKey(name=name, prefix=prefix, key_hash=hash_token(secret), role=body.role, user_id=u.id, created_by_id=me.id)
    db.add(k)
    db.flush()
    audit.record(db, me, "create", "api_key", k.id, f"Created API key {name} ({body.role})", request=request)
    db.commit()
    return {**key_out(k), "key": secret}


@router.delete("/api-keys/{kid}")
def revoke_key(kid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    k = db.get(ApiKey, kid)
    if k is None or k.revoked_at:
        raise HTTPException(404, "That key doesn't exist or is already revoked.")
    k.revoked_at = datetime.now(UTC)
    db.get(User, k.user_id).is_active = False
    audit.record(db, me, "delete", "api_key", k.id, f"Revoked API key {k.name}", request=request)
    db.commit()
    return key_out(k)


# ---------------------------------------------------------------- webhooks


def hook_out(h: Webhook, db: Session) -> dict:
    recent = db.scalars(select(WebhookDelivery).where(WebhookDelivery.webhook_id == h.id).order_by(WebhookDelivery.id.desc()).limit(20))
    return {"id": h.id, "url": h.url, "events": h.events, "is_active": h.is_active, "created_at": iso(h.created_at),
            "deliveries": [{"id": d.id, "event": d.event, "status": d.status, "attempts": d.attempts,
                            "last_status_code": d.last_status_code, "last_error": d.last_error,
                            "created_at": iso(d.created_at), "sent_at": iso(d.sent_at)} for d in recent]}


@router.get("/webhooks")
def list_hooks(db: Session = Depends(get_db), _=Depends(need("integrations"))):
    return {"events": events.EVENTS, "items": [hook_out(h, db) for h in db.scalars(select(Webhook).order_by(Webhook.id))]}


class HookIn(BaseModel):
    url: str | None = None
    events: list[str] | None = None
    is_active: bool | None = None


def _check_url(u: str) -> str:
    u = (u or "").strip()
    if not u.startswith(("https://", "http://")) or len(u) > 500 or " " in u:
        raise HTTPException(422, "The address must start with https:// (or http:// for testing).")
    return u


@router.post("/webhooks")
def create_hook(body: HookIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    evs = [e for e in (body.events or []) if e in events.EVENTS]
    h = Webhook(url=_check_url(body.url), events=evs, secret=secrets.token_hex(24))
    db.add(h)
    db.flush()
    audit.record(db, me, "create", "webhook", h.id, f"Added webhook to {h.url}", request=request)
    db.commit()
    return {**hook_out(h, db), "secret": h.secret}


@router.patch("/webhooks/{hid}")
def update_hook(hid: int, body: HookIn, request: Request, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    h = db.get(Webhook, hid)
    if h is None:
        raise HTTPException(404, "That webhook doesn't exist.")
    if body.url is not None:
        h.url = _check_url(body.url)
    if body.events is not None:
        h.events = [e for e in body.events if e in events.EVENTS]
    if body.is_active is not None:
        h.is_active = body.is_active
    audit.record(db, me, "update", "webhook", h.id, f"Changed webhook {h.url}", request=request)
    db.commit()
    return hook_out(h, db)


@router.delete("/webhooks/{hid}")
def delete_hook(hid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    h = db.get(Webhook, hid)
    if h is None:
        raise HTTPException(404, "That webhook doesn't exist.")
    audit.record(db, me, "delete", "webhook", h.id, f"Removed webhook {h.url}", request=request)
    db.delete(h)
    db.commit()
    return {"ok": True}


@router.post("/webhooks/{hid}/test")
def test_hook(hid: int, db: Session = Depends(get_db), me: User = Depends(need("integrations"))):
    h = db.get(Webhook, hid)
    if h is None:
        raise HTTPException(404, "That webhook doesn't exist.")
    db.add(WebhookDelivery(webhook_id=h.id, event="ping", payload={"event": "ping", "created_at": datetime.now(UTC).isoformat(),
                                                                  "data": {"message": "Test from Stowline"}}))
    db.commit()
    events.deliver_due()
    db.expire_all()
    return hook_out(h, db)


@router.post("/webhooks/{hid}/deliveries/{did}/resend")
def resend(hid: int, did: int, db: Session = Depends(get_db), _=Depends(need("integrations"))):
    """Queue a delivery again, for example after the other system was down for a day."""
    d = db.get(WebhookDelivery, did)
    if d is None or d.webhook_id != hid:
        raise HTTPException(404, "That delivery doesn't exist.")
    d.status, d.attempts, d.next_attempt_at = "pending", 0, datetime.now(UTC)
    db.commit()
    return hook_out(db.get(Webhook, hid), db)
