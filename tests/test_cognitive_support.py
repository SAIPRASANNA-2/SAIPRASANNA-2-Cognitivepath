"""Unit tests for Alzheimer's/dementia cognitive-accessibility Help/SOS and consent sharing."""

import unittest
from unittest.mock import patch

from app import create_app


class CognitiveSupportTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def _login(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = "user-uuid-1"
            sess["user_role"] = "user"

    def test_help_request_requires_auth(self):
        r = self.client.post("/api/alerts/help-request", json={"share_location": False})
        self.assertIn(r.status_code, (401, 403))

    def test_help_request_respects_consent_no_location_shared(self):
        self._login()
        fake_settings = {
            "emergency_contact_name": "Anita",
            "emergency_contact_relation": "Daughter",
            "emergency_contact_phone": "+91 98765 43210",
        }
        with patch("routes.alerts.get_alert_settings", return_value=fake_settings), \
             patch("routes.alerts.log_alert_event", return_value={"id": 11}) as mock_log:
            r = self.client.post("/api/alerts/help-request", json={
                "share_location": False,
                "building_id": 5,
                "node_id": 22,
                "location_label": "Cardiology · 4th Floor",
            })
            self.assertEqual(r.status_code, 201)
            d = r.get_json()
            self.assertFalse(d["location_shared"])
            self.assertEqual(d["emergency_contact"]["tel_href"], "tel:+919876543210")
            self.assertIn("safe", d["reassurance"].lower())
            # Must NOT record building_id/node_id when consent checkbox is off
            kwargs = mock_log.call_args.kwargs
            self.assertIsNone(kwargs["building_id"])
            self.assertIsNone(kwargs["node_id"])
            self.assertNotIn("Cardiology", kwargs["message"])

    def test_help_request_shares_location_when_consented(self):
        self._login()
        fake_settings = {
            "emergency_contact_name": "Ravi",
            "emergency_contact_relation": "Son",
            "emergency_contact_phone": "9876543210",
        }
        with patch("routes.alerts.get_alert_settings", return_value=fake_settings), \
             patch("routes.alerts.log_alert_event", return_value={"id": 12}) as mock_log:
            r = self.client.post("/api/alerts/help-request", json={
                "share_location": True,
                "building_id": 5,
                "node_id": 22,
                "location_label": "Cardiology · 4th Floor",
            })
            self.assertEqual(r.status_code, 201)
            kwargs = mock_log.call_args.kwargs
            self.assertEqual(kwargs["building_id"], 5)
            self.assertEqual(kwargs["node_id"], 22)
            self.assertIn("Cardiology", kwargs["message"])


if __name__ == "__main__":
    unittest.main()
