"""PDF downloads. Every business document uses the same layout (stowline.documents.Doc)."""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from fpdf import FPDF

from stowline.auth import can, need, require_user
from stowline.db import get_db
from stowline.documents import FONTS, Doc, Fmt
from stowline.models import (
    Currency, Invoice, Location, PickWave, Product, PurchaseOrder, SalesOrder, Shipment, StockCount, User, Warehouse,
)
from stowline.money import tax_summary
from stowline.routes.common import app_settings
from stowline.routes.sales import pick_rows

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _pdf(doc: Doc, filename: str, inline: bool = True) -> Response:
    disp = "inline" if inline else "attachment"
    return Response(doc.output_bytes(), media_type="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{filename}"', "Cache-Control": "no-store"})


def _fmt(db: Session) -> Fmt:
    s = app_settings(db)
    return Fmt(s, {c.code: c.decimals for c in db.scalars(select(Currency))})


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in name)


def _line_rows(doc, f: Fmt, priced: bool = True) -> list[list[str]]:
    rows = []
    for i, ln in enumerate(doc.lines, 1):
        sku = ln.product.sku if getattr(ln, "product", None) else ""
        unit = ln.packaging.name if getattr(ln, "packaging", None) else (ln.product.uom.symbol if getattr(ln, "product", None) else "")
        desc = ln.description + (f"\n{sku}" if sku and sku not in ln.description else "")
        row = [str(i), desc, f.qty(ln.qty), unit]
        if priced:
            row += [f.number(ln.unit_price, 2), f.qty(ln.discount_pct) + "%" if ln.discount_pct else "",
                    ln.tax_name, f.number(ln.line_total if doc.prices_include_tax else ln.line_subtotal, f.decimals.get(doc.currency, 2))]
        rows.append(row)
    return rows


PRICED_COLS = [("#", 7, "L"), ("Description", 70, "L"), ("Qty", 16, "R"), ("Unit", 18, "L"), ("Unit price", 22, "R"),
               ("Disc.", 12, "R"), ("Tax", 22, "L"), ("Amount", 25, "R")]


def _money_totals(pdf: Doc, doc, f: Fmt, db: Session, paid: Decimal | None = None, label_due: str = "Balance due"):
    cur = doc.currency
    rows = [("Subtotal" + (" (excl. tax)" if doc.prices_include_tax else ""), f.money(doc.subtotal, cur), False)]
    for t in tax_summary(doc, db):
        if t["kind"] in ("standard", "reduced"):
            rows.append((f"{t['name']} on {f.number(t['base'], 2)}", f.money(t["tax"], cur), False))
        elif t["base"]:
            rows.append((f"{t['name']} ({f.number(t['base'], 2)})", f.money(0, cur), False))
    rows.append(("Total", f.money(doc.total, cur), True))
    if paid:
        rows.append(("Paid", f.money(-paid, cur), False))
        rows.append((label_due, f.money(doc.total - paid, cur), True))
    pdf.totals(rows)
    notes = [t["note"] for t in tax_summary(doc, db) if t.get("note")]
    if notes:
        pdf.block("Tax notes", "\n".join(dict.fromkeys(notes)))
    if doc.fx_rate and Decimal(str(doc.fx_rate)) != 1:
        base = app_settings(db).currency
        pdf.set_font("DejaVu", "", 7.5)
        pdf.cell(0, 4, f"Exchange rate used: 1 {cur} = {f.number(doc.fx_rate, 6)} {base}. "
                       f"Total in {base}: {f.money(Decimal(str(doc.total)) * Decimal(str(doc.fx_rate)), base)}",
                 new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)


# ---------------------------------------------------------------- purchase order


