"""Unit tests for AI-Assisted Indoor Map Builder."""

import unittest
from unittest.mock import patch

import cv2
import numpy as np

from app import create_app
from services.map_builder_service import (
    analyze_floor_plan_image,
    renumber_room_for_level,
)


class MapBuilderTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def _make_sample_floor_png(self) -> bytes:
        canvas = np.full((620, 1000, 3), 255, dtype=np.uint8)
        # Outer building wall
        cv2.rectangle(canvas, (40, 40), (960, 580), (0, 0, 0), 4)
        # Three distinct rectangular rooms
        cv2.rectangle(canvas, (80, 80), (300, 260), (0, 0, 0), 3)
        cv2.rectangle(canvas, (350, 80), (620, 260), (0, 0, 0), 3)
        cv2.rectangle(canvas, (680, 80), (920, 260), (0, 0, 0), 3)
        # Wide corridor band
        cv2.rectangle(canvas, (80, 310), (920, 390), (0, 0, 0), 2)
        ok, buf = cv2.imencode(".png", canvas)
        assert ok
        return buf.tobytes()

    def test_analyze_png_extracts_unverified_candidates(self):
        png = self._make_sample_floor_png()
        res = analyze_floor_plan_image(png, filename="floor1.png")
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(len(res["candidates"]), 3)
        for c in res["candidates"]:
            self.assertFalse(c["verified"])
            self.assertGreaterEqual(c["width"], 40.0)
            self.assertGreaterEqual(c["height"], 40.0)

    def test_analyze_pdf_returns_honest_export_guidance(self):
        res = analyze_floor_plan_image(b"%PDF-1.4 fake", filename="plan.pdf")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("requires_png_export"))

    def test_renumber_room_for_level(self):
        self.assertEqual(renumber_room_for_level("Classroom 8102", 1, 2), "Classroom 8202")
        self.assertEqual(renumber_room_for_level("8110", 1, 3), "8310")
        self.assertEqual(renumber_room_for_level("Lab A", 1, 4), "Lab A")

    def test_map_builder_endpoints_require_admin(self):
        self.assertIn(self.client.post("/api/admin/map-builder/analyze").status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/approve-candidates", json={}).status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/template-preview", json={}).status_code, (401, 403))
        self.assertIn(self.client.post("/api/admin/map-builder/template-apply", json={}).status_code, (401, 403))
        self.assertIn(self.client.get("/api/admin/map-builder/progress/3").status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
