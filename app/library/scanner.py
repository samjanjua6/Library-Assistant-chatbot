"""An Android phone as the barcode scanner of the librarian desk.

The phone runs Binary Eye, an open source scanner (https://github.com/markusfisch/BinaryEye, version
1.76 or newer), which posts each barcode to an address. The desk listens on a WebSocket and types the
barcode into its scan box. Phone and desk belong together through a key that the phone reads from the screen.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import socket
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel

from ..core.database import SessionLocal
from ..core.deps import get_current_admin_user, get_current_user_ws
from ..core.security import signing_key
from ..users.model import User

router = APIRouter(tags=["Phone scanner"])

KEY_DAYS = 30
ANSWER_SECONDS = 4   # the phone itself gives up after ten
LONGEST_BARCODE = 100
# Shown on the phone, which does not say which language it uses
DESK_CLOSED = "Open the librarian desk on the computer, then send again. / کمپیوٹر پر لائبریرین ڈیسک کھولیں، پھر دوبارہ بھیجیں۔"
KEY_REFUSED = "This phone is no longer connected. Scan the code at the desk again. / یہ فون اب منسلک نہیں۔ ڈیسک پر کوڈ دوبارہ سکین کریں۔"


# --- Keys: "user-expiry-name-signature". They can only send barcodes to the desk of that user ---

def _signature(user: User, expires: str, name: str) -> str:
    text = f"phone scanner:{user.id}:{user.token_version}:{expires}:{name}"
    return hmac.new(signing_key().encode(), text.encode(), hashlib.sha256).hexdigest()[:32]


def new_key(user: User) -> str:
    expires, name = f"{int(time.time()) + KEY_DAYS * 86400:x}", secrets.token_hex(8)
    return f"{user.id}-{expires}-{name}-{_signature(user, expires, name)}"


def key_owner(key: str) -> int | None:
    """The librarian this key belongs to. None if it is wrong, too old, or the person lost their access."""
    try:
        number, expires, name, signature = key.split("-")
        if not key.isascii() or int(expires, 16) < time.time():
            return None
        user_id = int(number)
    except ValueError:
        return None
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None or not user.is_admin or not hmac.compare_digest(signature, _signature(user, expires, name)):
            return None
        return user.id


# --- Open desks ---

class Desk:
    """One browser tab that shows the librarian desk."""
    def __init__(self, socket: WebSocket):
        self.socket = socket
        self.waiting: dict[str, asyncio.Future] = {}


# Tabs by key, the one used last at the end. The web server is a single process, so memory is enough
_desks: dict[str, list[Desk]] = {}
_received: deque[str] = deque(maxlen=500)


async def _deliver(key: str, scan_id: str, text: str) -> bool:
    """Hand a barcode to one tab only: two tabs would issue the same book twice."""
    if f"{key} {scan_id}" in _received:
        return True  # the phone sends again when it missed our answer
    if not _desks.get(key):
        return False
    desk = _desks[key][-1]
    answer = desk.waiting[scan_id] = asyncio.get_running_loop().create_future()
    try:
        await desk.socket.send_json({"id": scan_id, "text": text})
        await asyncio.wait_for(answer, ANSWER_SECONDS)
    except (asyncio.TimeoutError, WebSocketDisconnect, RuntimeError):
        return False
    finally:
        desk.waiting.pop(scan_id, None)
    _received.append(f"{key} {scan_id}")
    return True


@router.websocket("/ws/scanner")
async def scanner_socket(websocket: WebSocket, token: str = Query(""), key: str = Query("")):
    """The librarian desk waits here for barcodes."""
    def signed_in() -> int | None:
        with SessionLocal() as db:
            user = get_current_user_ws(token, db)
            return user.id if user and user.is_admin else None

    user_id = await run_in_threadpool(signed_in)
    owner = await run_in_threadpool(key_owner, key)
    # Accepted before it is refused: a browser only sees the reason of a connection that was open
    await websocket.accept()
    if user_id is None:
        return await websocket.close(code=4401)
    if owner != user_id:
        return await websocket.close(code=4403)

    desk = Desk(websocket)
    desks = _desks.setdefault(key, [])
    desks.append(desk)
    try:
        while True:
            message = await websocket.receive_json()
            answer = desk.waiting.get(str(message.get("got")))
            if answer and not answer.done():
                answer.set_result(True)
            if message.get("here"):  # the librarian turned to this tab
                desks.remove(desk)
                desks.append(desk)
    except (WebSocketDisconnect, ValueError, AttributeError):
        pass
    finally:
        desks.remove(desk)
        if not desks and _desks.get(key) is desks:
            del _desks[key]


# --- Requests of the phone ---

class Scan(BaseModel):
    """What Binary Eye sends, as far as it matters here."""
    content: str = Field(default="", max_length=10_000)
    scanId: str = Field(default="", max_length=100)


@router.post("/api/library/scan/{key}")
async def receive_scan(key: str, scan: Scan):
    """A barcode from the phone. The phone scans on after a 2xx answer, and otherwise shows the text and can send again."""
    if await run_in_threadpool(key_owner, key) is None:
        return PlainTextResponse(KEY_REFUSED, status_code=403)
    text = scan.content.strip()[:LONGEST_BARCODE]
    if text and not await _deliver(key, scan.scanId or secrets.token_hex(8), text):
        return PlainTextResponse(DESK_CLOSED, status_code=409)
    return Response(status_code=204)


@router.get("/api/library/scan/{key}")
async def phone_opened(key: str):
    """For the page the phone shows before it starts scanning."""
    if await run_in_threadpool(key_owner, key) is None:
        raise HTTPException(403, "This phone is no longer connected. Scan the code at the desk again.")
    for desk in list(_desks.get(key, [])):
        try:
            await desk.socket.send_json({"phone": True})
        except (WebSocketDisconnect, RuntimeError):
            pass
    return {"desk_open": bool(_desks.get(key))}


# --- Connecting a phone at the desk ---

class Pairing(BaseModel):
    site: str = Field(max_length=200)  # the address in the browser of the desk
    key: str = Field(default="", max_length=200)
    urdu: bool = False


def _own_address() -> str | None:
    """This computer's address in the local network. Nothing is sent: the system only picks a way out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return None


