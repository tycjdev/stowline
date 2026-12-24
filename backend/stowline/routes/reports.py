"""Stock and money reports: valuation, movements, slow movers, turnover, ageing, ABC, sales and purchases."""

from datetime import UTC, date, datetime, time
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stowline.auth import need
from stowline.db import get_db
from stowline.models import Category, CostLayer, Location, Product, StockQuant, Warehouse
from stowline.routes.common import num
from stowline.routes.stock import _csv
from stowline.stock import money

router = APIRouter(prefix="/api/reports", tags=["reports"])


def valuation_rows(db: Session, warehouse_id: int | None = None) -> list[dict]:
    """Quantity and value per product. FIFO products are valued by their remaining cost layers, average
    products by quantity x average cost. A warehouse's share is its share of the quantity."""
    qty_wh = {}
    for pid, wid, q in db.execute(select(StockQuant.product_id, Location.warehouse_id, func.sum(StockQuant.qty))
                                  .join(Location).group_by(StockQuant.product_id, Location.warehouse_id)):
        qty_wh.setdefault(pid, {})[wid] = q
    fifo = dict(db.execute(select(CostLayer.product_id, func.sum(CostLayer.remaining_qty * CostLayer.unit_cost))
                           .group_by(CostLayer.product_id)).all())
    rows = []
    for p, cat in db.execute(select(Product, Category.name).outerjoin(Category, Product.category_id == Category.id)
                             .where(Product.id.in_(list(qty_wh))).order_by(Product.sku)):
        total_q = sum(qty_wh[p.id].values(), Decimal(0))
        if total_q <= 0:
            continue
        total_v = Decimal(fifo.get(p.id) or 0) if p.costing_method == "fifo" else total_q * p.avg_cost
        unit = total_v / total_q
        by_wh = {w: money(q * unit) for w, q in qty_wh[p.id].items()}
        q = qty_wh[p.id].get(warehouse_id, Decimal(0)) if warehouse_id else total_q
        if q <= 0:
            continue
        rows.append({"product_id": p.id, "sku": p.sku, "product": p.name, "category": cat, "uom": p.uom.symbol,
                     "costing": p.costing_method, "qty": num(q), "unit_cost": num(round(unit, 4)),
                     "value": num(by_wh.get(warehouse_id) if warehouse_id else money(total_v)),
                     "by_warehouse": {"transit" if k is None else str(k): num(v) for k, v in by_wh.items()}})
    return rows


def valuation_total(db: Session):
    rows = valuation_rows(db)
    whs = {str(w.id): w.code for w in db.scalars(select(Warehouse))} | {"transit": "In transit"}  # goods between two warehouses
    by = {}
    for r in rows:
        for w, v in r["by_warehouse"].items():
            by[whs.get(w, w)] = by.get(whs.get(w, w), 0) + v
    return round(sum(r["value"] for r in rows), 2), [{"warehouse": k, "value": round(v, 2)} for k, v in sorted(by.items())]


@router.get("/valuation")
def valuation(warehouse_id: int | None = None, format: str = "json", db: Session = Depends(get_db),
              _=Depends(need("costs.view"))):
    rows = valuation_rows(db, warehouse_id)
    if format == "csv":
        return _csv(f"stock-valuation-{date.today().isoformat()}.csv",
                    ["sku", "product", "category", "costing", "qty", "unit", "unit_cost", "value"],
                    ([r["sku"], r["product"], r["category"], r["costing"], r["qty"], r["uom"], r["unit_cost"], r["value"]]
                     for r in rows))
    return {"total": round(sum(r["value"] for r in rows), 2), "items": rows}


# ---------------------------------------------------------------- more reports

from datetime import timedelta  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from stowline.models import Invoice, InvoiceLine, Partner, StockMove, SupplierBill, SupplierBillLine  # noqa: E402
from stowline.auth import can, require_user  # noqa: E402

OUT_USAGES = ("customer", "scrap")


def _period(date_from: date | None, date_to: date | None, default_days: int = 30):
    date_to = date_to or date.today()
    date_from = date_from or (date_to - timedelta(days=default_days - 1))
    if date_from > date_to:
        raise HTTPException(422, "The start date is after the end date.")
    start = datetime.combine(date_from, time.min, tzinfo=UTC)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
    return date_from, date_to, start, end


def _loc_usage(db: Session) -> dict[int, tuple[str, int | None]]:
    return {i: (u, w) for i, u, w in db.execute(select(Location.id, Location.usage, Location.warehouse_id))}


