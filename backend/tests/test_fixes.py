"""Undoing things: picking, waves, returns, payments, credit notes. And who sees what."""

from datetime import date, timedelta

from tests.conftest import loc, make_product, make_user, make_wh, signed_in
from tests.test_review import cust, order, recv, shipped, world


def test_unpick_puts_goods_back_where_they_came_from(admin):
    wh, p, st, cu = world(admin)
    so = order(admin, cu, wh, p, 10)
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    sh = admin.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={})
    out = admin.ok("post", f"/api/sales-orders/{so['id']}/unpick")
    assert out["status"] == "confirmed" and out["put_back"] == [f"10 pc P to {st['warehouse'] if 'warehouse' in st else 'MNL'}/STOCK"]
    line = out["lines"][0]
    assert line["qty_picked"] == 0 and line["qty_reserved"] == 10
    rows = admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]
    assert [(r["location"], r["qty"], r["reserved"]) for r in rows] == [("MNL/STOCK", 50, 10)]
    assert admin.ok("get", f"/api/sales-orders/{so['id']}")["shipments"][0]["status"] == "cancelled"
    # the cancelled shipment can't go out any more, and the order can be picked and shipped again
    assert admin.post(f"/api/shipments/{sh['id']}/status", json={"status": "shipped"}).status_code == 409
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    sh = admin.ok("post", f"/api/sales-orders/{so['id']}/shipments", json={})
    admin.ok("post", f"/api/shipments/{sh['id']}/status", json={"status": "shipped"})
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 40


def test_cancelling_a_picked_order_empties_the_packing_area(admin):
    wh, p, st, cu = world(admin)
    so = order(admin, cu, wh, p, 10)
    admin.ok("post", f"/api/sales-orders/{so['id']}/pick", json={})
    out = admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "cancel"})
    assert out["status"] == "cancelled" and len(out["put_back"]) == 1
    rows = admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]
    assert [(r["location"], r["qty"], r["reserved"]) for r in rows] == [("MNL/STOCK", 50, 0)]


def test_a_lot_that_expires_while_held_is_swapped(admin, db):
    from sqlalchemy import text
    wh = make_wh(admin)
    p = make_product(admin, "MILK", tracking="lot", track_expiry=True)
    st = loc(admin, wh["id"], "STOCK")
    for code, days in (("SOON", 1), ("LATER", 90)):
        recv(admin, wh, [{"product_id": p["id"], "qty": 5, "lot_code": code, "location_id": st["id"],
                          "expiry_date": (date.today() + timedelta(days=days)).isoformat()}])
    so = order(admin, cust(admin), wh, p, 5)
    assert [r["lot"] for r in so["reservations"]] == ["SOON"]
    db.execute(text("UPDATE lots SET expiry_date = current_date - 1 WHERE code = 'SOON'"))
    db.commit()
    r = admin.post(f"/api/sales-orders/{so['id']}/pick", json={})
    assert r.status_code == 422 and "expired" in r.json()["detail"]
    so = admin.ok("post", f"/api/sales-orders/{so['id']}/action", json={"action": "reserve"})
    assert [r["lot"] for r in so["reservations"]] == ["LATER"]
    # an expired lot can still be thrown away
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "kind": "scrap", "lines": [{"product_id": p["id"], "qty": 5}]})


def test_wave_can_be_cancelled(admin):
    wh, p, _st, cu = world(admin)
    so = order(admin, cu, wh, p, 10)
    w = admin.ok("post", "/api/waves", json={"warehouse_id": wh["id"], "order_ids": [so["id"]]})
    assert admin.ok("post", f"/api/waves/{w['id']}/cancel")["status"] == "cancelled"
    assert admin.post(f"/api/waves/{w['id']}/pick").status_code == 409
    admin.ok("post", "/api/waves", json={"warehouse_id": wh["id"], "order_ids": [so["id"]]})


def test_second_open_return_is_refused_until_the_first_is_cancelled(admin):
    _wh, p, _st, _cu, so, _sh = shipped(admin)
    line = admin.ok("get", f"/api/sales-orders/{so['id']}")["lines"][0]["id"]
    body = {"kind": "customer", "sales_order_id": so["id"], "reason": "x", "lines": [{"product_id": p["id"], "qty": 10, "so_line_id": line}]}
    first = admin.ok("post", "/api/returns", json=body)
    assert admin.post("/api/returns", json=body).status_code == 422
    assert admin.ok("post", f"/api/returns/{first['id']}/cancel")["status"] == "cancelled"
    admin.ok("post", "/api/returns", json=body)