def _answers(address: str, port: int) -> bool:
    try:
        with socket.create_connection((address, port), timeout=1):
            return True
    except OSError:
        return False


def _qr_path(text: str) -> tuple[str, int]:
    """The dark squares of a QR code as an SVG path, and how many squares it is wide."""
    code = QRCode(None, QRErrorCorrectLevel.M)
    code.addData(text)
    code.make()
    size = code.getModuleCount()
    return "".join(f"M{x} {y}h1v1h-1z" for y in range(size) for x in range(size) if code.isDark(y, x)), size


@router.post("/api/library/desk/scanner")
def connect_phone(pairing: Pairing, user: User = Depends(get_current_admin_user)):
    """The code that a phone scans to become the scanner of this desk."""
    try:
        site = urlsplit(pairing.site)
        port = site.port
    except ValueError:
        raise HTTPException(422, "Unknown address")
    if site.scheme not in ("http", "https") or not site.hostname:
        raise HTTPException(422, "Unknown address")
    origin, reachable = f"{site.scheme}://{site.netloc}", True
    if site.hostname in ("localhost", "127.0.0.1", "::1"):
        # For the phone "localhost" is the phone itself
        port = port or (443 if site.scheme == "https" else 80)
        address = _own_address()
        reachable = bool(address) and _answers(address, port)
        origin = f"{site.scheme}://{address}:{port}"
    key = pairing.key if key_owner(pairing.key) == user.id else new_key(user)
    link = f"{origin}/scanner?lang={'ur' if pairing.urdu else 'en'}#{key}"
    path, size = _qr_path(link)
    return {"key": key, "reachable": reachable, "address": origin, "link": link, "qr": path, "size": size}
