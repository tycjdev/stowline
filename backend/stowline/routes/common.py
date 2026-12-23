import re
import time
from collections import defaultdict, deque
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from stowline.auth import PERMISSIONS
from stowline.models import AppSettings, User


def app_settings(db: Session) -> AppSettings:
    s = db.get(AppSettings, 1)
    if s is None:
        s = AppSettings(id=1)
        db.add(s)
        db.commit()
    return s


SETTINGS_FIELDS = ("company_name", "currency", "default_costing", "expiry_warning_days", "gs1_company_prefix", "country",
                   "legal_name", "address", "phone", "email", "website", "tax_id_label", "tax_id", "tax_label",
                   "prices_include_tax", "locale", "date_format", "brand_color", "doc_footer", "payment_terms_days",
                   "bank_details", "po_approval_limit", "match_qty_tolerance_pct", "match_price_tolerance_pct", "setup_done")


def settings_out(s: AppSettings, db: Session | None = None) -> dict:
    d = {k: num(getattr(s, k)) for k in SETTINGS_FIELDS}
    d["has_logo"] = bool(s.logo_data)
    if db is not None:
        from stowline.models import Currency
        d["currencies"] = [{"code": c.code, "name": c.name, "decimals": c.decimals, "rate": num(c.rate)}
                           for c in db.scalars(select(Currency).where(Currency.is_active).order_by(Currency.code))]
    return d


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "is_active": u.is_active,
            "warehouse_ids": u.warehouse_ids or [],
            "must_change_password": u.must_change_password,
            "permissions": sorted(PERMISSIONS.get(u.role, set())),
            "created_at": iso(u.created_at), "last_login_at": iso(u.last_login_at)}


def iso(dt):
    return dt.isoformat() if dt else None


def num(v):
    """Decimal -> float for JSON (quantities are at most 4 decimals, so this is exact enough to show)."""
    if v is None:
        return None
    return float(v) if isinstance(v, Decimal) else v


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(v: str) -> str:
    v = (v or "").strip().lower()
    if not EMAIL_RE.match(v) or len(v) > 254:
        raise HTTPException(422, "Enter a valid email address.")
    return v


def clean_text(v: str | None, max_len: int, field: str, required: bool = False) -> str:
    v = (v or "").strip()
    if required and not v:
        raise HTTPException(422, f"{field} is required.")
    if len(v) > max_len:
        raise HTTPException(422, f"{field} can be at most {max_len} characters.")
    return v


def clean_code(v: str | None, max_len: int, field: str) -> str:
    v = (v or "").strip().upper()
    if not v:
        raise HTTPException(422, f"{field} is required.")
    if len(v) > max_len or not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]*", v):
        raise HTTPException(422, f"{field} can use letters, numbers and . _ / - (up to {max_len} characters).")
    return v


class Throttle:
    """In-memory limit on failed sign-ins: N failures per key per window."""

    def __init__(self, limit: int = 8, window: float = 900):
        self.limit, self.window = limit, window
        self.fails: dict[str, deque] = defaultdict(deque)

    def blocked(self, key: str) -> bool:
        q = self.fails.get(key)
        if q is None:
            return False
        cutoff = time.monotonic() - self.window
        while q and q[0] < cutoff:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, key: str) -> None:
        if len(self.fails) > 20_000:  # made-up emails must not fill the memory
            cutoff = time.monotonic() - self.window
            self.fails = defaultdict(deque, {k: q for k, q in self.fails.items() if q and q[-1] > cutoff})
        self.fails[key].append(time.monotonic())

    def clear(self, key: str) -> None:
        self.fails.pop(key, None)


login_throttle = Throttle()  # per email and address
email_throttle = Throttle(limit=40)  # per email, from any address
