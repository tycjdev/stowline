import hashlib
import hmac
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

from stowline import gs1
from tests.conftest import Client, loc, make_product, make_user, make_wh

TODAY = date.today()


def partner(c, name, customer=False, supplier=False, **kw):
    return c.ok("post", "/api/partners", json={"name": name, "is_customer": customer, "is_supplier": supplier, **kw})


def vat(c, name="VAT 12%"):
    return next(t["id"] for t in c.get("/api/taxes").json() if t["name"] == name)


def setup_world(c, include_tax=False):
    c.ok("patch", "/api/settings", json={"prices_include_tax": include_tax, "gs1_company_prefix": "4801234"})
    wh = make_wh(c)
    sup = partner(c, "Northbuild Supply", supplier=True, payment_terms_days=30)
    cust = partner(c, "Mabuhay Mart", customer=True, billing_address="12 Rizal Ave\nManila", shipping_address="Warehouse 3, Pasig")
    p = make_product(c, "CEM-40", name="Cement 40 kg", standard_cost=200, sale_price=300, weight_kg=40)
    return wh, sup, cust, p


def stock_in(c, wh, p, qty=100, cost=200):
    c.ok("post", "/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": qty, "unit_cost": cost}]})


# ---------------------------------------------------------------- purchasing


def test_purchase_order_approval_receive_bill_match_pay(admin):
    wh, sup, _cust, p = setup_world(admin)
    admin.ok("patch", "/api/settings", json={"po_approval_limit": 10000})
    buyer = make_user(admin, "purchasing")
    po = buyer.ok("post", "/api/purchase-orders", json={"supplier_id": sup["id"], "warehouse_id": wh["id"], "incoterm": "FOB",
                                                       "incoterm_place": "Manila port", "lines": [{"product_id": p["id"], "qty": 100, "unit_price": 210}]})
    assert po["number"] == "PO-00001" and po["status"] == "draft"
    assert po["subtotal"] == 21000 and po["tax_total"] == 2520 and po["total"] == 23520  # 12% VAT on top
    po = buyer.ok("post", f"/api/purchase-orders/{po['id']}/action", json={"action": "submit"})
    assert po["status"] == "to_approve"  # over the 10,000 limit
    assert buyer.post(f"/api/purchase-orders/{po['id']}/action", json={"action": "approve"}).status_code == 403
    r = buyer.post(f"/api/purchase-orders/{po['id']}/receive", json={"lines": [{"po_line_id": po["lines"][0]["id"], "qty": 1}]})
    assert r.status_code == 409  # not approved yet
    po = admin.ok("post", f"/api/purchase-orders/{po['id']}/action", json={"action": "approve"})
    po = buyer.ok("post", f"/api/purchase-orders/{po['id']}/action", json={"action": "send"})
    assert po["status"] == "sent"
    pdf = buyer.get(f"/api/documents/purchase-order/{po['id']}.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and len(pdf.content) > 5000
    line = po["lines"][0]
    out = buyer.ok("post", f"/api/purchase-orders/{po['id']}/receive", json={"reference": "ASN-778", "lines": [{"po_line_id": line["id"], "qty": 60}]})
    assert out["purchase_order"]["status"] == "partial" and out["purchase_order"]["lines"][0]["qty_received"] == 60
    r = buyer.post(f"/api/purchase-orders/{po['id']}/receive", json={"lines": [{"po_line_id": line["id"], "qty": 41}]})
    assert r.status_code == 422 and "more than the 100 ordered" in r.json()["detail"]
    # received at the order price, net of tax
    prod = admin.ok("get", f"/api/products/{p['id']}")
    assert prod["avg_cost"] == 210 and prod["on_hand"] == 60
    # bill from the PO: only what was received; billed at a higher price -> held for the variance
    bill = buyer.ok("post", "/api/bills", json={"purchase_order_id": po["id"], "supplier_invoice_no": "NB-5521"})
    assert bill["lines"][0]["qty"] == 60 and bill["status"] == "draft" and bill["number"] is None
    bill = buyer.ok("patch", f"/api/bills/{bill['id']}", json={"lines": [{**{k: bill["lines"][0][k] for k in ("product_id", "qty", "tax_id", "po_line_id")}, "unit_price": 230}]})
    bill = buyer.ok("post", f"/api/bills/{bill['id']}/post")
    assert bill["number"] == f"BILL-{TODAY.year}-00001" and bill["match_status"] == "variance" and bill["on_hold"]
    assert any("billed at 230" in n for n in bill["match_notes"])
    assert bill["due_date"] == date.fromordinal(TODAY.toordinal() + 30).isoformat()
    r = buyer.post("/api/payments", json={"direction": "out", "partner_id": sup["id"], "amount": 1000,
                                          "allocations": [{"bill_id": bill["id"], "amount": 1000}]})
    assert r.status_code == 409 and "on hold" in r.json()["detail"]
    assert buyer.post(f"/api/bills/{bill['id']}/release").status_code == 403
    admin.ok("post", f"/api/bills/{bill['id']}/release")
    pay = buyer.ok("post", "/api/payments", json={"direction": "out", "partner_id": sup["id"], "amount": 5000, "method": "bank"})
    assert pay["number"] == "PAY-00001" and pay["unallocated"] == 0
    bill = admin.ok("get", f"/api/bills/{bill['id']}")
    assert bill["status"] == "partial" and bill["amount_paid"] == 5000
    assert bill["match"][0]["received"] == 60 and bill["match"][0]["billed_now"] == 60
    # a second bill for the same lines is a three-way mismatch: billed more than received
    b2 = buyer.ok("post", "/api/bills", json={"supplier_id": sup["id"], "purchase_order_id": po["id"], "supplier_invoice_no": "NB-5522",
                                              "lines": [{"po_line_id": line["id"], "qty": 10, "unit_price": 210}]})
    b2 = buyer.ok("post", f"/api/bills/{b2['id']}/post")
    assert b2["on_hold"] and any("only 60 received" in n for n in b2["match_notes"])
    dup = buyer.post("/api/bills", json={"supplier_id": sup["id"], "supplier_invoice_no": "NB-5522", "lines": [{"description": "x", "qty": 1, "unit_price": 1}]})
    assert dup.status_code == 409
    aging = admin.ok("get", "/api/aging?side=payable")
    assert aging["items"][0]["partner"] == "Northbuild Supply" and aging["totals"]["current"] > 0


def test_landed_cost_raises_cost_of_stock(admin):
    wh, _sup, _c, p = setup_world(admin)
    p2 = make_product(admin, "PVC", standard_cost=100, weight_kg=10)
    op = admin.ok("post", "/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [
        {"product_id": p["id"], "qty": 10, "unit_cost": 200}, {"product_id": p2["id"], "qty": 20, "unit_cost": 100}]})
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5}]})
    lc = admin.ok("post", "/api/landed-costs", json={"operation_id": op["id"], "description": "Freight Manila-Cebu", "amount": 800,
                                                     "split_by": "value"})
    a = {x["sku"]: x for x in lc["allocation"]}
    assert a["CEM-40"]["amount"] == 400 and a["PVC"]["amount"] == 400  # 2000 and 2000 of value
    assert a["CEM-40"]["to_stock"] == 200 and a["CEM-40"]["to_cost_of_sales"] == 200  # half already sold
    assert admin.ok("get", f"/api/products/{p['id']}")["value"] == 5 * 240
    assert admin.ok("get", f"/api/products/{p2['id']}")["value"] == 2400


