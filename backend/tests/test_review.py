"""Things that once went wrong: each test says what a person using Stowline would expect to happen."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import pytest
from tests.conftest import *  # noqa
from tests.conftest import loc, make_product, make_user, make_wh, signed_in, Client, PASSWORD

def recv(c, wh, lines): return c.ok("post", "/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": lines})
def cust(c, **k): return c.ok("post", "/api/partners", json={"name": "Cust", "is_customer": True, "is_supplier": True, **k})
def order(c, cu, wh, p, qty, price=100):
    so = c.ok("post", "/api/sales-orders", json={"customer_id": cu["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": qty, "unit_price": price}]})
    return c.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "confirm"})
def world(c, qty=50, **k):
    wh = make_wh(c); p = make_product(c, "P", sale_price=100, **k); st = loc(c, wh["id"], "STOCK")
    recv(c, wh, [{"product_id": p["id"], "qty": qty, "unit_cost": 40, "location_id": st["id"]}])
    return wh, p, st, cust(c)
def shipped(c, qty=10):
    wh, p, st, cu = world(c); so = order(c, cu, wh, p, qty)
    c.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    sh = c.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={})
    c.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "shipped"})
    return wh, p, st, cu, so, sh

def test_01_expired_goods_are_not_picked_for_customers(admin):
    wh = make_wh(admin); p = make_product(admin, "MILK", tracking="lot", track_expiry=True); st = loc(admin, wh["id"], "STOCK")
    for code, d in (("OLD", -30), ("FRESH", 90)):
        recv(admin, wh, [{"product_id": p["id"], "qty": 5, "lot_code": code, "expiry_date": (date.today() + timedelta(days=d)).isoformat(), "location_id": st["id"]}])
    so = order(admin, cust(admin), wh, p, 5)
    assert [r["lot"] for r in so["reservations"]] == ["FRESH"]

@pytest.mark.parametrize("what", ["receipt", "issue", "adjust", "transfer"])
def test_02_person_limited_to_one_warehouse(admin, what):
    a, b = make_wh(admin), make_wh(admin, "CEB", "Cebu"); p = make_product(admin, "P"); st, rc = loc(admin, b["id"], "STOCK"), loc(admin, b["id"], "RCV")
    recv(admin, b, [{"product_id": p["id"], "qty": 9, "unit_cost": 1, "location_id": st["id"]}])
    w = make_user(admin, "warehouse"); uid = w.get("/api/session").json()["user"]["id"]
    admin.ok("patch", f"/api/users/{uid}", json={"warehouse_ids": [a["id"]]})
    ln = {"product_id": p["id"], "qty": 1}
    r = {"receipt": lambda: w.post("/api/operations/receipt", json={"warehouse_id": b["id"], "lines": [ln]}),
         "issue": lambda: w.post("/api/operations/issue", json={"warehouse_id": b["id"], "lines": [ln]}),
         "adjust": lambda: w.post("/api/operations/adjustment", json={"location_id": st["id"], "reason": "lost", "lines": [{"product_id": p["id"], "delta": -1}]}),
         "transfer": lambda: w.post("/api/operations/transfer", json={"lines": [{**ln, "from_location_id": st["id"], "to_location_id": rc["id"]}]})}[what]()
    assert r.status_code == 403, r.status_code

def test_03_cannot_credit_more_than_invoiced(admin):
    wh, p, st, cu, so, sh = shipped(admin)
    inv = admin.ok("post", "/api/invoices/from-order", json={"sales_order_id": so["id"]}); inv = admin.ok("post", f"/api/invoices/{inv['id']}/post")
    total = 0
    for _ in range(3):
        r = admin.post(f"/api/invoices/{inv['id']}/credit-note", json={"reason": "x", "lines": [{"invoice_line_id": inv["lines"][0]["id"], "qty": 10}]})
        if r.status_code == 200:
            q = admin.post(f"/api/invoices/{r.json()['id']}/post"); total += q.json().get("total", 0) if q.status_code == 200 else 0
    assert total <= inv["total"], f"invoiced {inv['total']}, credited {total}"

def test_04_cannot_return_more_than_shipped(admin):
    wh, p, st, cu, so, sh = shipped(admin); line = admin.ok("get", f"/api/sales-orders/{so['id']}")["lines"][0]["id"]
    body = {"kind": "customer", "sales_order_id": so["id"], "reason": "x", "lines": [{"product_id": p["id"], "qty": 10, "so_line_id": line}]}
    ids = [r.json()["id"] for r in [admin.post("/api/returns", json=body) for _ in range(2)] if r.status_code == 200]
    for i in ids: admin.post(f"/api/returns/{i}/process")
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] <= 50

def test_05_picked_order_can_still_be_cancelled(admin):
    wh, p, st, cu = world(admin); so = order(admin, cu, wh, p, 10)
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    r = [admin.post(f"/api/sales-orders/{so['id']}/action", json={"action": a}).status_code for a in ("cancel", "to_draft", "close", "unreserve")]
    assert 200 in r, r

def test_06_closing_part_shipped_order_frees_picked_goods(admin):
    wh, p, st, cu = world(admin); so = order(admin, cu, wh, p, 10)
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={}); line = so["lines"][0]["id"]
    sh = admin.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={"packages": [{"lines": [{"so_line_id": line, "qty": 4}]}]})
    admin.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "shipped"})
    admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "close"})
    assert sum(r["reserved"] for r in admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]) == 0

def test_07_supplier_return_takes_the_lot_named(admin):
    wh = make_wh(admin); p = make_product(admin, "L", tracking="lot"); st = loc(admin, wh["id"], "STOCK"); cu = cust(admin)
    for c in "AB": recv(admin, wh, [{"product_id": p["id"], "qty": 5, "lot_code": c, "unit_cost": 1, "location_id": st["id"]}])
    r = admin.ok("post", "/api/returns", json={"kind": "supplier", "partner_id": cu["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "lot_code": "B", "location_id": st["id"]}]})
    admin.ok("post", f"/api/returns/{r['id']}/process")
    assert [x["lot"] for x in admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]] == ["A"]

def test_08_warehouse_role_does_not_receive_costs(admin):
    wh = make_wh(admin); p = make_product(admin, "P"); s = cust(admin)
    po = admin.ok("post", "/api/purchase-orders", json={"supplier_id": s["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "unit_price": 777}]})
    w = make_user(admin, "warehouse"); r = w.get(f"/api/purchase-orders/{po['id']}")
    assert "777" not in r.text and "3885" not in w.get("/api/purchase-orders").text

def test_08b_po_pdf_costs_and_sales_role(admin):
    wh = make_wh(admin); p = make_product(admin, "P"); s = cust(admin)
    po = admin.ok("post", "/api/purchase-orders", json={"supplier_id": s["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "unit_price": 777}]})
    w = make_user(admin, "sales"); assert "777" not in w.get(f"/api/purchase-orders/{po['id']}").text

def test_09_temporary_password_must_be_changed_before_anything(admin):
    t = admin.ok("post", "/api/users", json={"email": "t@example.com", "name": "T", "role": "warehouse"})["temporary_password"]
    w = signed_in("t@example.com", t); assert w.get("/api/stock").status_code == 403

def test_10_password_change_signs_out_other_devices(admin):
    o = signed_in("admin@example.com"); admin.ok("post", "/api/auth/password", json={"current": PASSWORD, "new": "Another-horse-9"})
    assert o.get("/api/session").json()["user"] is None

def test_11_csv_export_is_safe_in_excel(admin):
    wh = make_wh(admin); p = make_product(admin, "P", name='=HYPERLINK("http://x","click")'); recv(admin, wh, [{"product_id": p["id"], "qty": 1, "unit_cost": 1}])
    assert ',"=HYPERLINK' not in admin.get("/api/stock?format=csv").text

def test_12_wrong_payment_can_be_corrected(admin):
    cu = cust(admin); pay = admin.ok("post", "/api/payments", json={"direction": "in", "partner_id": cu["id"], "amount": 500})
    r = [admin.delete(f"/api/payments/{pay['id']}").status_code] + [admin.post(f"/api/payments/{pay['id']}/{a}", json={}).status_code for a in ("void", "cancel", "reverse", "refund")]
    assert 200 in r, r

def test_13_money_received_in_advance_can_be_used_later(admin):
    cu = cust(admin); wh = make_wh(admin); p = make_product(admin, "P")
    pay = admin.ok("post", "/api/payments", json={"direction": "in", "partner_id": cu["id"], "amount": 100})
    inv = admin.ok("post", "/api/invoices", json={"customer_id": cu["id"], "lines": [{"description": "x", "qty": 1, "unit_price": 100}]}); admin.ok("post", f"/api/invoices/{inv['id']}/post")
    ag = admin.ok("get", "/api/aging")
    assert ag["totals"]["total"] == 0 or any(admin.post(f"/api/payments/{pay['id']}/{a}", json={"invoice_id": inv["id"], "amount": 100}).status_code == 200 for a in ("allocate", "apply"))

def test_14_many_orders_at_once_keep_stock_right(admin):
    wh, p, st, cu = world(admin, 30); cs = [signed_in("admin@example.com") for _ in range(8)]
    ids = [admin.ok("post", "/api/sales-orders", json={"customer_id": cu["id"], "warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "unit_price": 1}]})["id"] for _ in range(8)]
    with ThreadPoolExecutor(8) as ex: codes = list(ex.map(lambda t: t[0].post(f"/api/sales-orders/{t[1]}/action", json={"action": "confirm"}).status_code, zip(cs, ids)))
    row = admin.ok("get", f"/api/stock?product_id={p['id']}")["items"][0]; res = sum(admin.ok("get", f"/api/sales-orders/{i}")["lines"][0]["qty_reserved"] for i in ids)
    assert row["reserved"] == res <= 30 and set(codes) <= {200, 422}, (codes, row, res)

def test_15_receiving_and_issuing_at_once(admin):
    wh, p, st, cu = world(admin, 100); cs = [signed_in("admin@example.com") for _ in range(8)]
    def go(t):
        i, c = t
        return (c.post("/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5}]}) if i % 2 else
                c.post("/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "unit_cost": 60, "location_id": st["id"]}]})).status_code
    with ThreadPoolExecutor(8) as ex: codes = list(ex.map(go, enumerate(cs)))
    d = admin.ok("get", f"/api/products/{p['id']}"); lay = admin.ok("get", "/api/reports/ageing")["items"][0]
    print("INFO15", codes, "on hand", d["on_hand"], "cost layers", sum(b["qty"] for b in lay["buckets"]), "expected 100")
    assert codes == [200] * 8 and d["on_hand"] == 100 and sum(b["qty"] for b in lay["buckets"]) == 100

def test_16_two_products_in_opposite_order_do_not_crash(admin):
    wh = make_wh(admin); a, b = make_product(admin, "A"), make_product(admin, "B"); st = loc(admin, wh["id"], "STOCK")
    recv(admin, wh, [{"product_id": x["id"], "qty": 500, "unit_cost": 1, "location_id": st["id"]} for x in (a, b)]); cs = [signed_in("admin@example.com") for _ in range(8)]
    # separate kinds so the numbering lock does not serialise them
    def go(t):
        i, c = t; o = [a, b] if i % 2 else [b, a]; out = []
        for _ in range(6):
            try: out.append(c.post("/api/operations/issue", json={"warehouse_id": wh["id"], "kind": "scrap" if i % 2 else "issue", "lines": [{"product_id": x["id"], "qty": 1} for x in o]}).status_code)
            except Exception as e: out.append(type(e).__name__)
        return out
    with ThreadPoolExecutor(8) as ex: codes = sum(ex.map(go, enumerate(cs)), [])
    assert set(codes) == {200}, {c: codes.count(c) for c in set(codes)}

def test_17_invoice_edits_checked_and_bad_input_is_a_clear_message(admin):
    wh, p, st, cu, so, sh = shipped(admin); bad = []
    for m, u, j in (("post", f"/api/invoices/99999/post", None), ("post", f"/api/sales-orders/{so['id']}/pick", {"lines": [{"x": 1}]}),
                    ("post", "/api/transit", {"dest_warehouse_id": wh["id"], "lines": [{}]}), ("post", "/api/payments", {"direction": "in", "partner_id": cu["id"], "amount": 1e20}),
                    ("post", "/api/products", {"sku": "Z", "name": "Z", "uom_id": 1, "sale_price": 1e20}), ("post", "/api/partners", {"name": "a\x00b", "is_customer": True}),
                    ("post", "/api/operations/receipt", {"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": "NaN"}]})):
        try:
            r = getattr(admin, m)(u, json=j) if j is not None else getattr(admin, m)(u)
            if r.status_code >= 500: bad.append((u, r.status_code))
        except Exception as e: bad.append((u, str(j)[:50], type(e).__name__))
    assert not bad, bad

def test_18_sign_in_slow_down_cannot_be_dodged(admin):
    c = Client(); codes = [c.c.post("/api/auth/login", json={"email": "admin@example.com", "password": "bad"}).status_code for _ in range(10)]
    assert 429 in codes

def test_19_failed_count_uses_stock_at_count_time(admin):
    """Count 50, then 10 are sold before posting. Stock should end at 40, not go back to 50."""
    wh, p, st, cu = world(admin)
    c = admin.ok("post", "/api/counts", json={"warehouse_id": wh["id"]}); admin.ok("post", f"/api/counts/{c['id']}/entries", json={"lines": [{"id": c["lines"][0]["id"], "counted_qty": 50}]})
    admin.ok("post", f"/api/counts/{c['id']}/action", json={"action": "review"})
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 10}]})
    admin.ok("post", f"/api/counts/{c['id']}/action", json={"action": "post"})
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 40

def test_20_values_add_up_after_many_moves(admin):
    wh = make_wh(admin); p = make_product(admin, "F", costing_method="fifo")
    for i in range(7): recv(admin, wh, [{"product_id": p["id"], "qty": 3, "unit_cost": 10 / 3 + i}])
    for _ in range(5): admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 4}]})
    led = sum(m["value"] for m in admin.ok("get", f"/api/moves?product_id={p['id']}")["items"]); assert abs(led - admin.ok("get", f"/api/products/{p['id']}")["value"]) < 0.05
