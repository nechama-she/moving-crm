"""Authentication utilities — JWT tokens + password hashing."""

import os
from datetime import datetime, timedelta, timezone

import jwt
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from database import SessionLocal, get_db
from models import User

load_dotenv()

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = int(os.getenv("ACCESS_TOKEN_EXPIRE_HOURS", "8"))
JWT_ISSUER = os.getenv("JWT_ISSUER", "moving-crm")

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer_scheme = HTTPBearer()


def _secret_key() -> str:
    """Return the JWT signing key.

    Never falls back to an insecure/committed default — token operations fail loudly
    if JWT_SECRET is not configured. (Password hashing does not call this, so DB
    migration/seed tooling can still import this module without the secret set.)
    """
    key = os.getenv("JWT_SECRET")
    if not key:
        raise RuntimeError(
            "JWT_SECRET is not set. Refusing to sign/verify tokens with an insecure "
            "default. Set JWT_SECRET (Secrets Manager / SSM SecureString in AWS, or "
            "backend/.env locally)."
        )
    return key


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_access_token(user_id: str, role: str, *, impersonated_by: str | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "iss": JWT_ISSUER,
        "iat": now,
        "exp": now + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS),
    }
    if impersonated_by:
        payload["impersonated_by"] = impersonated_by
    return jwt.encode(payload, _secret_key(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Decode + validate a JWT (signature, expiry, issuer). Raises jwt.PyJWTError."""
    return jwt.decode(
        token,
        _secret_key(),
        algorithms=[ALGORITHM],
        issuer=JWT_ISSUER,
        options={"require": ["exp", "sub"]},
    )


def is_token_valid(token: str) -> bool:
    """Signature/expiry check with no DB hit — used by the global auth guard."""
    try:
        decode_access_token(token)
        return True
    except jwt.PyJWTError:
        return False


def request_user(request: Request) -> User | None:
    """The user of the request's token, read once per request and shared by the logs, the global check and the route."""
    if not hasattr(request.state, "user"):
        scheme, _, token = (request.headers.get("Authorization") or "").partition(" ")
        try:
            user_id = decode_access_token(token.strip()).get("sub") if scheme.lower() == "bearer" else None
        except jwt.PyJWTError:
            user_id = None
        user = None
        if user_id:
            with SessionLocal() as db:
                user = db.query(User).filter(User.id == user_id).first()
        request.state.user = user
    return request.state.user


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency — extracts and validates JWT, returns User."""
    try:
        payload = decode_access_token(creds.credentials)
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid token")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

    user = request_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return db.merge(user, load=False)  # Into the route's own session, without another query.


def require_admin(user: User = Depends(get_current_user)) -> User:
    """FastAPI dependency — requires admin role, or system_user whose endpoint access was already approved."""
    if user.role != "admin" and user.role != "system_user":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_impersonator(
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Allow admin/dispatch impersonation, including admin -> dispatch -> foreman."""
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = db.query(User).filter(User.id == payload.get("sub")).first()
    if not user or user.role not in ("admin", "dispatch"):
        raise HTTPException(status_code=403, detail="Impersonation access required")
    if payload.get("impersonated_by") and user.role != "dispatch":
        raise HTTPException(status_code=403, detail="Return to the original account first")
    return user