# ---------------------------------------------------------------- sales to cash


def test_order_reserve_wave_pick_pack_ship_invoice_pay_credit(admin):
    wh, _sup, cust, p = setup_world(admin)
    stock_in(admin, wh, p, 30)
    sales = make_user(admin, "sales")
    staff = make_user(admin, "warehouse")
    so = sales.ok("post", "/api/sales-orders", json={"customer_id": cust["id"], "warehouse_id": wh["id"], "customer_ref": "MM-PO-9",
                                                    "lines": [{"product_id": p["id"], "qty": 40, "discount_pct": 10}]})
    assert so["number"] == "SO-00001" and so["ship_to"] == "Warehouse 3, Pasig"
    assert so["lines"][0]["unit_price"] == 300 and so["subtotal"] == 10800 and so["tax_total"] == 1296
    so = sales.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "confirm"})
    assert so["status"] == "confirmed" and so["lines"][0]["qty_reserved"] == 30 and so["lines"][0]["qty_backorder"] == 10
    assert "on backorder" in so["warnings"][0]
    # reserved stock is no longer available to others
    r = admin.post("/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1}]})
    assert r.status_code == 422
    stock_in(admin, wh, p, 20)
    so = sales.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "reserve"})
    assert so["lines"][0]["qty_reserved"] == 40 and so["lines"][0]["qty_backorder"] == 0
    wave = staff.ok("post", "/api/waves", json={"warehouse_id": wh["id"], "order_ids": [so["id"]]})
    assert wave["number"] == "WAVE-0001" and wave["to_pick"] == 2
    assert staff.get(f"/api/documents/pick-list.pdf?wave_id={wave['id']}").content[:4] == b"%PDF"
    wave = staff.ok("post", f"/api/waves/{wave['id']}/pick")
    assert wave["status"] == "done" and all(r["picked"] for r in wave["pick_list"])
    rows = admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]
    assert [(r["location"], r["qty"], r["available"]) for r in rows] == [("MNL/PACK", 40, 0), ("MNL/RCV", 10, 10)]
    carrier = admin.ok("post", "/api/carriers", json={"name": "FastFreight", "tracking_url": "https://track.example/{tracking}"})
    sh = staff.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={"carrier_id": carrier["id"], "tracking_number": "FF123",
                                                                          "packages": [{"lines": [{"so_line_id": so["lines"][0]["id"], "qty": 25}]},
                                                                                       {"kind": "pallet"}]})
    assert sh["number"] == "SHP-00001" and sh["packages"] == 2 and sh["status"] == "ready"
    ssccs = [pk["sscc"] for pk in sh["package_list"]]
    assert all(len(x) == 18 and gs1.valid_sscc(x) and x.startswith("04801234") for x in ssccs) and ssccs[0] != ssccs[1]
    assert sh["package_list"][0]["weight_kg"] == 1000 and sh["tracking_url"] == "https://track.example/FF123"
    for kind in ("delivery-slip", "delivery-receipt", "shipping-labels"):
        r = staff.get(f"/api/documents/{kind}/{sh['id']}.pdf")
        assert r.status_code == 200 and r.content[:4] == b"%PDF", kind
    sh = sales.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "shipped"})
    so = admin.ok("get", f"/api/sales-orders/{so['id']}")
    assert so["status"] == "shipped" and so["lines"][0]["qty_shipped"] == 40
    sh = sales.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "delivered", "received_by": "R. Dela Cruz"})
    assert sh["status"] == "delivered" and sh["received_by"] == "R. Dela Cruz"
    assert sales.post(f"/api/shipments/{sh['id']}/status", json={"status": "ready"}).status_code == 409
    # the ledger shows pick and shipment
    kinds = {m["kind"] for m in admin.ok("get", f"/api/moves?product_id={p['id']}")["items"]}
    assert {"receipt", "pick", "shipment"} <= kinds
    # invoice the shipment; posting gives the number
    inv = sales.ok("post", "/api/invoices/from-order", json={"shipment_id": sh["id"]})
    assert inv["status"] == "draft" and inv["number"] is None and inv["total"] == 12096 and inv["customer_ref"] == "MM-PO-9"
    assert sales.get(f"/api/documents/invoice/{inv['id']}.pdf").content[:4] == b"%PDF"
    inv = sales.ok("post", f"/api/invoices/{inv['id']}/post")
    assert inv["number"] == f"INV-{TODAY.year}-00001" and inv["status"] == "posted"
    assert sales.patch(f"/api/invoices/{inv['id']}", json={"notes": "x"}).status_code == 409
    assert sales.delete(f"/api/invoices/{inv['id']}").status_code == 409
    again = sales.post("/api/invoices/from-order", json={"sales_order_id": so["id"]})
    assert again.status_code == 409  # all invoiced
    pay = sales.ok("post", "/api/payments", json={"direction": "in", "partner_id": cust["id"], "amount": 5000, "method": "bank", "reference": "BDO-1"})
    assert pay["allocations"][0]["invoice_id"] == inv["id"]
    inv = admin.ok("get", f"/api/invoices/{inv['id']}")
    assert inv["status"] == "partial" and inv["open"] == 7096
    # credit 5 bags; it is set against the invoice
    cn = sales.ok("post", f"/api/invoices/{inv['id']}/credit-note", json={"reason": "5 bags torn on arrival",
                                                                         "lines": [{"invoice_line_id": inv["lines"][0]["id"], "qty": 5}]})
    assert cn["kind"] == "credit_note" and cn["total"] == 1512
    cn = sales.ok("post", f"/api/invoices/{cn['id']}/post")
    assert cn["number"] == f"CN-{TODAY.year}-00001" and cn["status"] == "paid"
    inv = admin.ok("get", f"/api/invoices/{inv['id']}")
    assert inv["open"] == 7096 - 1512 and inv["credit_notes"][0]["number"] == cn["number"]
    assert admin.ok("get", f"/api/sales-orders/{so['id']}")["lines"][0]["qty_invoiced"] == 35
    aging = admin.ok("get", "/api/aging")
    assert aging["items"][0]["total"] == 7096 - 1512
    rep = admin.ok("get", "/api/reports/sales")
    assert rep["items"][0]["net"] == 10800 - 1350


