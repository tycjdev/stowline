from tests.conftest import PASSWORD, Client, signed_in


def test_setup_once_then_login(admin):
    r = Client().post("/api/setup", json={"name": "X", "email": "x@example.com", "password": PASSWORD})
    assert r.status_code == 409
    s = Client().get("/api/session").json()
    assert s["user"] is None and s["needs_setup"] is False and s["settings"]["company_name"] == "Test Logistics"
    bad = Client().post("/api/auth/login", json={"email": "admin@example.com", "password": "nope-nope-1"})
    assert bad.status_code == 401


def test_temporary_password_reset_and_deactivate(admin):
    out = admin.ok("post", "/api/users", json={"email": "w@example.com", "name": "Will", "role": "warehouse"})
    temp = out["temporary_password"]
    w = signed_in("w@example.com", temp)
    me = w.get("/api/session").json()["user"]
    assert me["must_change_password"] and "stock.receive" in me["permissions"]
    w.ok("post", "/api/auth/password", json={"current": temp, "new": PASSWORD})
    assert w.get("/api/session").json()["user"]["must_change_password"] is False
    admin.ok("patch", f"/api/users/{me['id']}", json={"is_active": False})
    assert w.get("/api/session").json()["user"] is None
    r = Client().post("/api/auth/login", json={"email": "w@example.com", "password": PASSWORD})
    assert r.status_code == 401
    me_admin = admin.get("/api/session").json()["user"]
    assert admin.patch(f"/api/users/{me_admin['id']}", json={"role": "viewer"}).status_code == 422


def test_setup_presets_and_base_currency(admin):
    s = admin.ok("get", "/api/settings")
    assert s["currency"] == "PHP" and s["tax_id_label"] == "TIN" and s["prices_include_tax"] is True
    taxes = admin.ok("get", "/api/taxes")
    assert any(t["name"] == "VAT 12%" and t["is_default_sales"] for t in taxes)
    assert {t["kind"] for t in taxes} >= {"standard", "zero", "exempt"}
    # base currency can change while no stock is booked
    assert admin.ok("post", "/api/currencies/base", json={"code": "EUR"})["currency"] == "EUR"
    assert admin.post("/api/currencies/base", json={"code": "XXX"}).status_code == 422
    admin.ok("post", "/api/currencies", json={"code": "USD", "rate": 0.92})
    assert [c["code"] for c in admin.ok("get", "/api/currencies")] == ["EUR", "USD"]
    assert admin.patch("/api/currencies/EUR", json={"rate": 2}).status_code == 422
    # formats
    out = admin.ok("patch", "/api/settings", json={"locale": "de-DE", "date_format": "DD.MM.YYYY", "tax_id_label": "USt-IdNr."})
    assert out["locale"] == "de-DE" and out["date_format"] == "DD.MM.YYYY"
    assert admin.patch("/api/settings", json={"date_format": "nonsense"}).status_code == 422


def test_setup_for_other_countries():
    from tests.conftest import Client
    c = Client()
    c.ok("post", "/api/setup", json={"name": "Hans", "email": "h@example.com", "password": PASSWORD,
                                     "company_name": "Lager GmbH", "country": "DE", "tax_id": "DE123456789"})
    s = c.ok("get", "/api/settings")
    assert s["currency"] == "EUR" and s["tax_label"] == "USt" and s["tax_id"] == "DE123456789" and s["locale"] == "de-DE"
    kinds = {t["name"]: t["kind"] for t in c.ok("get", "/api/taxes")}
    assert kinds["Reverse charge"] == "reverse_charge" and kinds["USt 7%"] == "reduced"
    presets = c.ok("get", "/api/presets")
    assert any(x["code"] == "IN" and x["tax_id_label"] == "GSTIN" for x in presets["countries"])
    assert presets["countries"][-1]["name"] == "Other"
