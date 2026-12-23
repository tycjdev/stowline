from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from stowline import audit
from stowline.auth import SESSION_COOKIE, current_session, end_session, require_user, signed_in_user, start_session
from stowline.db import get_db
from stowline.models import User, UserSession
from stowline.routes.config import apply_preset
from stowline.routes.common import app_settings, clean_email, clean_text, email_throttle, login_throttle, settings_out, user_out
from stowline.security import hash_password, hash_token, password_problem, verify_password

router = APIRouter(prefix="/api", tags=["sign-in"])


def _payload(db: Session, sess: UserSession | None) -> dict:
    return {"user": user_out(sess.user) if sess else None, "csrf": sess.csrf_token if sess else None,
            "settings": settings_out(app_settings(db), db),
            "demo": db.scalar(select(User.id).where(User.email == "admin@demo.stowline", User.is_active)) is not None,
            "needs_setup": db.scalar(select(func.count(User.id))) == 0}


@router.get("/session")
def get_session(db: Session = Depends(get_db), sess: UserSession | None = Depends(current_session)):
    return _payload(db, sess)


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = (body.email or "").strip().lower()
    key = f"{email}|{request.client.host if request.client else ''}"
    if login_throttle.blocked(key) or email_throttle.blocked(email):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(body.password, user.password_hash if user else None) or not user or not user.is_active:
        login_throttle.fail(key)
        email_throttle.fail(email)
        raise HTTPException(401, "That email and password don't match an active account.")
    login_throttle.clear(key)
    email_throttle.clear(email)
    audit.record(db, user, "login", "user", user.id, f"{user.name} signed in", request=request)
    sess = start_session(db, response, user)
    return _payload(db, sess)


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db), _=Depends(current_session)):
    end_session(db, request, response)
    return {"ok": True}


class SetupIn(BaseModel):
    name: str
    email: str
    password: str
    company_name: str = ""
    country: str = ""
    currency: str = ""
    tax_id: str = ""


@router.post("/setup")
def first_setup(body: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Creates the first admin. Only works while there are no accounts at all."""
    db.execute(text("SELECT pg_advisory_xact_lock(726801)"))  # two people opening the first page can't both become admin
    if db.scalar(select(func.count(User.id))) > 0:
        raise HTTPException(409, "Stowline is already set up. Sign in instead.")
    if p := password_problem(body.password):
        raise HTTPException(422, p)
    user = User(email=clean_email(body.email), name=clean_text(body.name, 120, "Name", True), role="admin",
                password_hash=hash_password(body.password))
    db.add(user)
    s = app_settings(db)
    s.company_name = clean_text(body.company_name, 120, "Company name", True)
    apply_preset(db, body.country, body.currency)
    s.tax_id = clean_text(body.tax_id, 40, "Tax ID") or None
    db.flush()
    audit.record(db, user, "create", "user", user.id, f"First admin {user.name} created", request=request)
    db.commit()
    return _payload(db, start_session(db, response, user))


class PasswordIn(BaseModel):
    current: str
    new: str


@router.post("/auth/password")
def change_password(body: PasswordIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(signed_in_user)):
    if user.is_api:
        raise HTTPException(403, "API keys have no password.")
    if not verify_password(body.current, user.password_hash):
        raise HTTPException(403, "Your current password is not right.")
    if p := password_problem(body.new):
        raise HTTPException(422, p)
    if body.new == body.current:
        raise HTTPException(422, "Choose a password you haven't used here before.")
    user.password_hash = hash_password(body.new)
    user.must_change_password = False
    db.execute(delete(UserSession).where(UserSession.user_id == user.id,  # signs out every other device
                                         UserSession.token_hash != hash_token(request.cookies.get(SESSION_COOKIE, ""))))
    audit.record(db, user, "update", "user", user.id, f"{user.name} changed their password", request=request)
    db.commit()
    return {"ok": True, "user": user_out(user)}


class ProfileIn(BaseModel):
    name: str


@router.patch("/me")
def update_me(body: ProfileIn, db: Session = Depends(get_db), user: User = Depends(require_user)):
    user.name = clean_text(body.name, 120, "Name", True)
    db.commit()
    return user_out(user)
