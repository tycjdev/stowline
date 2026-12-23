from datetime import date, timedelta

from haulbook import gs1
from tests.conftest import loc, make_product, make_user, make_wh, uom_id


def _receive(c, wh, lines, **kw):
    return c.ok("post", "/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": lines, **kw})


def test_receive_fifo_cost_and_issue_values_oldest_first(admin):
    wh = make_wh(admin)
    p = make_product(admin, "RICE-25", costing_method="fifo")
    op = _receive(admin, wh, [{"product_id": p["id"], "qty": 10, "unit_cost": 100}], partner="Supplier A", reference="DR-1")
    assert op["number"] == "MNL/IN/00001" and op["moves"][0]["to"] == "MNL/RCV" and op["moves"][0]["from"] == "Suppliers"
    _receive(admin, wh, [{"product_id": p["id"], "qty": 10, "unit_cost": 130}])
    prod = admin.ok("get", f"/api/products/{p['id']}")
    assert prod["on_hand"] == 20 and prod["avg_cost"] == 115 and prod["value"] == 2300
    out = admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "partner": "Cust", "lines": [
        {"product_id": p["id"], "qty": 12}]})
    m = out["moves"][0]
    assert m["to"] == "Customers" and m["qty"] == 12
    assert m["value"] == -(10 * 100 + 2 * 130)  # FIFO: all of the first layer, 2 of the second
    prod = admin.ok("get", f"/api/products/{p['id']}")
    assert prod["on_hand"] == 8 and prod["value"] == 8 * 130


def test_average_costing(admin):
    wh = make_wh(admin)
    p = make_product(admin, "OIL", costing_method="average")
    _receive(admin, wh, [{"product_id": p["id"], "qty": 10, "unit_cost": 100}])
    _receive(admin, wh, [{"product_id": p["id"], "qty": 30, "unit_cost": 120}])
    out = admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 4}]})
    assert out["moves"][0]["unit_cost"] == 115 and out["moves"][0]["value"] == -460
    assert admin.ok("get", f"/api/products/{p['id']}")["value"] == 36 * 115


def test_packaging_converts_to_base_units_and_cost_per_pack(admin):
    wh = make_wh(admin)
    p = make_product(admin, "SARDINES", packagings=[{"name": "Case of 48", "qty": 48, "gtin": gs1.with_check_digit("1480123456789")}])
    pack = p["packagings"][0]
    op = _receive(admin, wh, [{"product_id": p["id"], "qty": 2, "packaging_id": pack["id"], "unit_cost": 960}])
    m = op["moves"][0]
    assert m["qty"] == 96 and m["entered_qty"] == 2 and m["packaging"] == "Case of 48" and m["unit_cost"] == 20


def test_no_negative_stock_and_transfer(admin):
    wh = make_wh(admin)
    p = make_product(admin, "BULB")
    _receive(admin, wh, [{"product_id": p["id"], "qty": 5, "unit_cost": 50}])
    rcv, stock = loc(admin, wh["id"], "RCV"), loc(admin, wh["id"], "STOCK")
    r = admin.post("/api/operations/transfer", json={"lines": [{"product_id": p["id"], "qty": 6, "from_location_id": rcv["id"],
                                                                "to_location_id": stock["id"]}]})
    assert r.status_code == 422 and "Only 5 pc" in r.json()["detail"]
    op = admin.ok("post", "/api/operations/transfer", json={"lines": [{"product_id": p["id"], "qty": 5, "from_location_id": rcv["id"],
                                                                       "to_location_id": stock["id"]}]})
    assert op["number"] == "MNL/INT/00001" and op["moves"][0]["value"] == 0
    rows = admin.ok("get", f"/api/stock?product_id={p['id']}")["items"]
    assert [(r["location"], r["qty"]) for r in rows] == [("MNL/STOCK", 5)]
    # whole pieces only
    r = admin.post("/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1.5}]})
    assert r.status_code == 422 and "whole" in r.json()["detail"]
    # nothing was half-posted: the failed transfer left no trace
    assert admin.ok("get", f"/api/moves?product_id={p['id']}")["total"] == 2


def test_lots_expiry_and_fefo(admin):
    wh = make_wh(admin)
    p = make_product(admin, "MILK", tracking="lot", track_expiry=True)
    r = admin.post("/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 5, "lot_code": "L1"}]})
    assert r.status_code == 422 and "expiry" in r.json()["detail"]
    late, early = date.today() + timedelta(days=90), date.today() + timedelta(days=20)
    _receive(admin, wh, [{"product_id": p["id"], "qty": 5, "lot_code": "LATE", "expiry_date": late.isoformat()},
                         {"product_id": p["id"], "qty": 5, "lot_code": "EARLY", "expiry_date": early.isoformat()}])
    assert admin.ok("get", "/api/dashboard")["expiring_lots"] == 1  # only EARLY is within the 60-day warning
    plan = admin.ok("get", f"/api/allocate?product_id={p['id']}&qty=7&warehouse_id={wh['id']}")
    assert [(x["lot"], x["qty"]) for x in plan] == [("EARLY", 5), ("LATE", 2)]
    out = admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 7}]})
    assert [(m["lot"], m["qty"]) for m in out["moves"]] == [("EARLY", 5), ("LATE", 2)]
    # a lot can't change its expiry
    r = admin.post("/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [
        {"product_id": p["id"], "qty": 1, "lot_code": "LATE", "expiry_date": early.isoformat()}]})
    assert r.status_code == 422 and "already has expiry" in r.json()["detail"]
    assert admin.ok("get", "/api/dashboard")["expiring_lots"] == 0  # EARLY is used up; LATE is outside 60 days


