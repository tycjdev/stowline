"""Warehouses and their locations (bins)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from haulbook import audit, gs1
from haulbook.auth import need, require_user
from haulbook.db import get_db
from haulbook.models import LOCATION_ROLE, Location, StockMove, StockQuant, User, Warehouse
from haulbook.routes.common import clean_code, clean_text, num

router = APIRouter(prefix="/api", tags=["warehouses"])
edit = need("places.edit")

DEFAULT_LOCATIONS = [("RCV", "Receiving dock", "receiving"), ("STOCK", "General storage", "storage"),
                     ("PACK", "Packing area", "packing"), ("SHIP", "Shipping dock", "shipping"),
                     ("QC", "Quarantine / quality hold", "quarantine")]


def wh_out(w: Warehouse, stats: dict | None = None) -> dict:
    d = {"id": w.id, "code": w.code, "name": w.name, "address": w.address, "city": w.city, "country": w.country,
         "gln": w.gln, "is_active": w.is_active}
    if stats is not None:
        d.update(stats)
    return d


def loc_out(loc: Location, qty=None, skus=None) -> dict:
    return {"id": loc.id, "warehouse_id": loc.warehouse_id, "warehouse": loc.warehouse.code if loc.warehouse else None,
            "code": loc.code, "full_code": loc.full_code, "name": loc.name, "usage": loc.usage, "role": loc.role,
            "zone": loc.zone, "barcode": loc.barcode, "is_active": loc.is_active,
            "max_weight_kg": num(loc.max_weight_kg), "pick_sequence": loc.pick_sequence,
            "qty": num(qty) if qty is not None else None, "skus": skus}


@router.get("/warehouses")
def list_warehouses(include_inactive: bool = False, db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(Warehouse).order_by(Warehouse.code)
    if not include_inactive:
        stmt = stmt.where(Warehouse.is_active)
    locs = dict(db.execute(select(Location.warehouse_id, func.count()).where(Location.is_active).group_by(Location.warehouse_id)).all())
    stock = {w: (q, n) for w, q, n in db.execute(
        select(Location.warehouse_id, func.sum(StockQuant.qty), func.count(func.distinct(StockQuant.product_id)))
        .join(StockQuant, StockQuant.location_id == Location.id).group_by(Location.warehouse_id))}
    return [wh_out(w, {"locations": locs.get(w.id, 0), "units": num(stock.get(w.id, (0, 0))[0]),
                       "skus": stock.get(w.id, (0, 0))[1]}) for w in db.scalars(stmt)]


class WarehouseIn(BaseModel):
    code: str | None = None
    name: str | None = None
    address: str | None = None
    city: str | None = None
    country: str | None = None
    gln: str | None = None
    is_active: bool | None = None


def _clean_wh(body: WarehouseIn) -> dict:
    data = body.model_dump(exclude_unset=True)
    if "code" in data:
        data["code"] = clean_code(data["code"], 10, "Code")
    if "name" in data:
        data["name"] = clean_text(data["name"], 120, "Name", True)
    for k, n in (("address", 500), ("city", 80)):
        if k in data:
            data[k] = clean_text(data[k], n, k.capitalize())
    if "country" in data:
        data["country"] = clean_text(data["country"], 2, "Country").upper() or "PH"
    if "gln" in data:
        v = (data["gln"] or "").strip()
        if v and not (len(v) == 13 and gs1.valid_gtin(v)):
            raise HTTPException(422, "A GLN is 13 digits with a correct check digit.")
        data["gln"] = v or None
    if data.get("is_active") is None:
        data.pop("is_active", None)
    return data


@router.post("/warehouses")
def create_warehouse(body: WarehouseIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    if not body.code or not body.name:
        raise HTTPException(422, "Code and name are required.")
    data = _clean_wh(body)
    if db.scalar(select(Warehouse).where(Warehouse.code == data["code"])):
        raise HTTPException(409, "Another warehouse already uses that code.")
    w = Warehouse(**data)
    db.add(w)
    db.flush()
    for code, name, role in DEFAULT_LOCATIONS:
        db.add(Location(warehouse_id=w.id, code=code, name=name, usage="internal", role=role, barcode=f"{w.code}-{code}"))
    audit.record(db, me, "create", "warehouse", w.id, f"Added warehouse {w.code} {w.name}", request=request)
    db.commit()
    return wh_out(w)


@router.get("/warehouses/{wid}")
def get_warehouse(wid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    w = db.get(Warehouse, wid)
    if w is None:
        raise HTTPException(404, "That warehouse doesn't exist.")
    return wh_out(w)


@router.patch("/warehouses/{wid}")
def update_warehouse(wid: int, body: WarehouseIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    w = db.get(Warehouse, wid)
    if w is None:
        raise HTTPException(404, "That warehouse doesn't exist.")
    data = _clean_wh(body)
    if "code" in data and data["code"] != w.code:
        if db.scalar(select(func.count()).select_from(StockMove).join(Location, StockMove.to_location_id == Location.id)
                     .where(Location.warehouse_id == w.id)):
            raise HTTPException(409, "This warehouse has stock history, so its code can't change.")
    if data.get("is_active") is False and _wh_qty(db, w.id) > 0:
        raise HTTPException(409, "This warehouse still has stock. Move it out before closing the warehouse.")
    changes = audit.diff(w, data)
    if changes:
        audit.record(db, me, "update", "warehouse", w.id, f"Changed warehouse {w.code}: {', '.join(changes)}", changes, request)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Another warehouse already uses that code.")
    return wh_out(w)


def _wh_qty(db: Session, wid: int):
    return db.scalar(select(func.coalesce(func.sum(StockQuant.qty), 0)).join(Location).where(Location.warehouse_id == wid))


# ---------------------------------------------------------------- locations


@router.get("/locations")
def list_locations(warehouse_id: int | None = None, q: str = "", role: str = "", include_inactive: bool = False,
                   with_stock: bool = False, db: Session = Depends(get_db), _=Depends(require_user)):
    stmt = select(Location).where(Location.usage == "internal")
    if warehouse_id:
        stmt = stmt.where(Location.warehouse_id == warehouse_id)
    if q:
        stmt = stmt.where(Location.code.ilike(f"%{q.strip()}%") | Location.name.ilike(f"%{q.strip()}%"))
    if role:
        stmt = stmt.where(Location.role == role)
    if not include_inactive:
        stmt = stmt.where(Location.is_active)
    locs = list(db.scalars(stmt.join(Warehouse).order_by(Warehouse.code, Location.pick_sequence.nulls_last(), Location.code)))
    stats = {}
    if with_stock and locs:
        stats = {lid: (q, n) for lid, q, n in db.execute(
            select(StockQuant.location_id, func.sum(StockQuant.qty), func.count(func.distinct(StockQuant.product_id)))
            .where(StockQuant.location_id.in_([x.id for x in locs])).group_by(StockQuant.location_id))}
    return [loc_out(x, *(stats.get(x.id, (0, 0)) if with_stock else (None, None))) for x in locs]


class LocationIn(BaseModel):
    warehouse_id: int | None = None
    code: str | None = None
    name: str | None = None
    role: str | None = None
    zone: str | None = None
    barcode: str | None = None
    is_active: bool | None = None
    max_weight_kg: float | None = None
    pick_sequence: int | None = None


def _clean_loc(body: LocationIn) -> dict:
    data = body.model_dump(exclude_unset=True, exclude={"warehouse_id"})
    if "code" in data:
        data["code"] = clean_code(data["code"], 40, "Code")
    if "name" in data:
        data["name"] = clean_text(data["name"], 120, "Name")
    if "zone" in data:
        data["zone"] = clean_text(data["zone"], 20, "Zone").upper() or None
    if "role" in data and data["role"] not in LOCATION_ROLE:
        raise HTTPException(422, "Pick what the location is used for.")
    if "barcode" in data:
        data["barcode"] = clean_text(data["barcode"], 64, "Barcode") or None
        if data["barcode"] is None:
            del data["barcode"]
    if data.get("is_active") is None:
        data.pop("is_active", None)
    return data


@router.post("/locations")
def create_location(body: LocationIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    w = db.get(Warehouse, body.warehouse_id or 0)
    if w is None:
        raise HTTPException(422, "Pick a warehouse.")
    if not body.code:
        raise HTTPException(422, "Code is required.")
    data = _clean_loc(body)
    data.setdefault("role", "storage")
    data.setdefault("barcode", f"{w.code}-{data['code']}")
    loc = Location(warehouse_id=w.id, usage="internal", **data)
    db.add(loc)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, f"{w.code} already has a location {data['code']}, or that barcode is taken.")
    loc.warehouse = w
    audit.record(db, me, "create", "location", loc.id, f"Added location {loc.full_code}", request=request)
    db.commit()
    return loc_out(loc)


class BulkIn(BaseModel):
    warehouse_id: int
    zone: str = ""
    prefix: str = ""  # e.g. "A"
    aisles: list[str] = Field(min_length=1, max_length=50)  # e.g. ["A","B"] or ["01","02"]
    racks: int = Field(ge=1, le=99)
    levels: int = Field(ge=1, le=20)
    bins: int = Field(ge=1, le=20)
    role: str = "storage"


@router.post("/locations/bulk")
def bulk_locations(body: BulkIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    """Make a grid of bins named AISLE-RACK-LEVEL-BIN, e.g. A-01-02-1, with pick order following the codes."""
    w = db.get(Warehouse, body.warehouse_id)
    if w is None:
        raise HTTPException(422, "Pick a warehouse.")
    if body.role not in LOCATION_ROLE:
        raise HTTPException(422, "Pick what the locations are used for.")
    count = len(body.aisles) * body.racks * body.levels * body.bins
    if count > 5000:
        raise HTTPException(422, f"That would make {count} locations. Make at most 5000 at a time.")
    existing = set(db.scalars(select(Location.code).where(Location.warehouse_id == w.id)))
    seq = (db.scalar(select(func.max(Location.pick_sequence)).where(Location.warehouse_id == w.id)) or 0)
    made, skipped = 0, 0
    for a in body.aisles:
        a = clean_code(a, 6, "Aisle")
        for r in range(1, body.racks + 1):
            for lv in range(1, body.levels + 1):
                for b in range(1, body.bins + 1):
                    code = f"{body.prefix.strip().upper()}{a}-{r:02d}-{lv:02d}-{b}"
                    if code in existing:
                        skipped += 1
                        continue
                    seq += 10
                    db.add(Location(warehouse_id=w.id, code=code, name="", usage="internal", role=body.role,
                                    zone=(body.zone.strip().upper() or a), barcode=f"{w.code}-{code}", pick_sequence=seq))
                    made += 1
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Some of those barcodes are already used by other locations.")
    audit.record(db, me, "create", "location", None, f"Added {made} locations in {w.code} (aisles {', '.join(body.aisles)})",
                 request=request)
    db.commit()
    return {"created": made, "skipped": skipped}


@router.patch("/locations/{lid}")
def update_location(lid: int, body: LocationIn, request: Request, db: Session = Depends(get_db), me: User = Depends(edit)):
    loc = db.get(Location, lid)
    if loc is None or loc.usage != "internal":
        raise HTTPException(404, "That location doesn't exist.")
    data = _clean_loc(body)
    if data.get("is_active") is False:
        if db.scalar(select(func.coalesce(func.sum(StockQuant.qty), 0)).where(StockQuant.location_id == loc.id)) > 0:
            raise HTTPException(409, f"{loc.full_code} still holds stock. Move it before switching the location off.")
    if "code" in data and data["code"] != loc.code and db.scalar(
            select(func.count()).where((StockMove.from_location_id == loc.id) | (StockMove.to_location_id == loc.id))):
        raise HTTPException(409, "This location has stock history, so its code can't change.")
    changes = audit.diff(loc, data)
    if changes:
        audit.record(db, me, "update", "location", loc.id, f"Changed location {loc.full_code}: {', '.join(changes)}", changes, request)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Another location already uses that code or barcode.")
    return loc_out(loc)
