"""Unit tests for Real Emergency SOS & Caregiver Alert System (never sends real emergency alerts)."""

import unittest
from unittest.mock import patch

from app import create_app
from services.sos_service import (
    build_emergency_message,
    escalate_incident,
    get_provider_status,
    normalize_phone,
    send_resend_email,
    send_twilio_sms,
    trigger_sos,
    update_incident_response,
    validate_email,
)


class _MemTable:
    def __init__(self, store, name):
        self.store = store
        self.name = name
        self._filters = []
        self._insert = None
        self._update = None
        self._delete = False
        self._limit = None

    def select(self, *_a, **_kw): return self
    def order(self, *_a, **_kw): return self
    def limit(self, n): self._limit = n; return self
    def eq(self, col, val): self._filters.append(("eq", col, val)); return self
    def gte(self, col, val): self._filters.append(("gte", col, val)); return self
    def insert(self, row): self._insert = dict(row); return self
    def update(self, row): self._update = dict(row); return self
    def delete(self): self._delete = True; return self
    def upsert(self, row, **_kw): self._insert = dict(row); return self

    def _match(self, row):
        for op, col, val in self._filters:
            if op == "eq" and row.get(col) != val:
                return False
            if op == "gte" and str(row.get(col) or "") < str(val):
                return False
        return True

    def execute(self):
        rows = self.store.setdefault(self.name, [])
        class _R:
            pass
        r = _R()
        if self._insert is not None:
            new_id = max((x.get("id", 0) for x in rows), default=0) + 1
            saved = {"id": new_id, **self._insert}
            rows.append(saved)
            r.data = [saved]
            return r
        matched = [x for x in rows if self._match(x)]
        if self._update is not None:
            for m in matched:
                m.update(self._update)
            r.data = matched
            return r
        if self._delete:
            self.store[self.name] = [x for x in rows if not self._match(x)]
            r.data = matched
            return r
        r.data = matched[: self._limit] if self._limit else matched
        return r


class _MemSB:
    def __init__(self, initial=None):
        self.store = initial or {}

    def table(self, name):
        return _MemTable(self.store, name)


class SosSystemTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def test_auth_and_confirmation_guards(self):
        self.assertIn(self.client.get("/api/alerts/sos/status").status_code, (401, 403))
        self.assertIn(self.client.post("/api/alerts/sos/trigger", json={}).status_code, (401, 403))
        self.assertIn(self.client.get("/api/alerts/sos/caregivers").status_code, (401, 403))
        self.assertIn(self.client.get("/api/alerts/sos/incidents").status_code, (401, 403))

        with self.client.session_transaction() as sess:
            sess["user_id"] = "u-1"
            sess["user_role"] = "user"
        with patch("routes.helpers.get_live_current_user", return_value={"id": "u-1", "role": "user", "full_name": "Alice"}):
            r = self.client.post("/api/alerts/sos/trigger", json={"idempotency_key": "k1"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("confirmation", r.get_json()["error"].lower())

    def test_validation_and_honest_unconfigured_providers(self):
        self.assertEqual(normalize_phone("+91 98765-43210")[1], "")
        self.assertNotEqual(normalize_phone("abc")[1], "")
        self.assertEqual(validate_email("care@example.com")[1], "")
        self.assertNotEqual(validate_email("not-an-email")[1], "")

        with patch.dict("os.environ", {}, clear=True):
            p = get_provider_status()
            self.assertFalse(p["sms"]["configured"])
            self.assertFalse(p["email"]["configured"])
            self.assertFalse(p["push"]["configured"])
            self.assertEqual(send_twilio_sms("+919876543210", "hi")["status"], "not_configured")
            self.assertEqual(send_resend_email("a@b.com", "sub", "body")["status"], "not_configured")

    def test_message_never_fabricates_location(self):
        msg = build_emergency_message("Alice", "SOS-20261229-ABC123", "2026-12-29 12:00:00", "", "unavailable")
        self.assertIn("Location unavailable", msg)
        self.assertIn("SOS-20261229-ABC123", msg)

    def test_full_idempotent_lifecycle_escalation_and_isolation(self):
        mem = _MemSB({
            "caregiver_contacts": [
                {"id": 1, "user_id": "u-1", "name": "Primary Care", "phone": "+919876543210", "email": "p@example.com", "priority": "primary", "notify_sms": 1, "notify_email": 1, "notify_push": 1, "is_active": 1},
                {"id": 2, "user_id": "u-1", "name": "Backup Care", "phone": "+919111122222", "email": "b@example.com", "priority": "backup", "notify_sms": 1, "notify_email": 1, "notify_push": 0, "is_active": 1},
            ],
            "push_subscriptions": [
                {"id": 1, "user_id": "u-1", "caregiver_id": 1, "endpoint": "https://push.example/sub1", "p256dh": "k", "auth": "a", "is_active": 1},
            ],
        })
        with patch("services.sos_service.get_supabase_admin", return_value=mem):
            # 1. Trigger SOS (test_mode — zero external calls!)
            res1, code1 = trigger_sos("u-1", "Alice", {
                "idempotency_key": "idem-xyz",
                "share_location": False,
                "ack_timeout_minutes": 5,
            }, test_mode=True)
            self.assertEqual(code1, 201)
            self.assertFalse(res1["duplicate"])
            inc_code = res1["incident"]["incident_code"]
            self.assertEqual(res1["sent_count"], 3)  # sms + email + push for primary
            self.assertEqual(res1["incident"]["location_label"], "")

            # 2. Duplicate trigger returns same incident, ZERO duplicate deliveries
            res2, code2 = trigger_sos("u-1", "Alice", {"idempotency_key": "idem-xyz"}, test_mode=True)
            self.assertEqual(code2, 200)
            self.assertTrue(res2["duplicate"])
            self.assertEqual(len(mem.store["sos_notification_deliveries"]), 3)

            # 3. Other user cannot access or modify incident
            other_res, other_code = update_incident_response("u-2", inc_code, "resolved", "u-2", "Mallory")
            self.assertEqual(other_code, 404)

            # 4. Forced escalation notifies backup caregiver once
            esc1, ec1 = escalate_incident("u-1", inc_code, actor_name="System", force=True, test_mode=True)
            self.assertEqual(ec1, 200)
            self.assertTrue(esc1["escalated"])
            self.assertEqual(esc1["deliveries_count"], 2)  # backup sms + email

            # Second escalation call blocked
            esc2, _ = escalate_incident("u-1", inc_code, actor_name="System", force=True, test_mode=True)
            self.assertFalse(esc2["escalated"])

            # 5. Acknowledge stops escalation & records status
            ack_res, ac = update_incident_response("u-1", inc_code, "acknowledged", "u-1", "Primary Care", "On it")
            self.assertEqual(ac, 200)
            self.assertEqual(ack_res["incident"]["status"], "acknowledged")
            self.assertEqual(ack_res["incident"]["escalation_stage"], "stopped")

            # 6. Resolve closes incident
            sol_res, sc = update_incident_response("u-1", inc_code, "resolved", "u-1", "Primary Care", "User safe")
            self.assertEqual(sc, 200)
            self.assertEqual(sol_res["incident"]["status"], "resolved")
            self.assertTrue(len(sol_res["incident"]["history"]) >= 4)


if __name__ == "__main__":
    unittest.main()