@router.get("/movements")
def movements(date_from: date | None = None, date_to: date | None = None, warehouse_id: int | None = None,
              format: str = "json", db: Session = Depends(get_db), user=Depends(require_user)):
    """Per product: opening quantity, received, sent out, adjusted, moved between warehouses, closing."""
    d0, d1, start, end = _period(date_from, date_to)
    locs = _loc_usage(db)
    inside = (lambda lid: locs[lid][0] in ("internal", "transit") and (warehouse_id is None or locs[lid][1] == warehouse_id))
    rows: dict[int, dict] = {}
    for m in db.execute(select(StockMove.product_id, StockMove.from_location_id, StockMove.to_location_id, StockMove.qty,
                               StockMove.kind, StockMove.created_at).where(StockMove.created_at < end)):
        pid, f, t, q, kind, at = m
        fi, ti = inside(f), inside(t)
        if fi == ti:
            continue
        sign = 1 if ti else -1
        r = rows.setdefault(pid, {"opening": Decimal(0), "received": Decimal(0), "issued": Decimal(0), "adjusted": Decimal(0),
                                  "transferred": Decimal(0), "returned": Decimal(0)})
        if at < start:
            r["opening"] += sign * q
            continue
        other = locs[f if ti else t][0]
        key = ("received" if other == "supplier" and kind != "return" else "returned" if kind == "return"
               else "issued" if other in OUT_USAGES else "adjusted" if other == "adjustment" else "transferred")
        r[key] += sign * q
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(rows))))}
    out = []
    for pid, r in sorted(rows.items(), key=lambda kv: prods[kv[0]].sku):
        closing = sum(r.values(), Decimal(0))
        if not any(r.values()):
            continue
        out.append({"product_id": pid, "sku": prods[pid].sku, "product": prods[pid].name, "uom": prods[pid].uom.symbol,
                    **{k: num(v) for k, v in r.items()}, "closing": num(closing)})
    if format == "csv":
        cols = ["sku", "product", "uom", "opening", "received", "issued", "returned", "adjusted", "transferred", "closing"]
        return _csv(f"movements-{d0}-{d1}.csv", cols, ([r[c] for c in cols] for r in out))
    return {"from": d0.isoformat(), "to": d1.isoformat(), "items": out}


def _outgoing(db: Session, since: datetime, until: datetime | None = None):
    """Quantity and cost of goods sent to customers or scrapped, per product."""
    out_locs = select(Location.id).where(Location.usage.in_(OUT_USAGES))
    q = (select(StockMove.product_id, func.sum(StockMove.qty), func.sum(-StockMove.value), func.max(StockMove.created_at))
         .where(StockMove.to_location_id.in_(out_locs), StockMove.created_at >= since))
    if until:
        q = q.where(StockMove.created_at < until)
    return {pid: (qty, val, last) for pid, qty, val, last in db.execute(q.group_by(StockMove.product_id))}


@router.get("/slow-movers")
def slow_movers(days: int = 90, format: str = "json", db: Session = Depends(get_db), user=Depends(require_user)):
    """Stock with little or no demand: what went out in the last N days, days of cover, last time it went out."""
    days = max(7, min(days, 730))
    since = datetime.now(UTC) - timedelta(days=days)
    outgoing = _outgoing(db, since)
    last_any = {pid: last for pid, last in db.execute(
        select(StockMove.product_id, func.max(StockMove.created_at))
        .where(StockMove.to_location_id.in_(select(Location.id).where(Location.usage.in_(OUT_USAGES))))
        .group_by(StockMove.product_id))}
    vals = {r["product_id"]: r for r in valuation_rows(db)}
    show_cost = can(user, "costs.view")
    out = []
    for pid, r in vals.items():
        q_out = D_(outgoing.get(pid, (0,))[0])
        per_day = q_out / days
        cover = None if per_day == 0 else round(float(Decimal(str(r["qty"])) / per_day))
        last = last_any.get(pid)
        out.append({"product_id": pid, "sku": r["sku"], "product": r["product"], "uom": r["uom"], "on_hand": r["qty"],
                    "out_qty": num(q_out), "days_of_cover": cover, "last_out": last.isoformat() if last else None,
                    "days_since_out": (datetime.now(UTC) - last).days if last else None,
                    **({"value": r["value"]} if show_cost else {})})
    out.sort(key=lambda r: (r["out_qty"] > 0, -(r["days_of_cover"] or 10**9) if r["days_of_cover"] is not None else -10**9))
    if format == "csv":
        cols = ["sku", "product", "uom", "on_hand", "out_qty", "days_of_cover", "days_since_out"] + (["value"] if show_cost else [])
        return _csv(f"slow-movers-{days}d.csv", cols, ([r.get(c) for c in cols] for r in out))
    return {"days": days, "items": out}


def D_(v) -> Decimal:
    return Decimal(str(v or 0))


