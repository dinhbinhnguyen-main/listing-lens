"""Deterministic normalization and validation for extracted listing data."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from core.schema import GeminiExtractionSchema, RecordStatus

VIET_DIGIT_WORDS: dict[str, str] = {
    "khong": "0",
    "không": "0",
    "linh": "0",
    "le": "0",
    "lẻ": "0",
    "mot": "1",
    "một": "1",
    "mốt": "1",
    "hai": "2",
    "ba": "3",
    "bon": "4",
    "bốn": "4",
    "tu": "4",
    "tư": "4",
    "nam": "5",
    "năm": "5",
    "lam": "5",
    "lăm": "5",
    "nham": "5",
    "nhăm": "5",
    "sau": "6",
    "sáu": "6",
    "bay": "7",
    "bảy": "7",
    "bẩy": "7",
    "tam": "8",
    "tám": "8",
    "chin": "9",
    "chín": "9",
}

CRITICAL_REVIEW_REASONS = {
    "MISSING_PRICE",
    "MISSING_PHONE",
    "TRANSFER_FEE_MIXED",
    "SUSPICIOUS_PRICE",
    "SHORT_TERM_SUSPECTED",
}

MIN_REASONABLE_RENT_VND = 500_000
MAX_REASONABLE_RENT_VND = 500_000_000


@dataclass
class NormalizedResult:
    phone: Optional[str]
    price_vnd_month: Optional[int]
    price_vnd_max: Optional[int]
    status: str
    review_reason: Optional[str]


def _replace_vietnamese_digit_words(text: str) -> str:
    """Replace Vietnamese digit words with ASCII digits for phone parsing."""
    tokens = re.split(r"(\s+|[,;/|()\-]+)", text.lower())
    converted: list[str] = []
    for token in tokens:
        cleaned = token.strip()
        if cleaned in VIET_DIGIT_WORDS:
            converted.append(VIET_DIGIT_WORDS[cleaned])
        else:
            converted.append(token)
    return "".join(converted)


def normalize_phones(phone_raw: Optional[str]) -> Optional[str]:
    """Extract and normalize Vietnamese 10-digit phone numbers from raw contact text.

    Handles dots, spaces, dashes, '+84' prefix, and Vietnamese digit words
    such as '0902 717 sáu tám chín' or '0902 074 bốn 9 chín'.
    """
    if not phone_raw:
        return None

    replaced = _replace_vietnamese_digit_words(phone_raw)
    # Split into candidate segments if multiple contacts are separated by newline, comma, slash, or '&'
    segments = re.split(r"[\n,;/&]+", replaced)

    found: list[str] = []
    for seg in segments:
        # Normalize +84 or 84 prefix when followed by 9 digits
        seg_no_sep = re.sub(r"[\s.\-()]+", "", seg)
        # Find sequences of digits or +84 followed by digits
        candidates = re.findall(r"(?:\+?84|0)\d{8,10}", seg_no_sep)
        for cand in candidates:
            digits = cand
            if digits.startswith("+84"):
                digits = "0" + digits[3:]
            elif digits.startswith("84") and len(digits) == 11:
                digits = "0" + digits[2:]
            if len(digits) == 10 and digits.startswith("0") and digits not in found:
                found.append(digits)

    return ", ".join(found) if found else None


def normalize_and_validate(extracted: GeminiExtractionSchema) -> NormalizedResult:
    """Normalize phone numbers, validate price bounds, and compute review status."""
    phone = normalize_phones(extracted.phone_raw)

    price_min = extracted.price_vnd_month
    price_max = extracted.price_vnd_max

    if price_min is None and price_max is not None:
        price_min = price_max
    if price_min is not None and price_max is not None and price_max < price_min:
        price_min, price_max = price_max, price_min
    if price_min is not None and price_max is None:
        price_max = price_min

    reasons: list[str] = []
    if price_min is None:
        reasons.append("MISSING_PRICE")
    elif price_min < MIN_REASONABLE_RENT_VND or price_min > MAX_REASONABLE_RENT_VND:
        reasons.append("SUSPICIOUS_PRICE")

    if phone is None:
        reasons.append("MISSING_PHONE")

    if price_min is not None and price_max is not None and price_max > price_min:
        reasons.append("PRICE_RANGE")

    if extracted.has_transfer_fee:
        reasons.append("TRANSFER_FEE_MIXED")

    if extracted.is_short_term_suspected:
        reasons.append("SHORT_TERM_SUSPECTED")

    has_critical = any(r in CRITICAL_REVIEW_REASONS for r in reasons)
    status = RecordStatus.NEEDS_REVIEW.value if has_critical else RecordStatus.OK.value
    review_reason = ", ".join(reasons) if reasons else None

    return NormalizedResult(
        phone=phone,
        price_vnd_month=price_min,
        price_vnd_max=price_max,
        status=status,
        review_reason=review_reason,
    )