def test_serial_numbers(admin):
    wh = make_wh(admin)
    p = make_product(admin, "SCANNER", tracking="serial")
    r = admin.post("/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 2, "serials": ["S1"]}]})
    assert r.status_code == 422 and "enter 2 serial numbers" in r.json()["detail"]
    op = _receive(admin, wh, [{"product_id": p["id"], "qty": 2, "serials": ["S1", "S2"], "unit_cost": 5000}])
    assert sorted(m["lot"] for m in op["moves"]) == ["S1", "S2"]
    r = admin.post("/api/operations/receipt", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1, "serials": ["S1"]}]})
    assert r.status_code == 422 and "already in stock" in r.json()["detail"]
    out = admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 2}]})
    assert len(out["moves"]) == 2 and all(m["qty"] == 1 for m in out["moves"])


def test_adjustment_count_and_scrap(admin):
    wh = make_wh(admin)
    p = make_product(admin, "CEMENT", standard_cost=250)
    stock = loc(admin, wh["id"], "STOCK")
    op = admin.ok("post", "/api/operations/adjustment", json={"location_id": stock["id"], "reason": "count", "lines": [
        {"product_id": p["id"], "new_qty": 40}]})
    m = op["moves"][0]
    assert m["from"] == "Inventory adjustment" and m["qty"] == 40 and m["unit_cost"] == 250 and "Counted 40" in m["note"]
    op = admin.ok("post", "/api/operations/adjustment", json={"location_id": stock["id"], "reason": "damaged", "lines": [
        {"product_id": p["id"], "delta": -3}]})
    assert op["moves"][0]["to"] == "Scrap" and op["moves"][0]["value"] == -750
    r = admin.post("/api/operations/adjustment", json={"location_id": stock["id"], "reason": "count", "lines": [
        {"product_id": p["id"], "new_qty": 37}]})
    assert r.status_code == 422 and "already match" in r.json()["detail"]
    card = admin.ok("get", f"/api/products/{p['id']}/card")
    assert card["balance"] == 37 and [x["balance"] for x in card["moves"]] == [37, 40]


def test_low_stock_rules(admin):
    wh = make_wh(admin)
    p = make_product(admin, "WATER", reorder_point=10, reorder_qty=50,
                     reorder_rules=[{"warehouse_id": wh["id"], "min_qty": 20, "max_qty": 100}])
    _receive(admin, wh, [{"product_id": p["id"], "qty": 15, "unit_cost": 10}])
    rows = admin.ok("get", "/api/low-stock")
    assert [(r["rule"], r["suggested"]) for r in rows] == [("warehouse", 85)]
    admin.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 15}]})
    rows = admin.ok("get", "/api/low-stock")
    assert {r["rule"] for r in rows} == {"warehouse", "company"} and all(r["out_of_stock"] for r in rows)
    assert "WATER" in admin.get("/api/low-stock?format=csv").text


