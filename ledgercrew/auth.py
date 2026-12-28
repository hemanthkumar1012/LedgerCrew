"""Browser accounts for the shared workspace. Keep them outside sample data resets."""

import hashlib
import hmac
import secrets
import time
from collections import deque
from threading import Lock

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from . import config

router = APIRouter(prefix="/api")
metadata = sa.MetaData()
users = sa.Table(
    "accounts",
    metadata,
    sa.Column("email", sa.String(254), primary_key=True),
    sa.Column("scope", sa.String(64), nullable=False),
    sa.Column("salt", sa.LargeBinary, nullable=False),
    sa.Column("password_hash", sa.LargeBinary, nullable=False),
)
sessions = sa.Table(
    "sessions",
    metadata,
    sa.Column("digest", sa.String(64), primary_key=True),
    sa.Column("email", sa.ForeignKey("accounts.email"), nullable=False),
    sa.Column("expires", sa.BigInteger, nullable=False),
)
COOKIE = "lc_session"
TTL = 8 * 3600
attempts = {}
lock = Lock()


class Credentials(BaseModel):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: SecretStr = Field(min_length=12, max_length=256)
    invite: SecretStr = SecretStr("")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def derive(data, salt):
    return hashlib.pbkdf2_hmac("sha256", data.password.get_secret_value().encode(), salt, 600000)


def limit(request):
    now = time.monotonic()
    host = request.client.host if request.client else "local"
    with lock:
        for ip in list(attempts):
            if attempts[ip][-1] <= now - 60:
                del attempts[ip]
        recent = attempts.setdefault(host, deque())
        while recent and recent[0] <= now - 60:
            recent.popleft()
        if len(recent) >= 15:
            raise HTTPException(429, "Too many attempts. Try again in a minute.")
        recent.append(now)


def identity(scope):
    if config.personal():
        return scope if scope.startswith("personal_") else None
    if config.demo():
        return "Demo reviewer" if scope == "demo" else None
    for key, name in config.reviewers().items():
        if hmac.compare_digest(scope, digest(key)):
            return name
    return None


def current(request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with request.app.state.engine.connect() as conn:
        scope = conn.scalar(
            sa.select(users.c.scope)
            .select_from(users.join(sessions))
            .where(sessions.c.digest == digest(token), sessions.c.expires > int(time.time()))
        )
    return identity(scope) if scope else None


def revoke(request, conn):
    old = digest(request.cookies.get(COOKIE, ""))
    conn.execute(
        sessions.delete().where(
            sa.or_(sessions.c.digest == old, sessions.c.expires <= int(time.time()))
        )
    )


def issue(request, response, conn, email):
    revoke(request, conn)
    token = secrets.token_urlsafe(32)
    conn.execute(
        sessions.insert().values(digest=digest(token), email=email, expires=int(time.time()) + TTL)
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=TTL,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https"
        or request.url.hostname not in {"localhost", "127.0.0.1", "::1", "testserver"},
    )
    return {"ok": True}


@router.get("/session")
def session(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"active": bool(current(request)), "demo": config.demo(), "personal": config.personal()}


@router.post("/signup", status_code=201)
def signup(data: Credentials, request: Request, response: Response):
    limit(request)
    if config.personal():
        scope = "personal_" + secrets.token_hex(16)
    else:
        scope = "demo" if config.demo() else digest(data.invite.get_secret_value())
    if not identity(scope):
        raise HTTPException(403, "Ask your administrator for a valid reviewer key.")
    email = data.email.lower()
    salt = secrets.token_bytes(16)
    password_hash = derive(data, salt)
    try:
        with request.app.state.engine.begin() as conn:
            conn.execute(
                users.insert().values(
                    email=email, scope=scope, salt=salt, password_hash=password_hash
                )
            )
            return issue(request, response, conn, email)
    except sa.exc.IntegrityError as exc:
        raise HTTPException(409, "Account already registered. Sign in instead.") from exc


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    limit(request)
    email = data.email.lower()
    with request.app.state.engine.connect() as conn:
        user = conn.execute(sa.select(users).where(users.c.email == email)).first()
    check = derive(data, user.salt if user else bytes(16))
    if not user or not hmac.compare_digest(check, user.password_hash):
        raise HTTPException(401, "Invalid email or password, or reviewer access expired.")
    with request.app.state.engine.begin() as conn:
        if config.personal() and user.scope == "demo":
            # Upgrade only after password verification. Never inherit public records or sessions.
            conn.execute(sessions.delete().where(sessions.c.email == email))
            conn.execute(
                users.update()
                .where(users.c.email == email, users.c.scope == "demo")
                .values(scope="personal_" + secrets.token_hex(16))
            )
        elif not identity(user.scope):
            raise HTTPException(401, "Reviewer access expired.")
        return issue(request, response, conn, email)


@router.post("/logout")
def logout(request: Request, response: Response):
    with request.app.state.engine.begin() as conn:
        revoke(request, conn)
    response.delete_cookie(COOKIE)
    return {"ok": True}
