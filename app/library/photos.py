"""Member photos: every upload becomes one small JPEG, so nothing else from the file is kept."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

from .circulation import LibraryError

MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 50_000_000
PHOTO_SIZE = (300, 400)


def make_photo(data: bytes) -> bytes:
    """Crop a picture to the shape of a passport photo. The new file has no location or camera details."""
    if len(data) > MAX_PHOTO_BYTES:
        raise LibraryError(f"The photo is too large. Choose one below {MAX_PHOTO_BYTES // 1024 // 1024} MB.")
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as original:
            if original.width * original.height > MAX_PIXELS:
                raise LibraryError("The photo has too many pixels. Choose a smaller one.")
            upright = ImageOps.exif_transpose(original).convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise LibraryError("This file is not a JPEG, PNG or WebP picture.")
    cropped = ImageOps.fit(upright, PHOTO_SIZE, centering=(0.5, 0.3))  # faces are usually above the middle
    photo = Image.new("RGB", PHOTO_SIZE, "white")
    photo.paste(cropped, mask=cropped)
    out = io.BytesIO()
    photo.save(out, "JPEG", quality=85)
    return out.getvalue()