def _invoice(c, cu, amount):
    inv = c.ok("post", "/api/invoices", json={"customer_id": cu["id"], "prices_include_tax": True,
                                              "lines": [{"description": "Work", "qty": 1, "unit_price": amount}]})
    return c.ok("post", f"/api/invoices/{inv['id']}/post")


def test_void_and_reuse_payments(admin):
    cu = cust(admin)
    inv = _invoice(admin, cu, 100)
    pay = admin.ok("post", "/api/payments", json={"direction": "in", "partner_id": cu["id"], "amount": 150})
    assert pay["unallocated"] == 50 and admin.ok("get", f"/api/invoices/{inv['id']}")["status"] == "paid"
    assert admin.ok("get", "/api/aging")["totals"]["total"] == -50  # we owe them 50
    second = _invoice(admin, cu, 80)
    pay = admin.ok("post", f"/api/payments/{pay['id']}/allocate", json={})
    assert pay["unallocated"] == 0 and admin.ok("get", f"/api/invoices/{second['id']}")["open"] == 30
    assert admin.post(f"/api/payments/{pay['id']}/allocate", json={}).status_code == 409
    pay = admin.ok("post", f"/api/payments/{pay['id']}/void", json={"reason": "Typed twice"})
    assert pay["voided_at"] and pay["unallocated"] == 0
    assert admin.ok("get", f"/api/invoices/{inv['id']}")["open"] == 100
    assert admin.ok("get", "/api/aging")["totals"]["total"] == 180
    assert admin.post(f"/api/payments/{pay['id']}/void", json={}).status_code == 409
    assert admin.post("/api/payments", json={"direction": "in", "partner_id": cu["id"], "amount": 1.005}).status_code == 422


def test_draft_credit_note_cannot_grow_past_the_invoice(admin):
    cu = cust(admin)
    inv = _invoice(admin, cu, 100)
    cn = admin.ok("post", f"/api/invoices/{inv['id']}/credit-note", json={"reason": "Late"})
    ln = cn["lines"][0]
    change = {"id": ln["id"], "description": ln["description"], "qty": 1, "unit_price": 900}
    assert admin.patch(f"/api/invoices/{cn['id']}", json={"lines": [change]}).status_code == 409
    assert admin.patch(f"/api/invoices/{cn['id']}", json={"lines": [{**change, "id": None}]}).status_code == 422
    admin.ok("patch", f"/api/invoices/{cn['id']}", json={"lines": [{**change, "unit_price": 25}]})
    admin.ok("post", f"/api/invoices/{cn['id']}/post")
    assert admin.ok("get", f"/api/invoices/{inv['id']}")["open"] == 75


def test_buyer_sees_prices_and_warehouse_sees_quantities(admin):
    wh = make_wh(admin)
    p = make_product(admin, "P")
    s = cust(admin)
    po = admin.ok("post", "/api/purchase-orders", json={"supplier_id": s["id"], "warehouse_id": wh["id"],
                                                        "lines": [{"product_id": p["id"], "qty": 5, "unit_price": 777}]})
    seen = make_user(admin, "warehouse").ok("get", f"/api/purchase-orders/{po['id']}")
    assert seen["prices_hidden"] and seen["lines"][0]["qty_base"] == 5 and seen["lines"][0]["unit_price"] is None
    assert make_user(admin, "purchasing").ok("get", f"/api/purchase-orders/{po['id']}")["lines"][0]["unit_price"] == 777


def test_import_reports_bad_rows_instead_of_failing(admin):
    make_wh(admin, "MAIN", "Main")
    text = "warehouse,code,name,role,zone,barcode,pick_sequence\nMAIN,A-1,,storage,A,DUP,1\nMAIN,A-2,,storage,A,DUP,2\nMAIN,A-3,,storage,A,,abc\n"
    out = admin.ok("post", "/api/import/locations", json={"csv": text, "dry_run": True})
    assert [e["row"] for e in out["errors"]] == [3, 4] and "already used" in out["errors"][0]["error"]


def test_temporary_password_only_opens_the_password_page(admin):
    temp = admin.ok("post", "/api/users", json={"email": "t@example.com", "name": "T", "role": "sales"})["temporary_password"]
    c = signed_in("t@example.com", temp)
    assert c.get("/api/partners").status_code == 403
    c.ok("post", "/api/auth/password", json={"current": temp, "new": "Fresh-horse-10"})
    assert c.get("/api/partners").status_code == 200