@router.get("/purchase-order/{pid}.pdf")
def purchase_order_pdf(pid: int, db: Session = Depends(get_db), user: User = Depends(require_user)):
    if not (can(user, "purchase.edit") or can(user, "costs.view")):
        raise HTTPException(403, "Your role can't see purchase prices.")
    po = db.get(PurchaseOrder, pid)
    if po is None:
        raise HTTPException(404, "That purchase order doesn't exist.")
    s, f = app_settings(db), _fmt(db)
    pdf = Doc(s, "Purchase order", po.number, draft=po.status in ("draft", "to_approve", "cancelled"), fmt=f)
    sup, wh = po.supplier, po.warehouse
    pdf.meta([("Order date", f.date(po.order_date)), ("Expected", f.date(po.expected_date)),
              ("Currency", po.currency), ("Payment terms", f"{po.payment_terms_days} days" if po.payment_terms_days is not None else ""),
              ("Incoterms® 2020", " ".join(x for x in (po.incoterm, po.incoterm_place) if x)),
              ("Your reference", po.supplier_ref or ""), ("Status", "Cancelled" if po.status == "cancelled" else "")])
    supplier_text = "\n".join(x for x in (sup.name, sup.billing_address, f"{s.tax_id_label}: {sup.tax_id}" if sup.tax_id else "",
                                          sup.contact_name, sup.email) if x)
    deliver_text = "\n".join(x for x in (s.company_name, f"{wh.name} ({wh.code})", wh.address, wh.city, wh.country,
                                         f"GLN {wh.gln}" if wh.gln else "") if x)
    pdf.parties([("Supplier", supplier_text), ("Deliver to", deliver_text)])
    pdf.table(PRICED_COLS, _line_rows(po, f))
    _money_totals(pdf, po, f, db)
    pdf.block("Notes", po.notes)
    pdf.block("Please", "Quote our order number on your delivery note and invoice. Deliveries are checked against this order; "
                        "items not on it may be refused.")
    pdf.signatures(["Approved by", "Date"])
    return _pdf(pdf, f"{_safe(po.number)}.pdf")


# ---------------------------------------------------------------- invoice and credit note


@router.get("/invoice/{iid}.pdf")
def invoice_pdf(iid: int, db: Session = Depends(get_db), _=Depends(need("finance.view"))):
    inv = db.get(Invoice, iid)
    if inv is None:
        raise HTTPException(404, "That invoice doesn't exist.")
    s, f = app_settings(db), _fmt(db)
    credit = inv.kind == "credit_note"
    title = "Credit note" if credit else ("Tax invoice" if s.tax_id and inv.tax_total and s.country != "US" else "Invoice")
    pdf = Doc(s, title, inv.number or "Draft", draft=inv.status == "draft", fmt=f)
    so = db.get(SalesOrder, inv.sales_order_id) if inv.sales_order_id else None
    sh = db.get(Shipment, inv.shipment_id) if inv.shipment_id else None
    orig = db.get(Invoice, inv.credit_for_id) if inv.credit_for_id else None
    pdf.meta([("Date", f.date(inv.invoice_date)), ("Due", f.date(inv.due_date) if not credit else ""),
              ("Currency", inv.currency), ("Order", so.number if so else ""), ("Shipment", sh.number if sh else ""),
              ("Your reference", inv.customer_ref or ""), ("Credit for", orig.number if orig else "")])
    bill = "\n".join(x for x in (inv.customer.name, inv.bill_to,
                                 f"{s.tax_id_label}: {inv.customer_tax_id}" if inv.customer_tax_id else "") if x)
    boxes = [("Bill to", bill)]
    if so and so.ship_to and so.ship_to != inv.bill_to:
        boxes.append(("Ship to", so.ship_to))
    pdf.parties(boxes)
    if credit and inv.reason:
        pdf.block("Reason", inv.reason)
    pdf.table(PRICED_COLS, _line_rows(inv, f))
    _money_totals(pdf, inv, f, db, paid=inv.amount_paid if inv.amount_paid else None,
                  label_due="Credit left" if credit else "Balance due")
    pdf.block("Notes", inv.notes)
    if not credit:
        pdf.block("How to pay", s.bank_details)
    return _pdf(pdf, f"{_safe(inv.number or 'draft-' + str(inv.id))}.pdf")


# ---------------------------------------------------------------- delivery slip and delivery receipt