@router.get("/turnover")
def turnover(date_from: date | None = None, date_to: date | None = None, format: str = "json",
             db: Session = Depends(get_db), _=Depends(need("costs.view"))):
    """Inventory turnover = cost of goods out / average stock value over the period; days on hand = period / turns."""
    d0, d1, start, end = _period(date_from, date_to, 90)
    days = (d1 - d0).days + 1
    now_val = {r["product_id"]: Decimal(str(r["value"])) for r in valuation_rows(db)}
    after_start = dict(db.execute(select(StockMove.product_id, func.sum(StockMove.value)).where(StockMove.created_at >= start)
                                  .group_by(StockMove.product_id)).all())
    after_end = dict(db.execute(select(StockMove.product_id, func.sum(StockMove.value)).where(StockMove.created_at >= end)
                                .group_by(StockMove.product_id)).all())
    cogs = _outgoing(db, start, end)
    ids = set(now_val) | set(after_start) | set(cogs)
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(ids)))}
    out = []
    for pid in ids:
        v_now = now_val.get(pid, Decimal(0))
        opening = v_now - D_(after_start.get(pid))
        closing = v_now - D_(after_end.get(pid))
        avg = (opening + closing) / 2
        cost_out = D_(cogs.get(pid, (0, 0))[1])
        turns = (cost_out / avg) if avg > 0 else None
        out.append({"product_id": pid, "sku": prods[pid].sku, "product": prods[pid].name,
                    "opening_value": num(money(opening)), "closing_value": num(money(closing)),
                    "cost_of_goods_out": num(money(cost_out)), "turns": round(float(turns), 2) if turns is not None else None,
                    "days_on_hand": round(days / float(turns)) if turns else None})
    out.sort(key=lambda r: (r["turns"] is None, r["turns"] or 0))
    tot_cogs = sum((D_(r["cost_of_goods_out"]) for r in out), Decimal(0))
    tot_avg = sum(((D_(r["opening_value"]) + D_(r["closing_value"])) / 2 for r in out), Decimal(0))
    if format == "csv":
        cols = ["sku", "product", "opening_value", "closing_value", "cost_of_goods_out", "turns", "days_on_hand"]
        return _csv(f"turnover-{d0}-{d1}.csv", cols, ([r[c] for c in cols] for r in out))
    return {"from": d0.isoformat(), "to": d1.isoformat(), "days": days, "items": out,
            "total": {"cost_of_goods_out": num(money(tot_cogs)), "average_value": num(money(tot_avg)),
                      "turns": round(float(tot_cogs / tot_avg), 2) if tot_avg > 0 else None}}


AGE_BUCKETS = [(0, 30), (31, 60), (61, 90), (91, 180), (181, None)]


@router.get("/ageing")
def stock_ageing(format: str = "json", db: Session = Depends(get_db), _=Depends(need("costs.view"))):
    """How long the stock on hand has been here, from its FIFO cost layers."""
    now = datetime.now(UTC)
    rows: dict[int, dict] = {}
    for pid, rem, cost, at in db.execute(select(CostLayer.product_id, CostLayer.remaining_qty, CostLayer.unit_cost,
                                                CostLayer.created_at).where(CostLayer.remaining_qty > 0)):
        age = (now - at).days
        i = next(k for k, (a, b) in enumerate(AGE_BUCKETS) if age >= a and (b is None or age <= b))
        r = rows.setdefault(pid, {"qty": [Decimal(0)] * 5, "value": [Decimal(0)] * 5})
        r["qty"][i] += rem
        r["value"][i] += rem * cost
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(rows))))}
    labels = ["0-30", "31-60", "61-90", "91-180", "over 180"]
    out = [{"product_id": pid, "sku": prods[pid].sku, "product": prods[pid].name, "uom": prods[pid].uom.symbol,
            "buckets": [{"days": labels[i], "qty": num(r["qty"][i]), "value": num(money(r["value"][i]))} for i in range(5)],
            "total_value": num(money(sum(r["value"], Decimal(0))))} for pid, r in rows.items()]
    out.sort(key=lambda r: -sum(b["value"] for b in r["buckets"][3:]))
    if format == "csv":
        cols = ["sku", "product"] + [f"value {x} days" for x in labels] + ["total value"]
        return _csv("stock-ageing.csv", cols, ([r["sku"], r["product"], *[b["value"] for b in r["buckets"]], r["total_value"]] for r in out))
    return {"buckets": labels, "items": out}


