from __future__ import annotations

import logging
import re
import urllib.parse

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import get_db
from ..core.security import token_for
from ..users.model import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth/google", tags=["Google OAuth"])

GOOGLE_AUTH_URL  = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_INFO_URL  = "https://oauth2.googleapis.com/tokeninfo"


@router.get("/login")
def google_login():
    """Redirect browser to Google's OAuth consent screen."""
    params = {
        "client_id":     settings.GOOGLE_CLIENT_ID,
        "redirect_uri":  settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope":         "openid email profile",
        "access_type":   "offline",
        "prompt":        "select_account",
    }
    url = GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params)
    return RedirectResponse(url)


def _failed(reason: str) -> RedirectResponse:
    """Back to the sign-in page, which explains it. The reason is for the log."""
    logger.warning("Google sign-in failed: %s", reason)
    return RedirectResponse("/login?google=failed")


@router.get("/callback")
def google_callback(code: str | None = None, db: Session = Depends(get_db)):
    """Exchange Google auth code → verify identity → issue Zylo JWT → redirect to /chat."""

    if not code:  # they pressed Cancel at Google
        return _failed("no code")

    # 1. Exchange authorization code for tokens
    try:
        token_resp = httpx.post(GOOGLE_TOKEN_URL, data={
            "code":          code,
            "client_id":     settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri":  settings.GOOGLE_REDIRECT_URI,
            "grant_type":    "authorization_code",
        })
        token_resp.raise_for_status()
        token_data = token_resp.json()
    except Exception as exc:
        return _failed(f"token exchange: {exc}")

    id_token = token_data.get("id_token")
    if not id_token:
        return _failed("no id_token in the answer")

    # 2. Validate id_token and extract user info via Google's tokeninfo endpoint
    try:
        info_resp = httpx.get(GOOGLE_INFO_URL, params={"id_token": id_token})
        info_resp.raise_for_status()
        google_user = info_resp.json()
    except Exception as exc:
        return _failed(f"token validation: {type(exc).__name__}")

    google_id = google_user.get("sub")
    email     = (google_user.get("email") or "").lower()
    name      = google_user.get("name", "")

    if not google_id or not email:
        return _failed("incomplete profile")
    if str(google_user.get("email_verified")).lower() != "true":
        return _failed("Google has not verified the email address")

    # 3. Find or create the user
    # First try to match by google_id, then fall back to email (to link existing accounts)
    user = db.query(User).filter(User.google_id == google_id).first()

    if not user:
        user = db.query(User).filter(func.lower(User.email) == email).order_by(
            (User.email == email).desc(), User.id
        ).first()
        if user:
            # Link Google account to existing email-based user. Signing up does not prove who owns
            # the email, so whoever chose the password loses access: only Google has checked it.
            user.google_id = google_id
            user.hashed_password = None
            user.token_version += 1
            db.commit()

    if not user:
        # Brand-new user — create one
        username = _unique_username(name, email, db)
        user = User(
            username=username,
            email=email,
            google_id=google_id,
            hashed_password=None,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    # 4. Issue a Zylo JWT and redirect to the chat page
    zylo_token = token_for(user)
    redirect_url = (
        "/chat"
        f"?token={urllib.parse.quote(zylo_token)}"
        f"&username={urllib.parse.quote(user.username)}"
    )
    return RedirectResponse(redirect_url)


# ── helpers ───────────────────────────────────────────────────────────────────

def _unique_username(name: str, email: str, db: Session) -> str:
    """Derive a unique username from the Google display name or email prefix."""
    # Lowercase, strip non-alphanumeric, cap at 40 chars
    base = re.sub(r"[^a-z0-9]", "", name.lower().replace(" ", ""))[:40]
    if not base:
        base = re.sub(r"[^a-z0-9]", "", email.split("@")[0].lower())[:40]
    if not base:
        base = "user"

    candidate = base
    counter   = 1
    while db.query(User).filter(User.username == candidate).first():
        candidate = f"{base}{counter}"
        counter  += 1
    return candidate
