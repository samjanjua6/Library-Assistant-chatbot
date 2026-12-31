import os
import tempfile
import threading
import logging

logger = logging.getLogger(__name__)

# Global instances so they are loaded into memory once on startup
_ocr_engine = None
_ocr_lock = threading.Lock()

def get_ocr_engine():
    global _ocr_engine
    if _ocr_engine is None:
        try:
            from paddleocr import PaddleOCR
            logger.info("Initializing PaddleOCR engine (CPU)...")
            # lang='en' downloads english models.
            # use_textline_orientation=True is good for rotated book covers or receipts.
            # enable_mkldnn=False fixes a known CPU crash in PaddlePaddle 3.0+
            _ocr_engine = PaddleOCR(use_textline_orientation=True, lang='en', enable_mkldnn=False)
            logger.info("PaddleOCR engine initialized successfully.")
        except Exception as e:
            logger.error(f"Failed to initialize PaddleOCR: {e}")
            raise e
    return _ocr_engine

def extract_text_from_image(file_bytes: bytes) -> str:
    """
    Takes raw image bytes, saves to a temporary file,
    runs PaddleOCR to extract text, and returns a single concatenated string.
    """
    # PaddleOCR requires a file path (or numpy array).
    # Writing to a secure temporary file is the easiest way.
    fd, temp_path = tempfile.mkstemp(suffix=".png")
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(file_bytes)

        # One image at a time: the engine is shared and not safe to use from two threads
        with _ocr_lock:
            pages = get_ocr_engine().predict(temp_path)
        return "\n".join(line for page in pages for line in page["rec_texts"])
    finally:
        # Clean up temp file
        if os.path.exists(temp_path):
            os.remove(temp_path)
