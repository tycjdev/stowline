"""Products, packagings, categories, units of measure and reorder rules."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stowline import audit, gs1
from stowline.auth import can, need, require_user
from stowline.db import get_db
from stowline.models import (
    COSTING, TRACKING, Category, CostLayer, Location, Packaging, Product, ReorderRule, StockMove, StockQuant,
    Uom, User, Warehouse,
)
from stowline.routes.common import app_settings, clean_code, clean_text, iso, num
from stowline.stock import stock_value

router = APIRouter(prefix="/api", tags=["catalogue"])
edit = need("catalog.edit")


def uom_out(u: Uom) -> dict:
    return {"id": u.id, "code": u.code, "name": u.name, "symbol": u.symbol, "kind": u.kind, "decimals": u.decimals}


@router.get("/uoms")
def list_uoms(db: Session = Depends(get_db), _=Depends(require_user)):
    return [uom_out(u) for u in db.scalars(select(Uom).order_by(Uom.kind, Uom.name))]


# ---------------------------------------------------------------- categories


@router.get("/categories")
def list_categories(db: Session = Depends(get_db), _=Depends(require_user)):
    counts = dict(db.execute(select(Product.category_id, func.count()).where(Product.is_active).group_by(Product.category_id)).all())
    return [{"id": c.id, "name": c.name, "parent_id": c.parent_id, "products": counts.get(c.id, 0)}
            for c in db.scalars(select(Category).order_by(Category.name))]


class CategoryIn(BaseModel):
    name: str
    parent_id: int | None = None


@router.post("/categories")
def create_category(body: CategoryIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    name = clean_text(body.name, 80, "Name", True)
    if db.scalar(select(Category).where(func.lower(Category.name) == name.lower())):
        raise HTTPException(409, "That category already exists.")
    c = Category(name=name, parent_id=body.parent_id)
    db.add(c)
    db.flush()
    audit.record(db, me, "create", "category", c.id, f"Added category {name}", request=request)
    db.commit()
    return {"id": c.id, "name": c.name, "parent_id": c.parent_id, "products": 0}


@router.patch("/categories/{cid}")
def rename_category(cid: int, body: CategoryIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    c = db.get(Category, cid) or _404("category")
    changes = audit.diff(c, {"name": clean_text(body.name, 80, "Name", True), "parent_id": body.parent_id})
    if changes:
        audit.record(db, me, "update", "category", c.id, f"Changed category {c.name}", changes, request)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "That category already exists.")
    return {"id": c.id, "name": c.name, "parent_id": c.parent_id}


@router.delete("/categories/{cid}")
def delete_category(cid: int, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    c = db.get(Category, cid) or _404("category")
    if db.scalar(select(func.count()).where(Product.category_id == cid)):
        raise HTTPException(409, "Move the products out of this category first.")
    audit.record(db, me, "delete", "category", c.id, f"Removed category {c.name}", request=request)
    db.delete(c)
    db.commit()
    return {"ok": True}


def _404(what: str):
    raise HTTPException(404, f"That {what} doesn't exist.")


# ---------------------------------------------------------------- products


def _totals(db: Session, ids: list[int] | None = None) -> dict[int, Decimal]:
    q = select(StockQuant.product_id, func.sum(StockQuant.qty)).group_by(StockQuant.product_id)
    if ids is not None:
        q = q.where(StockQuant.product_id.in_(ids))
    return {pid: qty for pid, qty in db.execute(q)}


def product_out(p: Product, user: User, on_hand: Decimal | None = None, value: Decimal | None = None) -> dict:
    costs = can(user, "costs.view")
    d = {
        "id": p.id, "sku": p.sku, "name": p.name, "description": p.description,
        "category_id": p.category_id, "category": p.category.name if p.category else None,
        "uom": uom_out(p.uom), "gtin": p.gtin, "barcode": p.barcode, "tracking": p.tracking,
        "track_expiry": p.track_expiry, "shelf_life_days": p.shelf_life_days, "costing_method": p.costing_method,
        "sale_price": num(p.sale_price), "reorder_point": num(p.reorder_point), "reorder_qty": num(p.reorder_qty),
        "weight_kg": num(p.weight_kg), "length_cm": num(p.length_cm), "width_cm": num(p.width_cm),
        "height_cm": num(p.height_cm), "hs_code": p.hs_code, "country_of_origin": p.country_of_origin,
        "is_active": p.is_active, "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
        "sales_tax_id": p.sales_tax_id, "purchase_tax_id": p.purchase_tax_id,
        "packagings": [{"id": k.id, "name": k.name, "qty": num(k.qty), "gtin": k.gtin} for k in p.packagings],
        "on_hand": num(on_hand or 0),
        "low": bool(p.reorder_point is not None and (on_hand or 0) <= p.reorder_point),
    }
    if costs:
        d.update(avg_cost=num(p.avg_cost), standard_cost=num(p.standard_cost), value=num(value))
    return d


@router.get("/products")
def list_products(q: str = "", category_id: int | None = None, status: str = "active", tracking: str = "",
                  low: bool = False, page: int = 1, per_page: int = 50, db: Session = Depends(get_db),
                  user: User = Depends(require_user)):
    per_page = max(1, min(per_page, 500))
    stmt = select(Product)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Product.sku.ilike(like), Product.name.ilike(like), Product.gtin.ilike(like),
                              Product.barcode.ilike(like)))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if status == "active":
        stmt = stmt.where(Product.is_active)
    elif status == "archived":
        stmt = stmt.where(~Product.is_active)
    if tracking in TRACKING:
        stmt = stmt.where(Product.tracking == tracking)
    if low:
        onhand = (select(func.coalesce(func.sum(StockQuant.qty), 0)).where(StockQuant.product_id == Product.id)
                  .correlate(Product).scalar_subquery())
        stmt = stmt.where(Product.reorder_point.is_not(None), onhand <= Product.reorder_point)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    items = list(db.scalars(stmt.order_by(Product.sku).offset((max(page, 1) - 1) * per_page).limit(per_page)))
    totals = _totals(db, [p.id for p in items])
    values = {}
    if can(user, "costs.view") and items:
        fifo = dict(db.execute(select(CostLayer.product_id, func.sum(CostLayer.remaining_qty * CostLayer.unit_cost))
                               .where(CostLayer.product_id.in_([p.id for p in items])).group_by(CostLayer.product_id)).all())
        for p in items:
            values[p.id] = (fifo.get(p.id) or 0) if p.costing_method == "fifo" else (totals.get(p.id) or 0) * p.avg_cost
    return {"total": total, "page": page, "per_page": per_page,
            "items": [product_out(p, user, totals.get(p.id), values.get(p.id)) for p in items]}


class PackagingIn(BaseModel):
    id: int | None = None
    name: str
    qty: Decimal = Field(gt=0)
    gtin: str | None = None


class RuleIn(BaseModel):
    warehouse_id: int
    min_qty: Decimal = Field(ge=0)
    max_qty: Decimal = Field(ge=0)


class ProductIn(BaseModel):
    sku: str | None = None
    name: str | None = None
    description: str | None = None
    category_id: int | None = None
    uom_id: int | None = None
    gtin: str | None = None
    barcode: str | None = None
    tracking: str | None = None
    track_expiry: bool | None = None
    shelf_life_days: int | None = None
    costing_method: str | None = None
    standard_cost: Decimal | None = None
    sale_price: Decimal | None = None
    reorder_point: Decimal | None = None
    reorder_qty: Decimal | None = None
    weight_kg: Decimal | None = None
    length_cm: Decimal | None = None
    width_cm: Decimal | None = None
    height_cm: Decimal | None = None
    hs_code: str | None = None
    country_of_origin: str | None = None
    is_active: bool | None = None
    sales_tax_id: int | None = None
    purchase_tax_id: int | None = None
    packagings: list[PackagingIn] | None = None
    reorder_rules: list[RuleIn] | None = None


NULLABLE = {"category_id", "gtin", "barcode", "shelf_life_days", "standard_cost", "sale_price", "reorder_point",
            "reorder_qty", "weight_kg", "length_cm", "width_cm", "height_cm", "hs_code", "country_of_origin",
            "sales_tax_id", "purchase_tax_id"}


def _gtin(v: str | None, what: str) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    if not gs1.valid_gtin(v):
        raise HTTPException(422, f"{what} {v} is not a valid GTIN (8, 12, 13 or 14 digits with a correct check digit).")
    return gs1.normalize_gtin(v)


def _clean_product(db: Session, body: ProductIn, p: Product | None) -> dict:
    data = body.model_dump(exclude_unset=True, exclude={"packagings", "reorder_rules"})
    if "sku" in data:
        data["sku"] = clean_code(data["sku"], 40, "SKU")
    if "name" in data:
        data["name"] = clean_text(data["name"], 200, "Name", True)
    if "description" in data:
        data["description"] = clean_text(data["description"], 5000, "Description")
    if "gtin" in data:
        data["gtin"] = _gtin(data["gtin"], "GTIN")
    if "barcode" in data:
        data["barcode"] = clean_text(data["barcode"], 64, "Barcode") or None
    if "hs_code" in data:
        data["hs_code"] = clean_text(data["hs_code"], 12, "HS code") or None
    if "country_of_origin" in data:
        v = clean_text(data["country_of_origin"], 2, "Country of origin").upper()
        data["country_of_origin"] = v or None
    if data.get("tracking") is not None and data["tracking"] not in TRACKING:
        raise HTTPException(422, "Tracking must be none, lot or serial.")
    if data.get("costing_method") is not None and data["costing_method"] not in COSTING:
        raise HTTPException(422, "Costing must be fifo or average.")
    if data.get("category_id") and not db.get(Category, data["category_id"]):
        raise HTTPException(422, "Pick a category from the list.")
    from stowline.models import Tax
    for k in ("sales_tax_id", "purchase_tax_id"):
        if data.get(k) and not db.get(Tax, data[k]):
            raise HTTPException(422, "Pick a tax from the list.")
        if k in data and not data[k]:
            data[k] = None
    if data.get("uom_id") is not None and not db.get(Uom, data["uom_id"]):
        raise HTTPException(422, "Pick a unit from the list.")
    for k in ("standard_cost", "sale_price", "reorder_point", "reorder_qty", "weight_kg", "length_cm",
              "width_cm", "height_cm"):
        if data.get(k) is not None and data[k] < 0:
            raise HTTPException(422, f"{k.replace('_', ' ').capitalize()} can't be negative.")
    if data.get("shelf_life_days") is not None and data["shelf_life_days"] <= 0:
        data["shelf_life_days"] = None
    for k in list(data):
        if data[k] is None and k not in NULLABLE:
            del data[k]
    if p is not None:
        has_moves = db.scalar(select(func.count()).where(StockMove.product_id == p.id)) > 0
        if has_moves and "uom_id" in data and data["uom_id"] != p.uom_id:
            raise HTTPException(409, "This product already has stock history, so its unit can't change.")
        if has_moves and "tracking" in data and data["tracking"] != p.tracking:
            raise HTTPException(409, "This product already has stock history, so its tracking can't change.")
    return data


def _sync_children(db: Session, p: Product, body: ProductIn, changes: dict) -> None:
    if body.packagings is not None:
        before = [(x.name, float(x.qty), x.gtin) for x in p.packagings]
        keep = {}
        for k in body.packagings:
            name = clean_text(k.name, 60, "Packaging name", True)
            gtin = _gtin(k.gtin, "Packaging GTIN")
            if gtin and gtin == p.gtin:
                raise HTTPException(422, "A packaging needs its own GTIN, different from the unit's.")
            pk = next((x for x in p.packagings if k.id and x.id == k.id), None)
            if pk is None:
                pk = Packaging(name=name, qty=k.qty, gtin=gtin)
                p.packagings.append(pk)
            else:
                pk.name, pk.qty, pk.gtin = name, k.qty, gtin
            keep[id(pk)] = pk
        for x in list(p.packagings):
            if id(x) not in keep:
                p.packagings.remove(x)
        after = [(x.name, float(x.qty), x.gtin) for x in p.packagings]
        if before != after:
            changes["packagings"] = [[f"{n} = {q:g}" for n, q, _ in before], [f"{n} = {q:g}" for n, q, _ in after]]
    if body.reorder_rules is not None:
        existing = {r.warehouse_id: r for r in db.scalars(select(ReorderRule).where(ReorderRule.product_id == p.id))}
        before = sorted((w, float(r.min_qty), float(r.max_qty)) for w, r in existing.items())
        seen = set()
        for r in body.reorder_rules:
            if r.max_qty < r.min_qty:
                raise HTTPException(422, "Each reorder rule's maximum must be at least its minimum.")
            if not db.get(Warehouse, r.warehouse_id):
                raise HTTPException(422, "Pick a warehouse for each reorder rule.")
            if r.warehouse_id in seen:
                raise HTTPException(422, "Use one reorder rule per warehouse.")
            seen.add(r.warehouse_id)
            row = existing.get(r.warehouse_id)
            if row:
                row.min_qty, row.max_qty = r.min_qty, r.max_qty
            else:
                db.add(ReorderRule(product_id=p.id, warehouse_id=r.warehouse_id, min_qty=r.min_qty, max_qty=r.max_qty))
        for wid, row in existing.items():
            if wid not in seen:
                db.delete(row)
        after = sorted((r.warehouse_id, float(r.min_qty), float(r.max_qty)) for r in body.reorder_rules)
        if before != after:
            changes["reorder_rules"] = [[f"wh {w}: {a:g}-{b:g}" for w, a, b in before], [f"wh {w}: {a:g}-{b:g}" for w, a, b in after]]


def _commit(db: Session):
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        msg = str(e.orig)
        if "sku" in msg:
            raise HTTPException(409, "Another product already uses that SKU.")
        if "gtin" in msg:
            raise HTTPException(409, "Another product or packaging already uses that GTIN.")
        if "barcode" in msg:
            raise HTTPException(409, "Another product already uses that barcode.")
        raise HTTPException(409, "That would duplicate an existing record.")


@router.post("/products")
def create_product(body: ProductIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    if not body.sku or not body.name or not body.uom_id:
        raise HTTPException(422, "SKU, name and unit are required.")
    data = _clean_product(db, body, None)
    data.setdefault("costing_method", app_settings(db).default_costing)
    p = Product(**data)
    db.add(p)
    db.flush()
    changes = {}
    _sync_children(db, p, body, changes)
    audit.record(db, me, "create", "product", p.id, f"Added product {p.sku} {p.name}", None, request)
    _commit(db)
    return get_product(p.id, db, me)


@router.get("/products/{pid}")
def get_product(pid: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    p = db.get(Product, pid) or _404("product")
    db.refresh(p)
    total = _totals(db, [p.id]).get(p.id, Decimal(0))
    d = product_out(p, user, total, stock_value(db, p, total) if can(user, "costs.view") else None)
    d["reorder_rules"] = [{"warehouse_id": r.warehouse_id, "warehouse": r.warehouse.code, "min_qty": num(r.min_qty),
                           "max_qty": num(r.max_qty)}
                          for r in db.scalars(select(ReorderRule).where(ReorderRule.product_id == p.id))]
    by_wh = db.execute(select(Warehouse.id, Warehouse.code, Warehouse.name, func.sum(StockQuant.qty),
                              func.sum(StockQuant.reserved_qty))
                       .join(Location, Location.warehouse_id == Warehouse.id)
                       .join(StockQuant, StockQuant.location_id == Location.id)
                       .where(StockQuant.product_id == p.id).group_by(Warehouse.id).order_by(Warehouse.code))
    d["by_warehouse"] = [{"warehouse_id": i, "code": c, "name": n, "qty": num(q), "reserved": num(r)} for i, c, n, q, r in by_wh]
    d["has_moves"] = db.scalar(select(func.count()).where(StockMove.product_id == p.id)) > 0
    return d


@router.patch("/products/{pid}")
def update_product(pid: int, body: ProductIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    p = db.get(Product, pid) or _404("product")
    data = _clean_product(db, body, p)
    if data.get("is_active") is False and _totals(db, [p.id]).get(p.id):
        raise HTTPException(409, "This product still has stock. Move or adjust it to zero before archiving.")
    changes = audit.diff(p, data)
    _sync_children(db, p, body, changes)
    if changes:
        audit.record(db, me, "update", "product", p.id, f"Changed product {p.sku}: {', '.join(changes)}", changes, request)
    _commit(db)
    return get_product(p.id, db, me)