def test_tax_inclusive_prices_reverse_charge_and_foreign_currency(admin):
    wh, _sup, cust, p = setup_world(admin, include_tax=True)
    admin.ok("post", "/api/currencies", json={"code": "USD", "rate": 56})
    rc = admin.ok("post", "/api/taxes", json={"name": "Reverse charge", "kind": "reverse_charge", "rate": 12,
                                              "note": "Reverse charge: the customer accounts for the VAT."})
    assert rc["rate"] == 0  # only standard and reduced taxes carry a rate
    exempt = vat(admin, "VAT-exempt")
    inv = admin.ok("post", "/api/invoices", json={"customer_id": cust["id"], "lines": [
        {"description": "Consulting", "qty": 1, "unit_price": 1120},
        {"description": "Books", "qty": 2, "unit_price": 100, "tax_id": exempt}]})
    assert inv["prices_include_tax"] and inv["total"] == 1320 and inv["tax_total"] == 120 and inv["subtotal"] == 1200
    foreign = partner(admin, "Pacific Imports LLC", customer=True, currency="USD", tax_id_default=rc["id"])
    inv2 = admin.ok("post", "/api/invoices", json={"customer_id": foreign["id"], "prices_include_tax": False,
                                                   "lines": [{"product_id": p["id"], "qty": 10, "unit_price": 6}]})
    assert inv2["currency"] == "USD" and inv2["fx_rate"] == 56 and inv2["tax_total"] == 0 and inv2["total"] == 60
    assert inv2["lines"][0]["tax_name"] == "Reverse charge"
    pdf = admin.get(f"/api/documents/invoice/{inv2['id']}.pdf")
    assert pdf.status_code == 200
    inv2 = admin.ok("post", f"/api/invoices/{inv2['id']}/post")
    # a USD payment settles the USD invoice; aging is in the base currency
    admin.ok("post", "/api/payments", json={"direction": "in", "partner_id": foreign["id"], "amount": 20, "currency": "USD"})
    row = next(r for r in admin.ok("get", "/api/aging")["items"] if r["partner"] == "Pacific Imports LLC")
    assert row["total"] == 40 * 56