def _shipment_doc(db: Session, shid: int, receipt: bool) -> Response:
    sh = db.get(Shipment, shid)
    if sh is None:
        raise HTTPException(404, "That shipment doesn't exist.")
    s, f = app_settings(db), _fmt(db)
    so = sh.order
    wh = db.get(Warehouse, sh.warehouse_id)
    pdf = Doc(s, "Delivery receipt" if receipt else "Delivery slip", sh.number, fmt=f)
    total_w = sum((p.weight_kg or 0 for p in sh.packages), Decimal(0))
    pdf.meta([("Date", f.date(sh.shipped_at or sh.created_at)), ("Order", so.number), ("Your reference", so.customer_ref or ""),
              ("Carrier", sh.carrier.name if sh.carrier else ""), ("Service", sh.service or ""),
              ("Tracking", sh.tracking_number or ""), ("Packages", str(len(sh.packages))),
              ("Gross weight", f"{f.qty(total_w)} kg" if total_w else ""),
              ("Incoterms® 2020", " ".join(x for x in (sh.incoterm, sh.incoterm_place) if x))])
    pdf.parties([("Ship to", "\n".join(x for x in (so.customer.name, sh.ship_to) if x)),
                 ("Shipped from", "\n".join(x for x in (s.company_name, wh.name, wh.address, wh.city) if x))])
    rows = []
    for n, p in enumerate(sh.packages, 1):
        for pl in p.lines:
            ln = next((x for x in so.lines if x.id == pl.so_line_id), None)
            rows.append([f"{n} / {len(sh.packages)}\n{p.sscc}", pl.product.sku,
                         (ln.description if ln else pl.product.name),
                         (pl.lot.code if pl.lot else "") + (f"\nexp {f.date(pl.lot.expiry_date)}" if pl.lot and pl.lot.expiry_date else ""),
                         f.qty(pl.qty), pl.product.uom.symbol] + (["", ""] if receipt else []))
    cols = [("Package / SSCC", 42, "L"), ("SKU", 26, "L"), ("Description", 54, "L"), ("Lot / serial", 28, "L"),
            ("Qty", 14, "R"), ("Unit", 12, "L")]
    if receipt:
        cols += [("Received", 18, "R"), ("Remarks", 26, "L")]
    pdf.table(cols, rows)
    pdf.block("Notes", so.notes)
    if receipt:
        pdf.signatures(["Received by (name)", "Signature", "Date and time"],
                       intro="Received the goods listed above in good order and condition, except as noted in Remarks.")
        pdf.signatures(["Delivered by (driver)", "Vehicle / plate", "Signature"])
    return _pdf(pdf, f"{_safe(sh.number)}-{'receipt' if receipt else 'slip'}.pdf")


