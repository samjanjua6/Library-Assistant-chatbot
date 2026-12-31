from __future__ import annotations

# pyrefly: ignore [missing-import]
from fastapi import Depends, HTTPException, status
# pyrefly: ignore [missing-import]
from fastapi.security import OAuth2PasswordBearer
# pyrefly: ignore [missing-import]
from sqlalchemy.orm import Session

from .database import get_db
from .security import decode_access_token
from ..users.model import User


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/login")


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency: resolves a Bearer JWT from the Authorization header to a User row."""
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    user = get_current_user_ws(token, db)
    if user is None:
        raise exc
    return user


def get_current_user_ws(token: str | None, db: Session) -> User | None:
    """WebSocket variant: returns None instead of raising (browsers cannot receive HTTP 401 on WS)."""
    payload = decode_access_token(token) if token else None
    if payload is None or payload.get("sub") is None:
        return None
    user = db.get(User, int(payload["sub"]))
    # Tokens from before versions existed count as version 0
    if user is None or payload.get("ver", 0) != user.token_version:
        return None
    return user


def get_current_admin_user(user: User = Depends(get_current_user)) -> User:
    """Dependency to ensure the current user is an administrator."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The user doesn't have enough privileges"
        )
    return user