def test_invoice_numbers_have_no_gaps(admin):
    _wh, _sup, cust, _p = setup_world(admin)
    ids = [admin.ok("post", "/api/invoices", json={"customer_id": cust["id"], "lines": [{"description": f"Line {i}", "qty": 1, "unit_price": 10}]})["id"]
           for i in range(4)]
    admin.ok("delete", f"/api/invoices/{ids[1]}")  # a deleted draft never took a number
    from concurrent.futures import ThreadPoolExecutor
    from tests.conftest import signed_in
    clients = [signed_in("admin@example.com") for _ in range(3)]
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(lambda pair: pair[0].ok("post", f"/api/invoices/{pair[1]}/post"), zip(clients, [ids[0], ids[2], ids[3]], strict=True)))
    nums = sorted(admin.ok("get", f"/api/invoices/{i}")["number"] for i in (ids[0], ids[2], ids[3]))
    assert nums == [f"INV-{TODAY.year}-0000{n}" for n in (1, 2, 3)]
    admin.ok("patch", "/api/doc-series/INV", json={"prefix": "SI-{YY}-", "padding": 6})
    assert admin.patch("/api/doc-series/INV", json={"next_number": 2}).status_code == 422  # never backwards
    i5 = admin.ok("post", "/api/invoices", json={"customer_id": cust["id"], "lines": [{"description": "x", "qty": 1, "unit_price": 1}]})
    assert admin.ok("post", f"/api/invoices/{i5['id']}/post")["number"] == f"SI-{TODAY.year % 100:02d}-000004"


