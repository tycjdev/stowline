import os
import subprocess
from pathlib import Path

import pytest

os.environ["STOWLINE_WEBHOOKS"] = "off"
os.environ["STOWLINE_DATABASE_URL"] = os.environ.get(
    "STOWLINE_TEST_DATABASE_URL", "postgresql+psycopg://stowline:stowline@localhost:5432/stowline_test")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from stowline.db import SessionLocal, engine  # noqa: E402
from stowline.main import app  # noqa: E402
from stowline.routes.common import email_throttle, login_throttle  # noqa: E402

PASSWORD = "Correct-horse-9"
ROOT = Path(__file__).resolve().parents[1]
KEEP = {"uoms", "alembic_version", "doc_series", "locations", "app_settings"}


@pytest.fixture(scope="session", autouse=True)
def migrated():
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, check=True, env=os.environ.copy())
    yield


@pytest.fixture(autouse=True)
def fresh_db(migrated):
    with engine.begin() as c:
        tables = [r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))]
        wipe = [t for t in tables if t not in KEEP]
        c.execute(text(f"TRUNCATE {', '.join(wipe)} RESTART IDENTITY CASCADE"))
        c.execute(text("DELETE FROM locations WHERE warehouse_id IS NOT NULL"))
        c.execute(text("INSERT INTO locations (code, name, usage, barcode, is_active) VALUES "
                       "('Suppliers','Suppliers','supplier','VIRTUAL-SUPPLIER',true),"
                       "('Customers','Customers','customer','VIRTUAL-CUSTOMER',true),"
                       "('Inventory adjustment','Inventory adjustment','adjustment','VIRTUAL-ADJUSTMENT',true),"
                       "('Scrap','Scrap','scrap','VIRTUAL-SCRAP',true),('In transit','In transit','transit','VIRTUAL-TRANSIT',true) "
                       "ON CONFLICT DO NOTHING"))
        c.execute(text("UPDATE app_settings SET company_name='My Company', currency='PHP', default_costing='fifo', "
                       "expiry_warning_days=60, gs1_company_prefix=NULL, setup_done=false, po_approval_limit=NULL, "
                       "match_qty_tolerance_pct=0, match_price_tolerance_pct=1, prices_include_tax=false, logo_data=NULL"))
        c.execute(text("UPDATE doc_series SET next_number=1, current_year=NULL"))
    login_throttle.fails.clear()
    email_throttle.fails.clear()
    yield


class Client:
    """A test browser: keeps the session cookie and sends the CSRF token."""

    def __init__(self):
        self.c = TestClient(app)
        self.csrf = None

    def _h(self):
        return {"x-csrf-token": self.csrf} if self.csrf else {}

    def _remember(self, r):
        if r.status_code == 200 and isinstance(r.json(), dict) and r.json().get("csrf"):
            self.csrf = r.json()["csrf"]
        return r

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, **kw):
        return self._remember(self.c.post(url, headers=self._h(), **kw))

    def patch(self, url, **kw):
        return self.c.patch(url, headers=self._h(), **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self._h(), **kw)

    def ok(self, method, url, **kw):
        r = getattr(self, method)(url, **kw)
        assert r.status_code == 200, f"{method.upper()} {url} -> {r.status_code} {r.text}"
        return r.json()


def signed_in(email, password=PASSWORD) -> Client:
    c = Client()
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def admin():
    c = Client()
    r = c.post("/api/setup", json={"name": "Ada Admin", "email": "admin@example.com", "password": PASSWORD,
                                   "company_name": "Test Logistics", "country": "PH"})
    assert r.status_code == 200, r.text
    return c


def make_user(admin_client, role, email=None):
    email = email or f"{role}@example.com"
    admin_client.ok("post", "/api/users", json={"email": email, "name": role.title(), "role": role, "password": PASSWORD})
    return signed_in(email)


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


def uom_id(c, code="H87"):
    return next(u["id"] for u in c.get("/api/uoms").json() if u["code"] == code)


def make_wh(c, code="MNL", name="Manila DC"):
    return c.ok("post", "/api/warehouses", json={"code": code, "name": name})


def loc(c, wh_id, code):
    return next(x for x in c.get(f"/api/locations?warehouse_id={wh_id}").json() if x["code"] == code)


def make_product(c, sku="SKU-1", **kw):
    body = {"sku": sku, "name": kw.pop("name", f"Product {sku}"), "uom_id": kw.pop("uom_id", None) or uom_id(c)}
    body.update(kw)
    return c.ok("post", "/api/products", json=body)