def test_scan_gs1_product_location_and_lot(admin):
    wh = make_wh(admin)
    gtin = gs1.with_check_digit("480123456789")
    case_gtin = gs1.with_check_digit("1480123456789")
    p = make_product(admin, "TUNA", gtin=gtin, tracking="lot", packagings=[{"name": "Case", "qty": 24, "gtin": case_gtin}])
    r = admin.ok("get", "/api/scan", params={"code": f"(01){case_gtin}(17)271231(10)B77(37)3"})
    assert r["product"]["sku"] == "TUNA" and r["packaging"]["qty"] == 24 and r["lot"]["code"] == "B77"
    assert r["lot"]["new"] and r["lot"]["expiry"] == "2027-12-31" and r["qty"] == 3
    assert admin.ok("get", "/api/scan", params={"code": gtin})["product"]["id"] == p["id"]
    assert admin.ok("get", "/api/scan", params={"code": "tuna"})["product"]["id"] == p["id"]
    assert admin.ok("get", "/api/scan", params={"code": "MNL-STOCK"})["location"]["full_code"] == "MNL/STOCK"
    assert admin.ok("get", "/api/scan", params={"code": "MNL/RCV"})["location"]["full_code"] == "MNL/RCV"
    bad = admin.post("/api/products", json={"sku": "X", "name": "X", "uom_id": uom_id(admin), "gtin": "4801234567890"})
    assert bad.status_code == 422 and "GTIN" in bad.json()["detail"] or gs1.valid_gtin("4801234567890")


def test_roles(admin):
    wh = make_wh(admin)
    p = make_product(admin, "P1")
    sales = make_user(admin, "sales")
    viewer = make_user(admin, "viewer")
    wstaff = make_user(admin, "warehouse")
    purch = make_user(admin, "purchasing")
    body = {"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 3, "unit_cost": 99}]}
    assert viewer.post("/api/operations/receipt", json=body).status_code == 403
    assert sales.post("/api/operations/receipt", json=body).status_code == 403
    assert sales.post("/api/products", json={"sku": "N", "name": "N", "uom_id": 1}).status_code == 403
    assert wstaff.post("/api/products", json={"sku": "N", "name": "N", "uom_id": 1}).status_code == 403
    # warehouse staff receive, but can't set or see costs; the standard/average cost is used
    op = wstaff.ok("post", "/api/operations/receipt", json=body)
    assert "unit_cost" not in op["moves"][0]
    assert "avg_cost" not in wstaff.ok("get", f"/api/products/{p['id']}")
    assert purch.ok("get", f"/api/products/{p['id']}")["avg_cost"] == 0
    assert purch.get("/api/reports/valuation").status_code == 200
    assert wstaff.get("/api/reports/valuation").status_code == 403
    assert wstaff.get("/api/users").status_code == 403 and wstaff.get("/api/audit").status_code == 403
    stock = loc(admin, wh["id"], "STOCK")
    assert sales.post("/api/operations/adjustment", json={"location_id": stock["id"], "reason": "found", "lines": [
        {"product_id": p["id"], "delta": 1}]}).status_code == 403
    sales.ok("post", "/api/operations/issue", json={"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 1}]})
    assert sales.post("/api/operations/issue", json={"warehouse_id": wh["id"], "kind": "scrap",
                                                     "lines": [{"product_id": p["id"], "qty": 1}]}).status_code == 403
    # CSRF: a change without the token is refused
    wstaff.csrf = "wrong"
    assert wstaff.post("/api/operations/receipt", json=body).status_code == 403


def test_audit_trail_and_archive_rules(admin):
    wh = make_wh(admin)
    p = make_product(admin, "A1")
    admin.ok("patch", f"/api/products/{p['id']}", json={"name": "Renamed", "reorder_point": 5})
    _receive(admin, wh, [{"product_id": p["id"], "qty": 1, "unit_cost": 1}])
    r = admin.patch(f"/api/products/{p['id']}", json={"is_active": False})
    assert r.status_code == 409
    r = admin.patch(f"/api/products/{p['id']}", json={"tracking": "lot"})
    assert r.status_code == 409
    log = admin.ok("get", "/api/audit")["items"]
    summaries = [e["summary"] for e in log]
    assert any("Changed product A1: name, reorder_point" in s for s in summaries)
    assert any(s.startswith("MNL/IN/00001") for s in summaries)
    ch = next(e for e in log if e["summary"].startswith("Changed product A1"))["changes"]
    assert ch["name"] == ["Product A1", "Renamed"]


def test_two_people_cannot_take_the_same_stock(admin):
    from concurrent.futures import ThreadPoolExecutor

    from tests.conftest import signed_in
    wh = make_wh(admin)
    p = make_product(admin, "LAST")
    _receive(admin, wh, [{"product_id": p["id"], "qty": 10, "unit_cost": 1}])
    make_user(admin, "warehouse", "w1@example.com")
    clients = [signed_in("w1@example.com") for _ in range(6)]
    body = {"warehouse_id": wh["id"], "lines": [{"product_id": p["id"], "qty": 4}]}
    with ThreadPoolExecutor(6) as ex:
        codes = list(ex.map(lambda c: c.post("/api/operations/issue", json=body).status_code, clients))
    assert sorted(codes) == [200, 200, 422, 422, 422, 422]
    assert admin.ok("get", f"/api/products/{p['id']}")["on_hand"] == 2
