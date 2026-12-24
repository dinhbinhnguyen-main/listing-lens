"""Pydantic schemas and enums for structured extraction and storage."""

from __future__ import annotations

from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class PropertyType(str, Enum):
    VILLA = "VILLA"
    APARTMENT = "APARTMENT"
    WHOLE_HOUSE = "WHOLE_HOUSE"
    ROOM = "ROOM"
    COMMERCIAL = "COMMERCIAL"
    OTHER = "OTHER"


class RecordStatus(str, Enum):
    OK = "OK"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    REVIEWED = "REVIEWED"


class GeminiExtractionSchema(BaseModel):
    """Structured output schema returned by Gemini Vision."""

    group_name: Optional[str] = Field(
        default=None,
        description="Facebook group name if posted in a group; null otherwise.",
    )
    poster_name: Optional[str] = Field(
        default=None,
        description="Post author name from the post header (or 'Anonymous participant'). Never take names from comments or 'Comment as ...'.",
    )
    phone_raw: Optional[str] = Field(
        default=None,
        description="Verbatim contact phone text or instruction (e.g. '0902 717 sáu tám chín', 'Ib để coi phòng').",
    )
    address_raw: Optional[str] = Field(
        default=None,
        description="Verbatim address text from the post without altering spelling (e.g. 'đường Trần Đại Nghĩa, p8 cũ').",
    )
    property_type: PropertyType = Field(
        default=PropertyType.OTHER,
        description="Standardized property category.",
    )
    price_text: Optional[str] = Field(
        default=None,
        description="Original price text including deposit, utility, or transfer fee notes.",
    )
    price_vnd_month: Optional[int] = Field(
        default=None,
        description="Monthly rent in VND (integer). Use lower bound if a range is given. Null if not stated.",
    )
    price_vnd_max: Optional[int] = Field(
        default=None,
        description="Upper bound monthly rent in VND if a price range is given; otherwise null or equal to price_vnd_month.",
    )
    specs_summary: Optional[str] = Field(
        default=None,
        description="Concise summary of bedrooms, bathrooms, furnishings, parking, alley width, and rules.",
    )
    has_transfer_fee: bool = Field(
        default=False,
        description="True if post mentions furniture/business transfer fee (sang nhượng / sang nội thất) alongside rent.",
    )
    is_short_term_suspected: bool = Field(
        default=False,
        description="True if post appears to be daily/short-term homestay rental rather than monthly lease.",
    )
    extraction_notes: Optional[str] = Field(
        default=None,
        description="Any brief note about ambiguity (e.g. price read from Marketplace footer card).",
    )
