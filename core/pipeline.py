"""Shared ingestion pipeline for both CLI and Streamlit UI."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.config import IMAGES_DIR, PROJECT_ROOT, SUPPORTED_EXTENSIONS
from core.db import ListingDB
from core.extractor import GeminiExtractor
from core.normalizer import normalize_and_validate


@dataclass
class IngestItemResult:
    source_path: Path
    status: str  # "IMPORTED", "SKIPPED_DUPLICATE", "DRY_RUN", "ERROR"
    listing_id: Optional[int] = None
    record: Optional[dict] = None
    error: Optional[str] = None


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def collect_image_paths(inputs: Iterable[str | Path]) -> list[Path]:
    """Expand files and directories recursively into a deduplicated list of image paths."""
    collected: list[Path] = []
    seen: set[Path] = set()

    for raw in inputs:
        path = Path(raw).expanduser().resolve()
        if not path.exists():
            continue
        if path.is_file():
            if path.suffix.lower() in SUPPORTED_EXTENSIONS and path not in seen:
                seen.add(path)
                collected.append(path)
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                if (
                    child.is_file()
                    and child.suffix.lower() in SUPPORTED_EXTENSIONS
                    and child not in seen
                ):
                    seen.add(child)
                    collected.append(child)
    return collected


def _store_image_copy(source_path: Path, file_hash: str) -> str:
    """Copy source image into data/images/YYYY/MM/<hash16>.<ext> and return relative path."""
    now = datetime.now()
    target_dir = IMAGES_DIR / f"{now.year:04d}" / f"{now.month:02d}"
    target_dir.mkdir(parents=True, exist_ok=True)
    ext = source_path.suffix.lower() or ".jpg"
    target_path = target_dir / f"{file_hash[:16]}{ext}"
    if not target_path.exists():
        shutil.copy2(source_path, target_path)
    return str(target_path.relative_to(PROJECT_ROOT))


def process_images(
    image_paths: list[Path],
    db: ListingDB,
    extractor: GeminiExtractor,
    reprocess: bool = False,
    dry_run: bool = False,
    progress_callback: Optional[Callable[[int, int, IngestItemResult], None]] = None,
) -> list[IngestItemResult]:
    """Run deduplication, AI extraction, normalization, and persistence on a batch of images."""
    results: list[IngestItemResult] = []
    total = len(image_paths)

    for idx, src in enumerate(image_paths, start=1):
        try:
            file_hash = compute_sha256(src)
            if not reprocess and not dry_run and db.hash_exists(file_hash):
                item = IngestItemResult(
                    source_path=src,
                    status="SKIPPED_DUPLICATE",
                    record=db.get_by_hash(file_hash),
                )
                results.append(item)
                if progress_callback:
                    progress_callback(idx, total, item)
                continue

            extracted, model_used, raw_json = extractor.extract(src)
            normalized = normalize_and_validate(extracted)

            rel_image_path = (
                str(src) if dry_run else _store_image_copy(src, file_hash)
            )

            record_data = {
                "file_hash": file_hash,
                "image_path": rel_image_path,
                "original_filename": src.name,
                "group_name": extracted.group_name,
                "poster_name": extracted.poster_name,
                "phone": normalized.phone,
                "phone_raw": extracted.phone_raw,
                "address_raw": extracted.address_raw,
                "property_type": extracted.property_type.value,
                "price_text": extracted.price_text,
                "price_vnd_month": normalized.price_vnd_month,
                "price_vnd_max": normalized.price_vnd_max,
                "specs_summary": extracted.specs_summary,
                "status": normalized.status,
                "review_reason": normalized.review_reason,
                "model_used": model_used,
                "raw_json": raw_json,
            }

            if dry_run:
                item = IngestItemResult(
                    source_path=src,
                    status="DRY_RUN",
                    record=record_data,
                )
            else:
                listing_id = db.upsert_listing(record_data)
                record_data["id"] = listing_id
                item = IngestItemResult(
                    source_path=src,
                    status="IMPORTED",
                    listing_id=listing_id,
                    record=record_data,
                )

            results.append(item)
            if progress_callback:
                progress_callback(idx, total, item)

        except Exception as exc:
            item = IngestItemResult(
                source_path=src,
                status="ERROR",
                error=str(exc),
            )
            results.append(item)
            if progress_callback:
                progress_callback(idx, total, item)

    return results