def test_credit_limit(admin):
    wh, _sup, cust, p = setup_world(admin)
    admin.ok("patch", f"/api/partners/{cust['id']}", json={"credit_limit": 1000})
    stock_in(admin, wh, p)
    sales = make_user(admin, "sales")
    so = sales.ok("post", "/api/sales-orders", json={"customer_id": cust["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 10}]})
    r = sales.post(f"/api/sales-orders/{so['id']}/action", json={"action": "confirm"})
    assert r.status_code == 409 and "credit limit" in r.json()["detail"]
    assert admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "confirm", "force": True})["status"] == "confirmed"
    so = admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "cancel"})
    assert so["status"] == "cancelled" and admin.ok("get", f"/api/stock?product_id={p['id']}")["items"][0]["available"] == 100


# ---------------------------------------------------------------- returns, counts, transit


def test_customer_and_supplier_returns(admin):
    wh, _sup, cust, p = setup_world(admin)
    stock_in(admin, wh, p, 10)
    so = admin.ok("post", "/api/sales-orders", json={"customer_id": cust["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 6}]})
    admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "confirm"})
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    sh = admin.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={})
    admin.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "shipped"})
    inv = admin.ok("post", "/api/invoices/from-order", json={"sales_order_id": so["id"]})
    inv = admin.ok("post", f"/api/invoices/{inv['id']}/post")
    ln = so["lines"][0]["id"]
    r = admin.post("/api/returns", json={"kind": "customer", "sales_order_id": so["id"], "lines": [{"product_id": p["id"], "qty": 7, "so_line_id": ln}]})
    assert r.status_code == 422
    rma = admin.ok("post", "/api/returns", json={"kind": "customer", "sales_order_id": so["id"], "reason": "Wrong item", "lines": [
        {"product_id": p["id"], "qty": 2, "so_line_id": ln, "disposition": "restock"},
        {"product_id": p["id"], "qty": 1, "so_line_id": ln, "disposition": "scrap"}]})
    assert rma["number"] == "RMA-00001"
    rma = admin.ok("post", f"/api/returns/{rma['id']}/process")
    assert rma["status"] == "done"
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 4 + 2
    cn = admin.ok("post", f"/api/invoices/{inv['id']}/credit-note", json={"reason": f"Return {rma['number']}", "return_id": rma["id"],
                                                                         "lines": [{"invoice_line_id": inv["lines"][0]["id"], "qty": 3}]})
    assert cn["lines"][0]["qty"] == 3
    out = admin.ok("post", "/api/returns", json={"kind": "supplier", "partner_id": _sup["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1}]})
    admin.ok("post", f"/api/returns/{out['id']}/process")
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 5


def test_blind_count_session(admin):
    wh, _sup, _c, p = setup_world(admin)
    stock_in(admin, wh, p, 50)
    other = make_product(admin, "FOUND")
    staff = make_user(admin, "warehouse")
    c = staff.ok("post", "/api/counts", json={"warehouse_id": wh["id"], "blind": True})
    assert c["number"] == "CNT-0001" and c["lines_total"] == 1
    seen = staff.ok("get", f"/api/counts/{c['id']}")
    assert "expected_qty" not in seen["lines"][0]  # blind
    rcv = loc(admin, wh["id"], "RCV")
    staff.ok("post", f"/api/counts/{c['id']}/entries", json={"lines": [{"id": c["lines"][0]["id"], "counted_qty": 47},
                                                                     {"location_id": rcv["id"], "product_id": other["id"], "counted_qty": 3}]})
    assert staff.post(f"/api/counts/{c['id']}/action", json={"action": "post"}).status_code == 409  # review first
    staff.ok("post", f"/api/counts/{c['id']}/action", json={"action": "review"})
    c = staff.ok("post", f"/api/counts/{c['id']}/action", json={"action": "post"})
    assert c["status"] == "posted"
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 47 and admin.ok("get", f"/api/products/{other['id']}")["on_hand"] == 3
    assert staff.get(f"/api/documents/count-sheet/{c['id']}.pdf").status_code == 200


def test_transfer_through_in_transit(admin):
    wh, _sup, _c, p = setup_world(admin)
    ceb = make_wh(admin, "CEB", "Cebu Hub")
    stock_in(admin, wh, p, 20)
    rcv = loc(admin, wh["id"], "RCV")
    op = admin.ok("post", "/api/transit", json={"dest_warehouse_id": ceb["id"], "reference": "Truck 7",
                                                "lines": [{"product_id": p["id"], "qty": 8, "from_location_id": rcv["id"]}]})
    assert op["status"] == "in_transit" and op["moves"][0]["to"] == "In transit"
    prod = admin.ok("get", f"/api/products/{p['id']}")
    assert prod["on_hand"] == 20 and prod["value"] == 4000  # still ours, still valued
    assert [w["code"] for w in prod["by_warehouse"]] == ["MNL"]
    assert len(admin.ok("get", "/api/transit")) == 1
    assert "In transit" in [w["warehouse"] for w in admin.ok("get", "/api/dashboard")["value_by_warehouse"]]
    rec = admin.ok("post", f"/api/transit/{op['id']}/receive", json={})
    assert rec["moves"][0]["to"] == "CEB/RCV"
    assert admin.ok("get", "/api/transit") == []
    assert {w["code"]: w["qty"] for w in admin.ok("get", f"/api/products/{p['id']}")["by_warehouse"]} == {"CEB": 8, "MNL": 12}


# ---------------------------------------------------------------- integrations


class Catcher(BaseHTTPRequestHandler):
    got: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Catcher.got.append((dict(self.headers), body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def test_api_keys_and_webhooks(admin):
    wh, _sup, cust, p = setup_world(admin)
    key = admin.ok("post", "/api/api-keys", json={"name": "Shop sync", "role": "sales"})
    secret = key["key"]
    api = Client()
    h = {"Authorization": f"Bearer {secret}"}
    assert api.c.get("/api/products", headers=h).status_code == 200
    r = api.c.post("/api/sales-orders", headers=h, json={"customer_id": cust["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1}]})
    assert r.status_code == 200  # no CSRF token needed with a key
    assert api.c.post("/api/products", headers=h, json={"sku": "X", "name": "X", "uom_id": 1}).status_code == 403  # sales role
    assert all(u["email"] != f"api-{key['prefix']}@keys.stowline.invalid" for u in admin.ok("get", "/api/users"))
    log = admin.ok("get", "/api/audit")["items"]
    assert any(e["user"] == "API: Shop sync" for e in log)
    admin.ok("delete", f"/api/api-keys/{key['id']}")
    assert api.c.get("/api/products", headers=h).status_code == 401

    srv = HTTPServer(("127.0.0.1", 0), Catcher)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    hook = admin.ok("post", "/api/webhooks", json={"url": f"http://127.0.0.1:{srv.server_port}/in", "events": ["sales_order.confirmed"]})
    so = admin.ok("post", "/api/sales-orders", json={"customer_id": cust["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1}]})
    admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "confirm"})
    from stowline.events import deliver_due
    assert deliver_due() == 1
    headers, body = Catcher.got[-1]
    assert headers["X-Stowline-Event"] == "sales_order.confirmed"
    assert headers["X-Stowline-Signature"] == "sha256=" + hmac.new(hook["secret"].encode(), body, hashlib.sha256).hexdigest()
    assert json.loads(body)["data"]["number"] == so["number"]
    out = admin.ok("post", f"/api/webhooks/{hook['id']}/test")
    assert out["deliveries"][0]["event"] == "ping" and out["deliveries"][0]["status"] == "sent"
    srv.shutdown()


def test_csv_import(admin):
    make_wh(admin, "MAIN", "Main")
    csv_text = ("sku,name,category,unit,gtin,tracking,standard_cost,reorder_point\n"
                f"BOLT-M8,Hex bolt M8,Hardware,H87,{gs1.with_check_digit('480123400001')},none,2.5,100\n"
                "NUT-M8,Nut M8,Hardware,pc,,lot,0.5,\n")
    r = admin.ok("post", "/api/import/products", json={"csv": csv_text, "dry_run": True})
    assert r == {"ok": True, "dry_run": True, "created": 2, "updated": 0, "errors": []}
    assert admin.ok("get", "/api/products?q=BOLT")["total"] == 0  # dry run saved nothing
    bad = admin.ok("post", "/api/import/products", json={"csv": csv_text + "X1,,Hardware,H87\n", "dry_run": False})
    assert not bad["ok"] and bad["errors"][0]["row"] == 4 and admin.ok("get", "/api/products?q=BOLT")["total"] == 0
    assert admin.ok("post", "/api/import/products", json={"csv": csv_text, "dry_run": False})["created"] == 2
    stock = "sku;warehouse;location;qty;unit_cost;lot\nBOLT-M8;MAIN;STOCK;1200;2.4;\nNUT-M8;MAIN;STOCK;500;0.5;L-1\n"
    assert admin.ok("post", "/api/import/opening_stock", json={"csv": stock, "dry_run": False})["created"] == 2
    assert admin.ok("get", "/api/products?q=BOLT")["items"][0]["on_hand"] == 1200
    assert "sku,name" in admin.get("/api/import/products/template.csv").text


def test_reports_and_labels_respond(admin):
    wh, _sup, _c, p = setup_world(admin)
    stock_in(admin, wh, p, 30)
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 10}]})
    mv = admin.ok("get", "/api/reports/movements")
    assert mv["items"][0]["received"] == 30 and mv["items"][0]["issued"] == -10 and mv["items"][0]["closing"] == 20
    assert admin.ok("get", "/api/reports/turnover")["items"][0]["cost_of_goods_out"] == 2000
    assert admin.ok("get", "/api/reports/abc")["items"][0]["class"] == "A"
    assert admin.ok("get", "/api/reports/ageing")["items"][0]["buckets"][0]["qty"] == 20
    assert admin.ok("get", "/api/reports/slow-movers")["items"]
    for url in ("/api/reports/movements?format=csv", "/api/reports/abc?format=csv"):
        assert admin.get(url).status_code == 200
    assert admin.get(f"/api/documents/location-labels.pdf?warehouse_id={wh['id']}").content[:4] == b"%PDF"
    assert admin.get(f"/api/documents/product-labels.pdf?product_ids={p['id']}&copies=3").content[:4] == b"%PDF"


def test_low_stock_webhook_event(admin, db):
    from stowline.models import WebhookDelivery
    wh = make_wh(admin)
    p = make_product(admin, "LOW-1", reorder_point=10)
    admin.ok("post", "/api/webhooks", json={"url": "https://example.com/hook", "events": ["stock.low"]})
    stock_in(admin, wh, p, qty=50)
    assert not db.query(WebhookDelivery).filter_by(event="stock.low").count()
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 42}]})
    d = db.query(WebhookDelivery).filter_by(event="stock.low").one()
    assert d.payload["data"]["sku"] == "LOW-1" and d.payload["data"]["on_hand"].startswith("8")