def abc_classes(db: Session, days: int = 90) -> dict[int, str]:
    since = datetime.now(UTC) - timedelta(days=days)
    out = sorted(((pid, D_(v[1])) for pid, v in _outgoing(db, since).items()), key=lambda x: -x[1])
    total = sum((v for _p, v in out), Decimal(0)) or Decimal(1)
    classes, running = {}, Decimal(0)
    for pid, v in out:
        running += v
        share = running / total
        classes[pid] = "A" if share <= Decimal("0.8") or not classes else "B" if share <= Decimal("0.95") else "C"
    for pid in db.scalars(select(Product.id).where(Product.is_active)):
        classes.setdefault(pid, "C")
    return classes


@router.get("/abc")
def abc(days: int = 90, format: str = "json", db: Session = Depends(get_db), _=Depends(need("costs.view"))):
    """ABC analysis by the cost of goods sent out: A = the products making the first 80%, B the next 15%, C the rest."""
    days = max(7, min(days, 730))
    since = datetime.now(UTC) - timedelta(days=days)
    out_data = _outgoing(db, since)
    classes = abc_classes(db, days)
    prods = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(list(classes))))}
    total = sum((D_(v[1]) for v in out_data.values()), Decimal(0)) or Decimal(1)
    rows = [{"product_id": pid, "sku": prods[pid].sku, "product": prods[pid].name, "class": c,
             "out_qty": num(D_(out_data.get(pid, (0, 0))[0])), "out_value": num(money(D_(out_data.get(pid, (0, 0))[1]))),
             "share_pct": round(float(D_(out_data.get(pid, (0, 0))[1]) / total * 100), 2)} for pid, c in classes.items() if pid in prods]
    rows.sort(key=lambda r: -r["out_value"])
    if format == "csv":
        cols = ["sku", "product", "class", "out_qty", "out_value", "share_pct"]
        return _csv(f"abc-{days}d.csv", cols, ([r[c] for c in cols] for r in rows))
    summary = {c: {"products": sum(1 for r in rows if r["class"] == c),
                   "share_pct": round(sum(r["share_pct"] for r in rows if r["class"] == c), 1)} for c in "ABC"}
    return {"days": days, "summary": summary, "items": rows}


@router.get("/sales")
def sales_report(date_from: date | None = None, date_to: date | None = None, group: str = "customer", format: str = "json",
                 db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    """Invoiced sales net of credit notes, before tax, in the base currency, by customer, product or month."""
    return _doc_report(db, date_from, date_to, group, format, Invoice, InvoiceLine, "customer_id", "invoice_date", "sales")


@router.get("/purchases")
def purchases_report(date_from: date | None = None, date_to: date | None = None, group: str = "supplier", format: str = "json",
                     db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    """Supplier bills before tax, in the base currency, by supplier, product or month."""
    return _doc_report(db, date_from, date_to, group, format, SupplierBill, SupplierBillLine, "supplier_id", "bill_date", "purchases")


def _doc_report(db, date_from, date_to, group, format, Doc, Line, partner_col, date_col, name):
    d0, d1, _s, _e = _period(date_from, date_to, 90)
    fk = Line.invoice_id if Doc is Invoice else Line.bill_id
    q = (select(Doc, Line).join(Line, fk == Doc.id)
         .where(Doc.status.in_(("posted", "partial", "paid")), getattr(Doc, date_col) >= d0, getattr(Doc, date_col) <= d1))
    groups: dict = {}
    names = {}
    for doc, ln in db.execute(q):
        sign = -1 if getattr(doc, "kind", "invoice") == "credit_note" else 1
        amount = Decimal(str(ln.line_subtotal)) * Decimal(str(doc.fx_rate)) * sign
        tax = Decimal(str(ln.line_tax)) * Decimal(str(doc.fx_rate)) * sign
        if group == "product":
            key = ln.product_id or 0
            names[key] = (ln.product.sku + " " + ln.product.name) if ln.product else "Other lines"
        elif group == "month":
            key = getattr(doc, date_col).strftime("%Y-%m")
            names[key] = key
        else:
            key = getattr(doc, partner_col)
            names[key] = db.get(Partner, key).name
        g = groups.setdefault(key, {"net": Decimal(0), "tax": Decimal(0), "documents": set()})
        g["net"] += amount
        g["tax"] += tax
        g["documents"].add(doc.id)
    rows = [{"key": str(k), "name": names[k], "net": num(money(v["net"])), "tax": num(money(v["tax"])),
             "documents": len(v["documents"])} for k, v in groups.items()]
    rows.sort(key=lambda r: r["key"] if group == "month" else -r["net"])
    if format == "csv":
        return _csv(f"{name}-by-{group}-{d0}-{d1}.csv", ["name", "net", "tax", "documents"],
                    ([r["name"], r["net"], r["tax"], r["documents"]] for r in rows))
    return {"from": d0.isoformat(), "to": d1.isoformat(), "group": group, "total": num(money(sum((Decimal(str(r["net"])) for r in rows), Decimal(0)))),
            "items": rows}
