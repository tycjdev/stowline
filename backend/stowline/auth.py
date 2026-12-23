"""Who is calling, and what they may do. Sessions use an HttpOnly cookie plus a CSRF token header."""

from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from stowline.config import get_settings
from stowline.db import get_db
from stowline.models import ApiKey, User, UserSession
from stowline.security import hash_token, new_token

SESSION_COOKIE = "stowline_session"
CSRF_HEADER = "x-csrf-token"
SAFE = {"GET", "HEAD", "OPTIONS"}

# What each role may do. The web pages read this too, so buttons match the server.
PERMISSIONS: dict[str, set[str]] = {
    "admin": {"catalog.edit", "places.edit", "stock.receive", "stock.move", "stock.adjust", "stock.issue",
              "costs.view", "users.manage", "settings.edit", "audit.view", "partners.edit", "purchase.edit",
              "purchase.approve", "sales.edit", "fulfil", "ship", "invoice.edit", "bill.edit", "payments.edit",
              "returns.edit", "finance.view", "import", "integrations"},
    "warehouse": {"places.edit", "stock.receive", "stock.move", "stock.adjust", "stock.issue", "fulfil", "ship",
                  "returns.edit"},
    "purchasing": {"catalog.edit", "stock.receive", "costs.view", "partners.edit", "purchase.edit", "bill.edit",
                   "payments.edit", "returns.edit", "finance.view", "import"},
    "sales": {"stock.issue", "partners.edit", "sales.edit", "ship", "invoice.edit", "payments.edit", "returns.edit",
              "finance.view"},
    "viewer": {"costs.view", "finance.view", "audit.view"},
}


def can(user: User, perm: str) -> bool:
    return perm in PERMISSIONS.get(user.role, set())


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def start_session(db: Session, response: Response, user: User) -> UserSession:
    s = get_settings()
    token = new_token()
    sess = UserSession(user_id=user.id, token_hash=hash_token(token), csrf_token=new_token(),
                       expires_at=datetime.now(UTC) + timedelta(days=s.session_days))
    db.add(sess)
    user.last_login_at = datetime.now(UTC)
    db.commit()
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=s.session_days * 86400, path="/")
    return sess


def end_session(db: Session, request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        sess = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


class KeySession:
    """Looks like a UserSession for a request signed with an API key (no cookie, so no CSRF check)."""

    def __init__(self, user: User):
        self.user, self.csrf_token = user, None


def current_session(request: Request, db: Session = Depends(get_db)) -> UserSession | KeySession | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer sl_"):
        key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_token(auth[7:].strip()), ApiKey.revoked_at.is_(None)))
        if key is None:
            raise HTTPException(401, "That API key is not valid or was revoked.")
        user = db.get(User, key.user_id)
        if not user or not user.is_active:
            raise HTTPException(401, "That API key is switched off.")
        if key.last_used_at is None or (datetime.now(UTC) - _aware(key.last_used_at)).total_seconds() > 60:
            key.last_used_at = datetime.now(UTC)
            db.commit()
        request.state.user = user
        return KeySession(user)
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    if sess is None or _aware(sess.expires_at) < datetime.now(UTC) or not sess.user.is_active:
        return None
    if request.method not in SAFE and request.headers.get(CSRF_HEADER) != sess.csrf_token:
        raise HTTPException(403, "Your session check failed. Reload the page and try again.")
    request.state.user = sess.user
    return sess


def signed_in_user(sess: UserSession | None = Depends(current_session)) -> User:
    """Signed in, even if a temporary password still has to be changed. Only for changing that password."""
    if sess is None:
        raise HTTPException(401, "Please sign in.")
    return sess.user


def require_user(user: User = Depends(signed_in_user)) -> User:
    if user.must_change_password:
        raise HTTPException(403, "Choose your own password first. The one you signed in with is temporary.")
    return user


def need(perm: str):
    """Dependency: the caller must be signed in and hold this permission."""

    def dep(user: User = Depends(require_user)) -> User:
        if not can(user, perm):
            raise HTTPException(403, "Your role can't do that. Ask an admin if you need it.")
        return user

    return dep


def check_warehouse(user: User, warehouse_id: int | None) -> None:
    """People can be limited to some warehouses (Settings > People). Admins never are."""
    if warehouse_id and user.role != "admin" and user.warehouse_ids and warehouse_id not in user.warehouse_ids:
        raise HTTPException(403, "You don't work in that warehouse. Ask an admin if you need it.")
