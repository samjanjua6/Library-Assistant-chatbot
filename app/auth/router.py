from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import hash_password, token_for, verify_password
from ..users.model import User
from ..users.schemas import UserRead, UserSignup
from .schemas import LoginRequest, TokenResponse


router = APIRouter(tags=["Auth"])


@router.post("/signup", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def signup(payload: UserSignup, db: Session = Depends(get_db)):
    """Register a new user. Rejects duplicate username or email."""
    email = payload.email.lower()
    existing = db.query(User).filter(
        or_(User.username == payload.username, func.lower(User.email) == email)
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already exists",
        )

    user = User(
        username=payload.username,
        email=email,
        hashed_password=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    """Authenticate and return a signed JWT."""
    identifier = payload.username_or_email.strip()
    # Can be more than one: a username may look like someone's email, and older accounts
    # may have the same email in different capitals. The password decides.
    matches = db.query(User).filter(
        or_(User.username == identifier, func.lower(User.email) == identifier.lower())
    ).order_by(User.id).all()
    user = next(
        (u for u in matches if u.hashed_password and verify_password(payload.password, u.hashed_password)), None
    )
    if user is None:
        detail = "This account uses Google Sign-In. Please use the 'Continue with Google' button." \
            if matches and not any(u.hashed_password for u in matches) else "Invalid credentials"
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
        )

    token = token_for(user)
    return TokenResponse(access_token=token, user=user)
