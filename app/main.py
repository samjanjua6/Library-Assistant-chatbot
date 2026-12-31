from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from .core.database import Base, SessionLocal, engine, upgrade_schema
from .users.model import User  # noqa: F401
from .chat.model import ChatSession, ChatMessage, SessionDocument  # noqa: F401
from .library.model import Book, Loan, Hold  # noqa: F401
from .auth.router import router as auth_router
from .auth.google import router as google_router
from .chat.router import router as chat_router
from .chat.upload import fail_interrupted_uploads
from .users.router import router as users_router
from .library.circulation import LibraryError, upgrade_library
from .library.desk import router as desk_router
from .library.router import router as library_router
from .library.rag import ingest_documents
from .library.scanner import router as scanner_router
from .worker.router import router as worker_router


Base.metadata.create_all(bind=engine)
upgrade_schema()
with SessionLocal() as _db:
    upgrade_library(_db)

# Automatically ingest any loose files in the knowledge_base directory on startup
# (ChromaDB upsert is idempotent, so this won't duplicate existing chunks)
ingest_documents()
fail_interrupted_uploads()

app = FastAPI(
    title="Kitabdar",
    description="A secure chat app with JWT-authenticated WebSocket and a React + Tailwind frontend.",
    version="2.0.0",
)

app.include_router(auth_router)
app.include_router(google_router)
app.include_router(chat_router)
app.include_router(users_router)
app.include_router(library_router)
app.include_router(desk_router)
app.include_router(scanner_router)
app.include_router(worker_router)


@app.exception_handler(LibraryError)
def library_rule_broken(request: Request, error: LibraryError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.exception_handler(IntegrityError)
def saved_at_the_same_time(request: Request, error: IntegrityError) -> JSONResponse:
    """Two people saved the same number or name at the same moment."""
    return JSONResponse({"detail": "Someone else just saved the same entry. Please try again."}, status_code=409)


# ── Static files ───────────────────────────────────────────────────────────────
# The React + Vite SPA builds to frontend/dist/.
# /assets → frontend/dist/assets (Vite JS/CSS bundles)
frontend_dist   = Path(__file__).resolve().parent.parent / "frontend" / "dist"
frontend_assets = frontend_dist / "assets"

app.mount("/assets", StaticFiles(directory=frontend_assets), name="assets")

# ── CORS ───────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── SPA routes ─────────────────────────────────────────────────────────────────
def _spa() -> FileResponse:
    """Return the React SPA shell — React Router handles client-side routing."""
    return FileResponse(frontend_dist / "index.html")


@app.get("/", include_in_schema=False)
def home():
    """Landing page (React SPA)."""
    return _spa()


@app.get("/login", include_in_schema=False)
def login_page():
    """Login / Sign-up page (React SPA)."""
    return _spa()


@app.get("/chat", include_in_schema=False)
def chat_page():
    """Chat page (React SPA — auth guard runs in the browser)."""
    return _spa()


@app.get("/books", include_in_schema=False)
def books_page():
    """Find books (React SPA)."""
    return _spa()


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    """Dashboard page (React SPA)."""
    return _spa()


@app.get("/desk", include_in_schema=False)
def desk_page():
    """Librarian desk (React SPA)."""
    return _spa()


@app.get("/scanner", include_in_schema=False)
def scanner_page():
    """What a phone shows before it scans for the desk (React SPA)."""
    return _spa()


@app.get("/admin", include_in_schema=False)
def admin_page():
    """Admin page (React SPA)."""
    return _spa()
