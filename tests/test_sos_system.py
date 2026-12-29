"""Unit tests for Real Emergency SOS & Caregiver Alert System (never sends real emergency alerts)."""

import unittest
from unittest.mock import patch

from app import create_app
from services.sos_service import (
    _claim_and_send_delivery,
    build_emergency_message,
    escalate_incident,
    get_provider_status,
    normalize_phone,
    reset_test_rate_limits,
    save_push_subscription,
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
        self.assertIn("Acknowledge alert:", msg)

        with patch.dict("os.environ", {"APP_BASE_URL": "https://cp.example.com"}, clear=False):
            msg2 = build_emergency_message("Alice", "SOS-20261229-XYZ999", "2026-12-29 12:00:00", "Main Lobby", "verified_indoor")
            self.assertIn("https://cp.example.com/caregiver#incident-SOS-20261229-XYZ999", msg2)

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

            # 7. Resolved incident cannot be reopened (409) & duplicate resolve is idempotent (200)
            reopen_res, rc = update_incident_response("u-1", inc_code, "acknowledged", "u-1", "Primary Care")
            self.assertEqual(rc, 409)
            self.assertFalse(reopen_res["ok"])
            re_sol, rsc = update_incident_response("u-1", inc_code, "resolved", "u-1", "Primary Care")
            self.assertEqual(rsc, 200)
            self.assertTrue(re_sol.get("already_resolved"))

    def test_push_subscription_ownership_and_validation(self):
        mem = _MemSB({
            "caregiver_contacts": [
                {"id": 10, "user_id": "u-1", "name": "Care 1"},
                {"id": 20, "user_id": "u-2", "name": "Care 2"},
            ],
            "push_subscriptions": [
                {"id": 1, "user_id": "u-2", "caregiver_id": 20, "endpoint": "https://push.example/victim", "p256dh": "k", "auth": "a", "is_active": 1},
            ],
        })
        with patch("services.sos_service.get_supabase_admin", return_value=mem):
            # Reject non-HTTPS endpoint
            sub, err = save_push_subscription("u-1", {"endpoint": "http://insecure.example/x", "keys": {"p256dh": "k", "auth": "a"}})
            self.assertIsNone(sub)
            self.assertIn("https", err.lower())

            # Reject caregiver_id belonging to another user
            sub, err = save_push_subscription("u-1", {"endpoint": "https://push.example/u1", "caregiver_id": 20, "keys": {"p256dh": "k", "auth": "a"}})
            self.assertIsNone(sub)
            self.assertIn("not found", err.lower())

            # Reject hijacking another user's existing endpoint
            sub, err = save_push_subscription("u-1", {"endpoint": "https://push.example/victim", "keys": {"p256dh": "evil", "auth": "evil"}})
            self.assertIsNone(sub)
            self.assertIn("another account", err.lower())
            self.assertEqual(mem.store["push_subscriptions"][0]["user_id"], "u-2")
            self.assertEqual(mem.store["push_subscriptions"][0]["p256dh"], "k")

            # Allow valid insert & own update
            sub, err = save_push_subscription("u-1", {"endpoint": "https://push.example/u1", "caregiver_id": 10, "keys": {"p256dh": "k1", "auth": "a1"}})
            self.assertEqual(err, "")
            self.assertEqual(sub["user_id"], "u-1")
            sub2, err2 = save_push_subscription("u-1", {"endpoint": "https://push.example/u1", "caregiver_id": 10, "keys": {"p256dh": "k2", "auth": "a2"}})
            self.assertEqual(err2, "")
            self.assertEqual(sub2["p256dh"], "k2")

        # Route returns 409 on cross-user endpoint takeover
        with self.client.session_transaction() as sess:
            sess["user_id"] = "u-1"
            sess["user_role"] = "user"
        with patch("services.sos_service.get_supabase_admin", return_value=mem):
            resp = self.client.post("/api/alerts/sos/push/subscribe", json={
                "endpoint": "https://push.example/victim",
                "keys": {"p256dh": "evil", "auth": "evil"},
            })
            self.assertEqual(resp.status_code, 409)

    def test_duplicate_23505_prevents_double_delivery_and_handles_race(self):
        class _DupTable(_MemTable):
            def execute(self):
                if self.name == "sos_notification_deliveries" and self._insert is not None:
                    raise RuntimeError("duplicate key value violates unique constraint 'idx_sos_deliveries_unique_send' (23505)")
                return super().execute()

        class _DupSB(_MemSB):
            def table(self, name):
                return _DupTable(self.store, name)

        called = []
        res = _claim_and_send_delivery(
            _DupSB({}), 1, 1, "Primary", "sms", "+919876543210", False,
            lambda: (called.append(True) or {"status": "sent"}),
            "2026-12-29 12:00:00",
        )
        self.assertIsNone(res)
        self.assertEqual(called, [])  # External provider MUST NOT be called on 23505

        # Cross-user idempotency_key conflict returns 409 (not 500)
        class _IdemDupTable(_MemTable):
            def execute(self):
                if self.name == "emergency_incidents" and self._insert is not None:
                    raise RuntimeError("23505 duplicate key value violates unique constraint 'emergency_incidents_idempotency_key_key'")
                return super().execute()

        class _IdemDupSB(_MemSB):
            def table(self, name):
                return _IdemDupTable(self.store, name)

        with patch("services.sos_service.get_supabase_admin", return_value=_IdemDupSB({})):
            body, code = trigger_sos("u-1", "Alice", {"idempotency_key": "shared-key-1234", "share_location": False}, test_mode=True)
            self.assertEqual(code, 409)
            self.assertFalse(body["ok"])

        # Same-user race returns 200 duplicate=True cleanly
        race_store = {
            "emergency_incidents": [{
                "id": 99,
                "incident_code": "SOS-20261229-RACE01",
                "idempotency_key": "race-key-1234",
                "user_id": "u-1",
                "status": "alert_sent",
            }]
        }
        class _RaceTable(_MemTable):
            def execute(self):
                if self.name == "emergency_incidents" and self._insert is not None:
                    raise RuntimeError("23505 duplicate key value violates unique constraint")
                return super().execute()

        class _RaceSB(_MemSB):
            def table(self, name):
                return _RaceTable(self.store, name)

        with patch("services.sos_service.get_supabase_admin", return_value=_RaceSB(race_store)):
            body, code = trigger_sos("u-1", "Alice", {"idempotency_key": "race-key-1234", "share_location": False}, test_mode=True)
            self.assertEqual(code, 200)
            self.assertTrue(body["duplicate"])

    def test_sos_test_rate_limit_and_secure_error_handling(self):
        reset_test_rate_limits()
        mem = _MemSB({
            "caregiver_contacts": [
                {"id": 1, "user_id": "u-rate", "name": "Care A", "phone": "+919876543210", "email": "a@example.com", "notify_sms": 1, "notify_email": 1, "is_active": 1},
                {"id": 2, "user_id": "u-other", "name": "Other Care", "phone": "+919111122222", "email": "o@example.com", "notify_sms": 1, "notify_email": 1, "is_active": 1},
            ],
            "alert_events": [],
        })
        with self.client.session_transaction() as sess:
            sess["user_id"] = "u-rate"
            sess["user_role"] = "user"
        with patch("services.sos_service.get_supabase_admin", return_value=mem), \
             patch("routes.helpers.get_live_current_user", return_value={"id": "u-rate", "role": "user", "full_name": "Alice"}), \
             patch.dict("os.environ", {}, clear=True):
            # Missing explicit confirmation rejected
            self.assertEqual(self.client.post("/api/alerts/sos/test", json={"phone": "+919000011111"}).status_code, 400)
            # Missing explicit single target rejected (never broadcasts to all caregivers!)
            self.assertEqual(self.client.post("/api/alerts/sos/test", json={"confirmed": True}).status_code, 400)

            # Single-target self test succeeds honestly with not_configured & masked recipient
            r1 = self.client.post("/api/alerts/sos/test", json={"confirmed": True, "phone": "+919000011111", "email": "alice@example.com"})
            self.assertEqual(r1.status_code, 200)
            d1 = r1.get_json()
            self.assertEqual(d1["sent_count"], 0)
            self.assertEqual(d1["not_configured_count"], 2)
            self.assertNotIn("+919000011111", r1.get_data(as_text=True))
            self.assertNotIn("alice@example.com", r1.get_data(as_text=True))

            # Single-target other user's caregiver rejected with 404
            self.assertEqual(self.client.post("/api/alerts/sos/test", json={"confirmed": True, "caregiver_id": 2}).status_code, 404)

            # Third allowed test (own caregiver_id=1) succeeds, 4th returns 429 + Retry-After
            r3 = self.client.post("/api/alerts/sos/test", json={"confirmed": True, "caregiver_id": 1})
            self.assertEqual(r3.status_code, 200)
            r4 = self.client.post("/api/alerts/sos/test", json={"confirmed": True, "phone": "+919000011111"})
            self.assertEqual(r4.status_code, 429)
            self.assertIn("Retry-After", r4.headers)

        # Invalid incident_code and non-dict JSON body return 400
        self.assertEqual(self.client.get("/api/alerts/sos/incidents/bad!code$").status_code, 400)
        self.assertEqual(self.client.post("/api/alerts/sos/trigger", json=["not-a-dict"]).status_code, 400)

        # Unexpected internal exception does NOT leak raw secret/message
        class _BoomSB:
            def table(self, _name):
                raise RuntimeError("secret-internal-token-xyz")

        with patch("services.sos_service.get_supabase_admin", return_value=_BoomSB()):
            r_err = self.client.get("/api/alerts/sos/caregivers")
            self.assertEqual(r_err.status_code, 500)
            self.assertNotIn("secret-internal-token-xyz", r_err.get_data(as_text=True))

    def test_nonexistent_building_id_does_not_block_sos(self):
        mem = _MemSB({"buildings": [{"id": 3, "name": "KARE"}]})
        with patch("services.sos_service.get_supabase_admin", return_value=mem):
            res, code = trigger_sos("u-1", "Alice", {
                "idempotency_key": "valid-key-9999",
                "share_location": True,
                "latitude": 9.5743,
                "longitude": 77.6761,
                "building_id": 99999,
            }, test_mode=True)
            self.assertEqual(code, 201)
            self.assertIsNone(res["incident"]["building_id"])

    def test_database_only_sos_workflow_no_providers_configured(self):
        mem = _MemSB({
            "caregiver_contacts": [
                {"id": 1, "user_id": "u-dbonly", "name": "Caregiver One", "phone": "+919876543210", "email": "c@example.com", "priority": "primary", "notify_sms": 1, "notify_email": 1, "notify_push": 1, "is_active": 1},
            ],
            "alert_events": [],
        })
        with patch("services.sos_service.get_supabase_admin", return_value=mem), \
             patch.dict("os.environ", {}, clear=True):
            # 1. Consent declined -> location NOT saved; honest not_configured status; mirrored to alert_events
            res, code = trigger_sos("u-dbonly", "Bob", {
                "idempotency_key": "dbonly-key-001",
                "share_location": False,
                "latitude": 9.5743,
                "longitude": 77.6761,
            }, test_mode=False)
            self.assertEqual(code, 201)
            self.assertFalse(res["notifications_available"])
            self.assertEqual(res["notifications_status"], "not_configured")
            self.assertEqual(res["sent_count"], 0)
            self.assertIn("not configured", res["status_message"].lower())
            self.assertEqual(res["incident"]["status"], "sos_triggered")
            self.assertEqual(res["incident"]["location_shared"], 0)
            self.assertIsNone(res["incident"]["latitude"])
            self.assertIsNone(res["incident"]["longitude"])
            self.assertFalse(res["providers"]["sms"]["configured"])
            self.assertFalse(res["providers"]["email"]["configured"])
            self.assertFalse(res["providers"]["push"]["configured"])

            # Deliveries explicitly record 'not_configured' (never 'sent' or 'delivered')
            for d in mem.store["sos_notification_deliveries"]:
                self.assertEqual(d["status"], "not_configured")

            # Mirrored into alert_events so Family Support Alert History displays it
            self.assertEqual(len(mem.store["alert_events"]), 1)
            self.assertIn(res["incident"]["incident_code"], mem.store["alert_events"][0]["title"])
            self.assertIn("not configured", mem.store["alert_events"][0]["message"].lower())

            # Duplicate retry returns honest not_configured without creating a second incident or alert_event
            res_dup, code_dup = trigger_sos("u-dbonly", "Bob", {"idempotency_key": "dbonly-key-001"}, test_mode=False)
            self.assertEqual(code_dup, 200)
            self.assertTrue(res_dup["duplicate"])
            self.assertEqual(res_dup["notifications_status"], "not_configured")
            self.assertEqual(len(mem.store["emergency_incidents"]), 1)
            self.assertEqual(len(mem.store["alert_events"]), 1)

            # 2. Consent granted with coordinates -> saved accurately
            res2, code2 = trigger_sos("u-dbonly", "Bob", {
                "idempotency_key": "dbonly-key-002",
                "share_location": True,
                "latitude": 9.5743,
                "longitude": 77.6761,
                "accuracy_m": 18,
                "location_label": "Near KARE Gate",
            }, test_mode=False)
            self.assertEqual(code2, 201)
            self.assertEqual(res2["incident"]["location_shared"], 1)
            self.assertEqual(res2["incident"]["latitude"], 9.5743)
            self.assertEqual(res2["incident"]["longitude"], 77.6761)
            self.assertEqual(res2["incident"]["location_label"], "Near KARE Gate")
            self.assertEqual(res2["incident"]["status"], "sos_triggered")
            self.assertEqual(len(mem.store["alert_events"]), 2)

    def test_migration_sql_revokes_anon_access(self):
        from pathlib import Path
        sql = Path("database/migrations/20261229_add_sos_caregiver_system.sql").read_text(encoding="utf-8")
        self.assertIn("REVOKE ALL ON public.caregiver_contacts", sql)
        self.assertIn("FROM anon;", sql)
        self.assertIn("REVOKE INSERT, UPDATE, DELETE ON public.sos_notification_deliveries, public.sos_status_history FROM anon, authenticated;", sql)


if __name__ == "__main__":
    unittest.main()
