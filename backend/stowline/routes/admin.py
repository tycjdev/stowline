"""People, company settings and the audit log (admins only)."""

import secrets
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from stowline import audit
from stowline.auth import need
from stowline.db import get_db
from stowline.models import ROLES, AuditEvent, User, UserSession, Warehouse
from stowline.routes.common import clean_email, clean_text, iso, user_out
from stowline.security import hash_password, password_problem

router = APIRouter(prefix="/api", tags=["admin"])
admin = need("users.manage")


def _temp_password() -> str:
    words = secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
    return f"Sl-{words}-{secrets.randbelow(90) + 10}"


@router.get("/users")
def list_users(db: Session = Depends(get_db), _=Depends(admin)):
    return [user_out(u) for u in db.scalars(select(User).where(~User.is_api).order_by(User.is_active.desc(), User.name))]


class UserIn(BaseModel):
    email: str
    name: str
    role: str
    password: str | None = None  # leave empty to get a temporary one


@router.post("/users")
def create_user(body: UserIn, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    email = clean_email(body.email)
    if body.role not in ROLES:
        raise HTTPException(422, "Pick a role.")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Someone already has an account with that email.")
    temp = None
    if body.password:
        if p := password_problem(body.password):
            raise HTTPException(422, p)
        pw = body.password
    else:
        pw = temp = _temp_password()
    u = User(email=email, name=clean_text(body.name, 120, "Name", True), role=body.role,
             password_hash=hash_password(pw), must_change_password=temp is not None)
    db.add(u)
    db.flush()
    audit.record(db, me, "create", "user", u.id, f"Added {u.name} ({u.email}) as {u.role}", request=request)
    db.commit()
    return {"user": user_out(u), "temporary_password": temp}


class UserPatch(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    reset_password: bool = False
    warehouse_ids: list[int] | None = None


@router.patch("/users/{uid}")
def update_user(uid: int, body: UserPatch, request: Request, db: Session = Depends(get_db), me: User = Depends(admin)):
    u = db.get(User, uid)
    if u is None or u.is_api:
        raise HTTPException(404, "No such person.")
    data = {}
    if body.name is not None:
        data["name"] = clean_text(body.name, 120, "Name", True)
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(422, "Pick a role.")
        data["role"] = body.role
    if body.is_active is not None:
        data["is_active"] = body.is_active
    if body.warehouse_ids is not None:
        known = set(db.scalars(select(Warehouse.id)))
        data["warehouse_ids"] = sorted({w for w in body.warehouse_ids if w in known})
    if u.id == me.id and (data.get("role", "admin") != "admin" or data.get("is_active") is False):
        raise HTTPException(422, "You can't remove your own admin access. Ask another admin.")
    changes = audit.diff(u, data)
    temp = None
    if body.reset_password:
        temp = _temp_password()
        u.password_hash = hash_password(temp)
        u.must_change_password = True
        changes["password"] = ["", "reset"]
    if changes.get("is_active") == [True, False] or body.reset_password:
        db.execute(delete(UserSession).where(UserSession.user_id == u.id))
    if changes:
        audit.record(db, me, "update", "user", u.id, f"Changed {u.name}: {', '.join(changes)}", changes, request)
    db.commit()
    return {"user": user_out(u), "temporary_password": temp}


@router.get("/audit")
def audit_log(q: str = "", entity: str = "", user_id: int | None = None, date_from: date | None = None,
              date_to: date | None = None, page: int = 1, db: Session = Depends(get_db), _=Depends(need("audit.view"))):
    stmt = select(AuditEvent)
    if q:
        stmt = stmt.where(or_(AuditEvent.summary.ilike(f"%{q}%"), AuditEvent.user_name.ilike(f"%{q}%")))
    if entity:
        stmt = stmt.where(AuditEvent.entity == entity)
    if user_id:
        stmt = stmt.where(AuditEvent.user_id == user_id)
    if date_from:
        stmt = stmt.where(AuditEvent.at >= datetime.combine(date_from, time.min))
    if date_to:
        stmt = stmt.where(AuditEvent.at < datetime.combine(date_to + timedelta(days=1), time.min))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).offset((max(page, 1) - 1) * 50).limit(50))
    return {"total": total, "page": page, "per_page": 50, "items": [
        {"id": e.id, "at": iso(e.at), "user": e.user_name, "action": e.action, "entity": e.entity,
         "entity_id": e.entity_id, "summary": e.summary, "changes": e.changes, "ip": e.ip} for e in rows]}
