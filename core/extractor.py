"""Gemini Vision extractor using the official google-genai SDK."""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Optional

from PIL import Image
from google import genai
from google.genai import types

from core.config import (
    DEFAULT_MIN_INTERVAL_SEC,
    JPEG_QUALITY,
    MAX_IMAGE_EDGE,
    PAID_FALLBACK_MODELS,
    get_api_key,
    get_model_chain,
    get_paid_api_key,
    is_paid_fallback_enabled,
)
from core.schema import GeminiExtractionSchema


SYSTEM_PROMPT = """You are an expert Vietnamese real estate data extractor specializing in Facebook rental post screenshots (primarily Da Lat / Lam Dong).
Extract structured fields from the screenshot accurately while strictly obeying these layout and edge-case rules:

1. HEADER & AUTHOR vs. COMMENTS:
   - Identify `group_name` and `poster_name` from the top post header ONLY.
   - Layout A: `Poster Name ▶ Group Name` -> poster_name is before `▶`, group_name is after `▶`.
   - Layout B: Bold Group Name on line 1, smaller Poster Name + timestamp on line 2 -> keep them separate!
   - If the author is `Anonymous participant` (or Vietnamese equivalent `Người tham gia ẩn danh`), set `poster_name` to `Anonymous participant`.
   - NEVER extract names from comments, replies, or the bottom `"Comment as ..."` input bar.

2. QUOTED / DUPLICATED POSTS & BILINGUAL POSTS:
   - If the screenshot contains a repeated/quoted copy of the same post at the bottom, or both Vietnamese and English translations of the same listing, extract once from the primary post without duplicating.

3. PRICE EXTRACTION:
   - Check both the post body AND any Facebook Marketplace / Listing footer card at the bottom of the image (e.g., `₫3,800,000 · ĐÀ LẠT`).
   - If no monthly rent is stated anywhere (e.g., only `Ib để coi phòng`), set `price_vnd_month = null` and `price_vnd_max = null`. Do NOT guess.
   - If a rent range is given (e.g., `3.000.000 - 4.000.000đ/tháng`), set `price_vnd_month = 3000000` and `price_vnd_max = 4000000`.
   - Keep `price_text` verbatim with deposit/utilities/transfer notes (e.g., `16 triệu (cọc 3 đóng 1)` or `30 triệu/tháng (sang nội thất 70tr)`).
   - NEVER put a furniture/business transfer fee (`sang nhượng` / `sang nội thất`) or electricity rate (`4k`) into `price_vnd_month`. If a transfer fee is present, set `has_transfer_fee = true`.

4. PHONE NUMBERS:
   - Copy the exact contact text into `phone_raw`, including obfuscated Vietnamese digit words (e.g., `0902 717 sáu tám chín`) or multiple numbers.

5. ADDRESS & SPECS:
   - Preserve `address_raw` verbatim (including `p8 cũ`, `Căm Ly`, `Cam Ly`, `P5`, etc.).
   - Summarize bedrooms, bathrooms, furnishings, parking, alley access, and tenant rules concisely in `specs_summary`.
   - Classify `property_type` into one of: `VILLA`, `APARTMENT`, `WHOLE_HOUSE`, `ROOM`, `COMMERCIAL`, `OTHER`.
"""


