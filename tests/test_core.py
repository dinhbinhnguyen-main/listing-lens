"""Unit tests for normalization, edge cases, and SQLite database operations."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from unittest.mock import MagicMock, patch
from PIL import Image

from core.db import ListingDB
from core.extractor import GeminiExtractor
from core.normalizer import normalize_and_validate, normalize_phones
from core.pipeline import collect_image_paths, compute_sha256
from core.schema import GeminiExtractionSchema, PropertyType


class TestPhoneNormalization(unittest.TestCase):
    def test_standard_and_dotted_phones(self) -> None:
        self.assertEqual(normalize_phones("0372 875 539 (call/zalo)"), "0372875539")
        self.assertEqual(normalize_phones("0912.407.205 – Mr. Phong"), "0912407205")
        self.assertEqual(normalize_phones("0868067121( zalo)"), "0868067121")

    def test_vietnamese_digit_words_and_multiple_phones(self) -> None:
        raw = "0902 717 sáu tám chín\n0902 074 bốn 9 chín"
        self.assertEqual(normalize_phones(raw), "0902717689, 0902074499")

    def test_plus_84_prefix_and_inbox_only(self) -> None:
        self.assertEqual(normalize_phones("+84 915 738 366"), "0915738366")
        self.assertIsNone(normalize_phones("Ib để coi phòng, chính chủ"))


class TestValidationAndEdgeCases(unittest.TestCase):
    def test_price_range_and_valid_phone_is_ok(self) -> None:
        extracted = GeminiExtractionSchema(
            group_name="NHÀ VÀ CĂN HỘ CHO THUÊ ĐÀ LẠT",
            poster_name="Phong Đình Trần",
            phone_raw="0912.407.205",
            address_raw="47 Cổ Loa, Phường 2, Đà Lạt",
            property_type=PropertyType.ROOM,
            price_text="3.000.000 – 4.000.000đ/tháng",
            price_vnd_month=3_000_000,
            price_vnd_max=4_000_000,
        )
        res = normalize_and_validate(extracted)
        self.assertEqual(res.status, "OK")
        self.assertEqual(res.review_reason, "PRICE_RANGE")
        self.assertEqual(res.phone, "0912407205")

    def test_missing_phone_triggers_needs_review(self) -> None:
        extracted = GeminiExtractionSchema(
            poster_name="Phạm Sơn",
            phone_raw="Ib để coi phòng",
            address_raw="114 Nguyễn Văn Trỗi, Xuân Hương, ĐL",
            property_type=PropertyType.APARTMENT,
            price_text="₫3,800,000",
            price_vnd_month=3_800_000,
        )
        res = normalize_and_validate(extracted)
        self.assertEqual(res.status, "NEEDS_REVIEW")
        self.assertIn("MISSING_PHONE", res.review_reason or "")

    def test_missing_price_and_transfer_fee_flags(self) -> None:
        extracted = GeminiExtractionSchema(
            poster_name="Lê Nhật Điền",
            phone_raw="0868067121",
            address_raw="Nguyễn Đình Chiểu P9",
            property_type=PropertyType.APARTMENT,
            price_vnd_month=None,
            has_transfer_fee=True,
        )
        res = normalize_and_validate(extracted)
        self.assertEqual(res.status, "NEEDS_REVIEW")
        self.assertIn("MISSING_PRICE", res.review_reason or "")
        self.assertIn("TRANSFER_FEE_MIXED", res.review_reason or "")


class TestDatabaseAndPipelineHelpers(unittest.TestCase):
    def test_sqlite_upsert_query_and_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = ListingDB(Path(tmp) / "test.db")
            row_id = db.upsert_listing(
                {
                    "file_hash": "abc123",
                    "image_path": "data/images/2026/12/abc123.jpg",
                    "original_filename": "sample.jpg",
                    "group_name": "CHO THUÊ NHÀ NGUYÊN CĂN ĐÀ LẠT",
                    "poster_name": "Anonymous participant",
                    "phone": "0915738366",
                    "phone_raw": "0915738366",
                    "address_raw": "nguyễn hữu cảnh p8",
                    "property_type": "WHOLE_HOUSE",
                    "price_text": "8tr",
                    "price_vnd_month": 8_000_000,
                    "price_vnd_max": 8_000_000,
                    "specs_summary": "nhà nguyên căn",
                    "status": "OK",
                    "review_reason": None,
                    "model_used": "gemini-3.8-flash",
                    "raw_json": "{}",
                }
            )
            self.assertGreater(row_id, 0)
            self.assertTrue(db.hash_exists("abc123"))

            matches = db.query_listings(keyword="nguyễn hữu cảnh", min_price_vnd=5_000_000)
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["poster_name"], "Anonymous participant")

            updated = db.update_listing(row_id, {"status": "REVIEWED", "price_vnd_month": 7_500_000})
            self.assertTrue(updated)
            fetched = db.get_listing(row_id)
            self.assertEqual(fetched["status"], "REVIEWED")
            self.assertEqual(fetched["price_vnd_month"], 7_500_000)

    def test_delete_listing_removes_row_and_managed_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_images_dir = tmp_path / "data" / "images" / "2026" / "12"
            fake_images_dir.mkdir(parents=True, exist_ok=True)
            img_file = fake_images_dir / "deadbeef12345678.jpg"
            img_file.write_bytes(b"test-image-bytes")

            with patch("core.db.PROJECT_ROOT", tmp_path), patch("core.db.IMAGES_DIR", tmp_path / "data" / "images"):
                db = ListingDB(tmp_path / "test.db")
                row_id = db.upsert_listing(
                    {
                        "file_hash": "deadbeef12345678",
                        "image_path": "data/images/2026/12/deadbeef12345678.jpg",
                        "model_used": "gemini-3.8-flash",
                        "raw_json": "{}",
                    }
                )
                self.assertTrue(img_file.exists())
                self.assertTrue(db.delete_listing(row_id))
                self.assertIsNone(db.get_listing(row_id))
                self.assertFalse(img_file.exists())

    def test_collect_image_paths_and_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img1 = root / "a.jpg"
            img2 = root / "sub" / "b.png"
            ignored = root / "note.txt"
            img2.parent.mkdir(parents=True, exist_ok=True)
            img1.write_bytes(b"fake-jpg-bytes")
            img2.write_bytes(b"fake-png-bytes")
            ignored.write_text("ignore")

            found = collect_image_paths([root, img1])
            self.assertEqual(len(found), 2)
            self.assertEqual(len(compute_sha256(img1)), 64)


class TestModelFallbackChain(unittest.TestCase):
    def test_free_exhausted_falls_back_to_paid_only_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "shot.jpg"
            Image.new("RGB", (100, 100), color="white").save(img_path)

            sample_schema = GeminiExtractionSchema(poster_name="Test User", price_vnd_month=5_000_000)
            ok_resp = MagicMock()
            ok_resp.text = sample_schema.model_dump_json()
            ok_resp.parsed = sample_schema

            def fake_generate(model, **_kwargs):
                if model == "gemini-pro-latest":
                    return ok_resp
                raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")

            with patch("core.extractor.genai.Client") as mock_client_cls, patch("core.extractor.time.sleep"):
                mock_client = MagicMock()
                mock_client.models.generate_content.side_effect = fake_generate
                mock_client_cls.return_value = mock_client

                # When paid fallback is disabled, all free models fail -> raises RuntimeError
                extractor_free_only = GeminiExtractor(
                    api_key="free-key",
                    min_interval_sec=0.0,
                    allow_paid_fallback=False,
                )
                with self.assertRaises(RuntimeError):
                    extractor_free_only.extract(img_path)

                # When paid fallback is enabled, exhausts free chain then succeeds on gemini-pro-latest [PAID]
                extractor_with_paid = GeminiExtractor(
                    api_key="free-key",
                    min_interval_sec=0.0,
                    allow_paid_fallback=True,
                )
                parsed, model_used, _raw = extractor_with_paid.extract(img_path)
                self.assertEqual(parsed.poster_name, "Test User")
                self.assertEqual(model_used, "gemini-pro-latest [PAID]")


if __name__ == "__main__":
    unittest.main()
