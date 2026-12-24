"""Configuration and constants for screenshot_analyze."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = PROJECT_ROOT / "data"
IMAGES_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "listings.db"

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

FREE_MODEL_CHAIN = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]

PAID_FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-pro-latest",
]

DEFAULT_MODEL_CHAIN = FREE_MODEL_CHAIN

MAX_IMAGE_EDGE = 1600
JPEG_QUALITY = 85
DEFAULT_MIN_INTERVAL_SEC = float(os.getenv("GEMINI_MIN_INTERVAL_SEC", "4.5"))


def get_api_key() -> str | None:
    """Return GEMINI_API_KEY from environment if set and non-empty."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key_here":
        return None
    return key


def get_paid_api_key() -> str | None:
    """Return optional GEMINI_PAID_API_KEY for billing-enabled fallback."""
    key = os.getenv("GEMINI_PAID_API_KEY", "").strip()
    if not key or key == "your_paid_api_key_here":
        return None
    return key


def is_paid_fallback_enabled() -> bool:
    """Return True if paid fallback is explicitly enabled or a separate paid key is set."""
    raw = os.getenv("ALLOW_PAID_FALLBACK", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    return get_paid_api_key() is not None


def get_model_chain(primary_model: str | None = None) -> list[str]:
    """Return ordered list of free-tier Gemini model IDs starting with primary_model."""
    env_primary = os.getenv("GEMINI_PRIMARY_MODEL", "").strip()
    chosen = primary_model or env_primary or FREE_MODEL_CHAIN[0]
    chain = [chosen]
    for model_id in FREE_MODEL_CHAIN:
        if model_id not in chain:
            chain.append(model_id)
    return chain