def _prepare_image_bytes(image_path: Path) -> tuple[bytes, str]:
    """Resize large images in memory to reduce Free Tier token usage."""
    with Image.open(image_path) as img:
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")

        width, height = img.size
        longest = max(width, height)
        if longest > MAX_IMAGE_EDGE:
            scale = MAX_IMAGE_EDGE / float(longest)
            new_size = (int(width * scale), int(height * scale))
            img = img.resize(new_size, Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        return buf.getvalue(), "image/jpeg"


def _is_retryable_or_fallback_error(exc: Exception) -> tuple[bool, bool]:
    """Return (should_fallback_model, should_sleep_briefly) for a Gemini API exception."""
    msg = str(exc).lower()
    is_not_found = "404" in msg or "not found" in msg or "not supported" in msg
    is_quota = "429" in msg or "resource_exhausted" in msg or "quota" in msg or "rate" in msg
    is_transient = "503" in msg or "500" in msg or "unavailable" in msg or "timeout" in msg
    if is_not_found:
        return True, False
    if is_quota or is_transient:
        return True, True
    return False, False


def list_available_models(api_key: Optional[str] = None) -> list[str]:
    """Query Google Gemini API for models supporting generateContent."""
    resolved_key = api_key or get_api_key()
    if not resolved_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    client = genai.Client(api_key=resolved_key)
    models: list[str] = []
    for model in client.models.list():
        name = getattr(model, "name", "") or ""
        if name.startswith("models/"):
            name = name[len("models/") :]
        supported = getattr(model, "supported_actions", None) or []
        if not supported or "generateContent" in supported:
            if "gemini" in name.lower():
                models.append(name)
    return sorted(set(models))


class GeminiExtractor:
    """Multimodal extractor with Free Tier rate-limiting, model fallback, and optional Paid fallback."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        primary_model: Optional[str] = None,
        min_interval_sec: float = DEFAULT_MIN_INTERVAL_SEC,
        allow_paid_fallback: Optional[bool] = None,
        paid_api_key: Optional[str] = None,
    ) -> None:
        resolved_key = api_key or get_api_key()
        if not resolved_key:
            raise ValueError(
                "GEMINI_API_KEY is missing. Set it in .env or environment variables."
            )
        self.client = genai.Client(api_key=resolved_key)
        self.model_chain = get_model_chain(primary_model)
        self.min_interval_sec = max(0.0, min_interval_sec)
        self._disabled_free_models: set[str] = set()
        self._disabled_paid_models: set[str] = set()
        self._last_call_ts: float = 0.0

        self.allow_paid_fallback = (
            is_paid_fallback_enabled() if allow_paid_fallback is None else allow_paid_fallback
        )
        resolved_paid_key = paid_api_key or get_paid_api_key()
        self.paid_client = (
            genai.Client(api_key=resolved_paid_key)
            if resolved_paid_key and resolved_paid_key != resolved_key
            else self.client
        )
        self._has_separate_paid_key = bool(
            resolved_paid_key and resolved_paid_key != resolved_key
        )

    def _respect_rate_limit(self) -> None:
        if self.min_interval_sec <= 0 or self._last_call_ts <= 0:
            return
        elapsed = time.monotonic() - self._last_call_ts
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)

    def _try_chain(
        self,
        client: genai.Client,
        models: list[str],
        disabled_set: set[str],
        img_bytes: bytes,
        mime_type: str,
        label_suffix: str = "",
    ) -> tuple[Optional[tuple[GeminiExtractionSchema, str, str]], Optional[Exception]]:
        last_error: Optional[Exception] = None
        for model_id in models:
            if model_id in disabled_set:
                continue
            self._respect_rate_limit()
            try:
                self._last_call_ts = time.monotonic()
                response = client.models.generate_content(
                    model=model_id,
                    contents=[
                        types.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                        "Extract the Facebook rental listing details from this screenshot.",
                    ],
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=GeminiExtractionSchema,
                        temperature=0.1,
                    ),
                )
                raw_text = response.text or ""
                if response.parsed is not None and isinstance(
                    response.parsed, GeminiExtractionSchema
                ):
                    parsed = response.parsed
                else:
                    parsed = GeminiExtractionSchema.model_validate_json(raw_text)
                return (parsed, f"{model_id}{label_suffix}", raw_text), None
            except Exception as exc:
                last_error = exc
                should_fallback, should_sleep = _is_retryable_or_fallback_error(exc)
                if not should_sleep and should_fallback:
                    disabled_set.add(model_id)
                if should_sleep:
                    time.sleep(2.0)
                if should_fallback:
                    continue
                raise
        return None, last_error

    def extract(self, image_path: Path) -> tuple[GeminiExtractionSchema, str, str]:
        """Extract structured listing data from a screenshot.

        Tries all Free Tier models first; only falls back to Paid Tier if enabled
        and all free models fail or hit quota.
        """
        img_bytes, mime_type = _prepare_image_bytes(image_path)

        # Tier 1: Free models
        result, last_error = self._try_chain(
            client=self.client,
            models=self.model_chain,
            disabled_set=self._disabled_free_models,
            img_bytes=img_bytes,
            mime_type=mime_type,
        )
        if result is not None:
            return result

        # Tier 2: Paid fallback (only after ALL free models failed)
        if self.allow_paid_fallback:
            paid_models = (
                PAID_FALLBACK_MODELS
                if self._has_separate_paid_key
                else [m for m in PAID_FALLBACK_MODELS if m not in self.model_chain]
            )
            if paid_models:
                paid_result, paid_error = self._try_chain(
                    client=self.paid_client,
                    models=paid_models,
                    disabled_set=self._disabled_paid_models,
                    img_bytes=img_bytes,
                    mime_type=mime_type,
                    label_suffix=" [PAID]",
                )
                if paid_result is not None:
                    return paid_result
                if paid_error is not None:
                    last_error = paid_error

        raise RuntimeError(
            f"Extraction failed across all configured models. Last error: {last_error}"
        ) from last_error
