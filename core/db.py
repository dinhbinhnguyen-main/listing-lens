"""SQLite WAL database layer for rental_listings."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.config import DB_PATH, IMAGES_DIR, PROJECT_ROOT


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS rental_listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_hash TEXT UNIQUE NOT NULL,
    image_path TEXT NOT NULL,
    original_filename TEXT,
    group_name TEXT,
    poster_name TEXT,
    phone TEXT,
    phone_raw TEXT,
    address_raw TEXT,
    property_type TEXT NOT NULL DEFAULT 'OTHER',
    price_text TEXT,
    price_vnd_month INTEGER,
    price_vnd_max INTEGER,
    specs_summary TEXT,
    status TEXT NOT NULL DEFAULT 'OK',
    review_reason TEXT,
    model_used TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_listings_status ON rental_listings(status);
CREATE INDEX IF NOT EXISTS idx_listings_type ON rental_listings(property_type);
CREATE INDEX IF NOT EXISTS idx_listings_price ON rental_listings(price_vnd_month);
CREATE INDEX IF NOT EXISTS idx_listings_phone ON rental_listings(phone);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ListingDB:
    """Thread-safe SQLite helper using per-call connections in WAL mode."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def hash_exists(self, file_hash: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM rental_listings WHERE file_hash = ?",
                (file_hash,),
            ).fetchone()
            return row is not None

    def get_by_hash(self, file_hash: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM rental_listings WHERE file_hash = ?",
                (file_hash,),
            ).fetchone()
            return dict(row) if row else None

    def upsert_listing(self, data: dict[str, Any]) -> int:
        now = _utc_now_iso()
        payload = {
            "file_hash": data["file_hash"],
            "image_path": data["image_path"],
            "original_filename": data.get("original_filename"),
            "group_name": data.get("group_name"),
            "poster_name": data.get("poster_name"),
            "phone": data.get("phone"),
            "phone_raw": data.get("phone_raw"),
            "address_raw": data.get("address_raw"),
            "property_type": data.get("property_type", "OTHER"),
            "price_text": data.get("price_text"),
            "price_vnd_month": data.get("price_vnd_month"),
            "price_vnd_max": data.get("price_vnd_max"),
            "specs_summary": data.get("specs_summary"),
            "status": data.get("status", "OK"),
            "review_reason": data.get("review_reason"),
            "model_used": data["model_used"],
            "raw_json": data["raw_json"],
            "created_at": data.get("created_at", now),
            "updated_at": now,
        }
        sql = """
        INSERT INTO rental_listings (
            file_hash, image_path, original_filename, group_name, poster_name,
            phone, phone_raw, address_raw, property_type, price_text,
            price_vnd_month, price_vnd_max, specs_summary, status, review_reason,
            model_used, raw_json, created_at, updated_at
        ) VALUES (
            :file_hash, :image_path, :original_filename, :group_name, :poster_name,
            :phone, :phone_raw, :address_raw, :property_type, :price_text,
            :price_vnd_month, :price_vnd_max, :specs_summary, :status, :review_reason,
            :model_used, :raw_json, :created_at, :updated_at
        )
        ON CONFLICT(file_hash) DO UPDATE SET
            image_path = excluded.image_path,
            original_filename = excluded.original_filename,
            group_name = excluded.group_name,
            poster_name = excluded.poster_name,
            phone = excluded.phone,
            phone_raw = excluded.phone_raw,
            address_raw = excluded.address_raw,
            property_type = excluded.property_type,
            price_text = excluded.price_text,
            price_vnd_month = excluded.price_vnd_month,
            price_vnd_max = excluded.price_vnd_max,
            specs_summary = excluded.specs_summary,
            status = excluded.status,
            review_reason = excluded.review_reason,
            model_used = excluded.model_used,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at
        RETURNING id;
        """
        with self._connect() as conn:
            row = conn.execute(sql, payload).fetchone()
            return int(row["id"])

    def query_listings(
        self,
        keyword: str = "",
        status: Optional[str] = None,
        property_types: Optional[list[str]] = None,
        min_price_vnd: Optional[int] = None,
        max_price_vnd: Optional[int] = None,
        include_missing_price: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if keyword.strip():
            kw = f"%{keyword.strip()}%"
            clauses.append(
                "(COALESCE(address_raw, '') LIKE ? "
                "OR COALESCE(poster_name, '') LIKE ? "
                "OR COALESCE(group_name, '') LIKE ? "
                "OR COALESCE(phone, '') LIKE ? "
                "OR COALESCE(phone_raw, '') LIKE ? "
                "OR COALESCE(specs_summary, '') LIKE ?)"
            )
            params.extend([kw] * 6)

        if status and status != "ALL":
            clauses.append("status = ?")
            params.append(status)

        if property_types:
            placeholders = ", ".join(["?"] * len(property_types))
            clauses.append(f"property_type IN ({placeholders})")
            params.extend(property_types)

        if min_price_vnd is not None or max_price_vnd is not None:
            price_sub: list[str] = []
            if min_price_vnd is not None:
                price_sub.append("price_vnd_month >= ?")
                params.append(min_price_vnd)
            if max_price_vnd is not None:
                price_sub.append("price_vnd_month <= ?")
                params.append(max_price_vnd)
            range_expr = " AND ".join(price_sub)
            if include_missing_price:
                clauses.append(f"(({range_expr}) OR price_vnd_month IS NULL)")
            else:
                clauses.append(f"({range_expr})")
        elif not include_missing_price:
            clauses.append("price_vnd_month IS NOT NULL")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT * FROM rental_listings
        {where_sql}
        ORDER BY id DESC
        LIMIT ?
        """
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def get_listing(self, listing_id: int) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM rental_listings WHERE id = ?",
                (listing_id,),
            ).fetchone()
            return dict(row) if row else None

    def update_listing(self, listing_id: int, updates: dict[str, Any]) -> bool:
        allowed_fields = {
            "group_name",
            "poster_name",
            "phone",
            "phone_raw",
            "address_raw",
            "property_type",
            "price_text",
            "price_vnd_month",
            "price_vnd_max",
            "specs_summary",
            "status",
            "review_reason",
        }
        filtered = {k: v for k, v in updates.items() if k in allowed_fields}
        if not filtered:
            return False

        filtered["updated_at"] = _utc_now_iso()
        set_clause = ", ".join(f"{k} = :{k}" for k in filtered)
        filtered["id"] = listing_id

        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE rental_listings SET {set_clause} WHERE id = :id",
                filtered,
            )
            return cur.rowcount > 0

    def delete_listing(self, listing_id: int, delete_image_file: bool = True) -> bool:
        """Delete a listing record and its orphaned local image copy in data/images/."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT image_path FROM rental_listings WHERE id = ?",
                (listing_id,),
            ).fetchone()
            if row is None:
                return False

            image_path_str = row["image_path"]
            cur = conn.execute(
                "DELETE FROM rental_listings WHERE id = ?",
                (listing_id,),
            )
            deleted = cur.rowcount > 0

            if deleted and delete_image_file and image_path_str:
                still_referenced = conn.execute(
                    "SELECT 1 FROM rental_listings WHERE image_path = ? LIMIT 1",
                    (image_path_str,),
                ).fetchone()
                if still_referenced is None:
                    self._safe_remove_image(image_path_str)

            return deleted

    @staticmethod
    def _safe_remove_image(image_path_str: str) -> None:
        """Remove an image file only if it resides inside IMAGES_DIR."""
        candidate = Path(image_path_str)
        if not candidate.is_absolute():
            candidate = (PROJECT_ROOT / candidate).resolve()
        else:
            candidate = candidate.resolve()

        images_root = IMAGES_DIR.resolve()
        try:
            candidate.relative_to(images_root)
        except ValueError:
            return

        if candidate.is_file():
            candidate.unlink(missing_ok=True)
            # Clean up empty month/year directories if unused
            for parent in (candidate.parent, candidate.parent.parent):
                if parent != images_root and parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()

    def get_stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'NEEDS_REVIEW' THEN 1 ELSE 0 END) AS needs_review,
                    SUM(CASE WHEN phone IS NOT NULL AND phone != '' THEN 1 ELSE 0 END) AS with_phone,
                    AVG(CASE WHEN price_vnd_month IS NOT NULL THEN price_vnd_month END) AS avg_price
                FROM rental_listings
                """
            ).fetchone()
            return {
                "total": int(row["total"] or 0),
                "needs_review": int(row["needs_review"] or 0),
                "with_phone": int(row["with_phone"] or 0),
                "avg_price": int(row["avg_price"]) if row["avg_price"] is not None else None,
            }