@router.get("/delivery-slip/{shid}.pdf")
def delivery_slip(shid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    return _shipment_doc(db, shid, receipt=False)


@router.get("/delivery-receipt/{shid}.pdf")
def delivery_receipt(shid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    return _shipment_doc(db, shid, receipt=True)


# ---------------------------------------------------------------- pick list and count sheet


@router.get("/pick-list.pdf")
def pick_list(order_id: int | None = None, wave_id: int | None = None, db: Session = Depends(get_db), _=Depends(require_user)):
    s, f = app_settings(db), _fmt(db)
    if wave_id:
        w = db.get(PickWave, wave_id)
        if w is None:
            raise HTTPException(404, "That wave doesn't exist.")
        orders = list(db.scalars(select(SalesOrder).where(SalesOrder.wave_id == w.id)))
        number = w.number
    else:
        so = db.get(SalesOrder, order_id or 0)
        if so is None:
            raise HTTPException(404, "That order doesn't exist.")
        orders, number = [so], so.number
    rows = pick_rows(db, orders)
    open_rows = [r for r in rows if not r["picked"]]
    pdf = Doc(s, "Pick list", number, fmt=f)
    pdf.meta([("Printed", f.date(date.today())), ("Orders", str(len(orders))), ("Lines to pick", str(len(open_rows))),
              ("Already picked", str(len(rows) - len(open_rows)))])
    pdf.parties([("Orders", ", ".join(o.number + " " + o.customer.name for o in orders)[:600])])
    pdf.table([("☐", 7, "C"), ("Location", 30, "L"), ("SKU", 28, "L"), ("Product", 62, "L"), ("Lot", 26, "L"),
               ("Qty", 16, "R"), ("Order", 22, "L")],
              [["☑" if r["picked"] else "☐", "Packing area" if r["picked"] else r["location"], r["sku"], r["product"], (r["lot"] or "") + (f"\nexp {f.date(r['expiry'])}" if r["expiry"] else ""),
                f"{f.qty(r['qty'])} {r['uom']}", r["order"]] for r in rows])
    pdf.signatures(["Picked by", "Checked by", "Date"])
    return _pdf(pdf, f"pick-list-{_safe(number)}.pdf")


@router.get("/count-sheet/{cid}.pdf")
def count_sheet(cid: int, db: Session = Depends(get_db), _=Depends(need("stock.adjust"))):
    c = db.get(StockCount, cid)
    if c is None:
        raise HTTPException(404, "That count doesn't exist.")
    s, f = app_settings(db), _fmt(db)
    pdf = Doc(s, "Count sheet", c.number, fmt=f)
    pdf.meta([("Warehouse", c.warehouse.code), ("Scope", c.scope), ("Blind count", "yes" if c.blind else "no"),
              ("Printed", f.date(date.today()))])
    pdf.parties([("How to count", "Count every item at each location and write the number in Counted. Write 0 for an empty "
                                  "line. Add anything you find that is not listed at the bottom, with its location.")])
    lines = sorted(c.lines, key=lambda x: (x.location.pick_sequence or 0, x.location.code, x.product.sku))
    pdf.table([("Location", 30, "L"), ("SKU", 28, "L"), ("Product", 64, "L"), ("Lot", 26, "L")] +
              ([] if c.blind else [("Expected", 18, "R")]) + [("Counted", 22, "R")],
              [[ln.location.full_code, ln.product.sku, ln.product.name, ln.lot.code if ln.lot else ""] +
               ([] if c.blind else [f.qty(ln.expected_qty)]) + [""] for ln in lines])
    pdf.signatures(["Counted by", "Checked by", "Date"])
    return _pdf(pdf, f"{_safe(c.number)}.pdf")


# ---------------------------------------------------------------- labels


class LabelPDF(FPDF):
    """Plain pages for labels: no company header or footer."""

    def __init__(self, w: float, h: float):
        super().__init__(format=(w, h), unit="mm")
        self.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
        self.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
        self.set_auto_page_break(False)
        self.set_margins(4, 4, 4)

    barcode = Doc.barcode
    output_bytes = Doc.output_bytes


def _label_pdf(width: float, height: float) -> LabelPDF:
    return LabelPDF(width, height)


@router.get("/shipping-labels/{shid}.pdf")
def shipping_labels(shid: int, db: Session = Depends(get_db), _=Depends(require_user)):
    """One 4 x 6 inch label per package with the SSCC as a GS1-128 barcode."""
    sh = db.get(Shipment, shid)
    if sh is None:
        raise HTTPException(404, "That shipment doesn't exist.")
    s, f = app_settings(db), _fmt(db)
    wh = db.get(Warehouse, sh.warehouse_id)
    pdf = _label_pdf(101.6, 152.4)
    for n, p in enumerate(sh.packages, 1):
        pdf.add_page()
        pdf.set_font("DejaVu", "", 7)
        pdf.set_xy(5, 5)
        pdf.multi_cell(45, 3.2, "FROM\n" + "\n".join(x for x in (s.company_name, wh.address, wh.city, wh.country) if x), align="L")
        pdf.set_xy(52, 5)
        pdf.set_font("DejaVu", "B", 9)
        pdf.multi_cell(45, 4, (sh.carrier.name if sh.carrier else "Carrier") + ("\n" + sh.service if sh.service else ""), align="L")
        pdf.line(4, 26, 97.6, 26)
        pdf.set_xy(5, 28)
        pdf.set_font("DejaVu", "", 7)
        pdf.cell(0, 3.5, "SHIP TO", new_x="LMARGIN", new_y="NEXT")
        pdf.set_x(5)
        pdf.set_font("DejaVu", "B", 11)
        pdf.multi_cell(90, 5, "\n".join(x for x in (sh.order.customer.name, sh.ship_to) if x)[:300], align="L")
        pdf.line(4, 62, 97.6, 62)
        pdf.set_xy(5, 64)
        pdf.set_font("DejaVu", "", 8)
        info = [f"Order {sh.order.number}", f"Shipment {sh.number}", f"Package {n} of {len(sh.packages)}"]
        if p.weight_kg:
            info.append(f"Weight {f.qty(p.weight_kg)} kg")
        if sh.order.customer_ref:
            info.append(f"PO {sh.order.customer_ref}")
        pdf.multi_cell(90, 4, "\n".join(info), align="L")
        if sh.tracking_number:
            pdf.set_xy(5, 88)
            pdf.set_font("DejaVu", "B", 9)
            pdf.cell(0, 4, f"Tracking {sh.tracking_number}", new_x="LMARGIN", new_y="NEXT")
            pdf.barcode(8, 93, sh.tracking_number, w=85, h=12)
        pdf.line(4, 110, 97.6, 110)
        raw, human = "00" + p.sscc, f"(00) {p.sscc}"
        pdf.set_xy(5, 112)
        pdf.set_font("DejaVu", "", 7)
        pdf.cell(0, 3.5, "SSCC", new_x="LMARGIN", new_y="NEXT")
        pdf.barcode(7, 117, raw, w=88, h=24, gs1=True)
        pdf.set_xy(5, 143)
        pdf.set_font("DejaVu", "B", 10)
        pdf.cell(92, 5, human, align="C")
    if not sh.packages:
        raise HTTPException(409, "This shipment has no packages yet.")
    return _pdf(pdf, f"{_safe(sh.number)}-labels.pdf")


@router.get("/location-labels.pdf")
def location_labels(warehouse_id: int, zone: str = "", db: Session = Depends(get_db), _=Depends(require_user)):
    """A4 sheet of 3 x 8 labels (70 x 37 mm), one per bin."""
    stmt = select(Location).where(Location.warehouse_id == warehouse_id, Location.is_active).order_by(
        Location.pick_sequence.nulls_last(), Location.code)
    if zone:
        stmt = stmt.where(Location.zone == zone.upper())
    locs = list(db.scalars(stmt))
    if not locs:
        raise HTTPException(404, "No locations to print.")
    pdf = _label_pdf(210, 297)
    for i, loc in enumerate(locs):
        if i % 24 == 0:
            pdf.add_page()
        col, row = i % 3, (i // 3) % 8
        x, y = col * 70, 0.5 + row * 37
        pdf.set_xy(x + 4, y + 3)
        pdf.set_font("DejaVu", "B", 15)
        pdf.cell(62, 7, loc.code, align="C")
        pdf.set_xy(x + 4, y + 10)
        pdf.set_font("DejaVu", "", 7)
        pdf.cell(62, 3.5, f"{loc.warehouse.code} · {loc.role or ''} {('· zone ' + loc.zone) if loc.zone else ''}".strip(), align="C")
        pdf.barcode(x + 7, y + 15, loc.barcode, w=56, h=14)
        pdf.set_xy(x + 4, y + 30)
        pdf.set_font("DejaVu", "", 6.5)
        pdf.cell(62, 3, loc.barcode, align="C")
    return _pdf(pdf, f"location-labels-{warehouse_id}.pdf")


@router.get("/product-labels.pdf")
def product_labels(product_ids: str, copies: int = 1, db: Session = Depends(get_db), _=Depends(require_user)):
    """A4 sheet of 3 x 8 product labels with the GTIN as GS1-128 (or the SKU as Code 128)."""
    ids = [int(x) for x in product_ids.split(",") if x.strip().isdigit()][:200]
    copies = max(1, min(copies, 100))
    prods = [p for p in db.scalars(select(Product).where(Product.id.in_(ids))) for _ in range(copies)]
    if not prods:
        raise HTTPException(404, "No products to print.")
    pdf = _label_pdf(210, 297)
    for i, p in enumerate(prods):
        if i % 24 == 0:
            pdf.add_page()
        col, row = i % 3, (i // 3) % 8
        x, y = col * 70, 0.5 + row * 37
        pdf.set_xy(x + 4, y + 3)
        pdf.set_font("DejaVu", "B", 9)
        pdf.cell(62, 4.5, p.sku, align="C", new_x="LEFT", new_y="NEXT")
        pdf.set_font("DejaVu", "", 6.5)
        pdf.set_x(x + 4)
        pdf.cell(62, 3.5, p.name[:48], align="C")
        if p.gtin:
            pdf.barcode(x + 6, y + 13, "01" + p.gtin, w=58, h=15, gs1=True)
            text = f"(01) {p.gtin}"
        else:
            pdf.barcode(x + 8, y + 13, p.barcode or p.sku, w=54, h=15)
            text = p.barcode or p.sku
        pdf.set_xy(x + 4, y + 30)
        pdf.set_font("DejaVu", "", 6.5)
        pdf.cell(62, 3, text, align="C")
    return _pdf(pdf, "product-labels.pdf")
