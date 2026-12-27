import io
import os
import tempfile
import unittest

import cv2
import numpy as np

from app import create_app
from database.database import get_db_connection


class CognitivePathTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test_cp.db")
        self.maps_dir = os.path.join(self.tmpdir.name, "maps")
        self.lm_dir = os.path.join(self.tmpdir.name, "landmarks")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "UPLOAD_FOLDER_MAPS": self.maps_dir,
                "UPLOAD_FOLDER_LANDMARKS": self.lm_dir,
                "SECRET_KEY": "test-secret-key",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _get_csrf(self):
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            return sess["csrf_token"]

    def _post_json(self, url, data, csrf=None):
        token = csrf or self._get_csrf()
        return self.client.post(url, json=data, headers={"X-CSRF-Token": token})

    def _patch_json(self, url, data, csrf=None):
        token = csrf or self._get_csrf()
        return self.client.patch(url, json=data, headers={"X-CSRF-Token": token})

    def _delete(self, url, csrf=None):
        token = csrf or self._get_csrf()
        return self.client.delete(url, headers={"X-CSRF-Token": token})

    def _login(self, email, password):
        csrf = self._get_csrf()
        return self._post_json("/api/auth/login", {"email": email, "password": password}, csrf=csrf)

    def test_01_public_pages_and_protected_redirects(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/register").status_code, 200)
        # Protected pages redirect unauthenticated users to /login
        r_dash = self.client.get("/dashboard")
        self.assertEqual(r_dash.status_code, 302)
        self.assertIn("/login", r_dash.headers["Location"])
        # Protected API returns 401
        self.assertEqual(self.client.get("/api/history").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)

    def test_02_csrf_protection_enforced(self):
        resp = self.client.post("/api/auth/login", json={"email": "a@b.com", "password": "x"})
        self.assertEqual(resp.status_code, 403)

    def test_03_register_login_logout_and_password_hashing(self):
        csrf = self._get_csrf()
        res = self._post_json(
            "/api/auth/register",
            {
                "full_name": "Test Learner",
                "email": "learner@example.com",
                "password": "StrongPassword!1",
                "confirm_password": "StrongPassword!1",
            },
            csrf=csrf,
        )
        self.assertEqual(res.status_code, 201)
        self.assertTrue(res.get_json()["ok"])

        # Verify password is NOT stored in plaintext
        conn = get_db_connection(self.db_path)
        row = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("learner@example.com",)).fetchone()
        conn.close()
        self.assertNotEqual(row["password_hash"], "StrongPassword!1")
        self.assertIn(":", row["password_hash"])

        # Protected dashboard accessible after register
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        # Non-admin denied admin endpoints
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)

        # Logout
        csrf2 = self._get_csrf()
        out = self._post_json("/api/auth/logout", {}, csrf=csrf2)
        self.assertEqual(out.status_code, 200)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

        # Wrong password rejected
        bad = self._login("learner@example.com", "WrongPass999")
        self.assertEqual(bad.status_code, 401)

        # Valid login succeeds
        good = self._login("learner@example.com", "StrongPassword!1")
        self.assertEqual(good.status_code, 200)

    def test_04_buildings_floors_rooms_and_search(self):
        b_res = self.client.get("/api/buildings")
        self.assertEqual(b_res.status_code, 200)
        buildings = b_res.get_json()["buildings"]
        self.assertGreaterEqual(len(buildings), 2)
        b1 = buildings[0]

        f_res = self.client.get(f"/api/buildings/{b1['id']}/floors")
        self.assertEqual(f_res.status_code, 200)
        floors = f_res.get_json()["floors"]
        self.assertGreaterEqual(len(floors), 2)

        map_res = self.client.get(f"/api/floors/{floors[0]['id']}/map")
        self.assertEqual(map_res.status_code, 200)
        self.assertIn("rooms", map_res.get_json())
        self.assertIn("landmarks", map_res.get_json())

        s_res = self.client.get("/api/destinations/search?q=Library")
        self.assertEqual(s_res.status_code, 200)
        names = [r["name"] for r in s_res.get_json()["rooms"]]
        self.assertTrue(any("Library" in n for n in names))

    def test_05_gps_evaluation_never_fakes_indoor_location(self):
        csrf = self._get_csrf()
        res = self._post_json(
            "/api/locations/gps",
            {"latitude": 17.3850, "longitude": 78.4867, "accuracy": 14.5},
            csrf=csrf,
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["outdoor_source"], "GPS Detected")
        self.assertFalse(data["indoor_identified"])
        self.assertEqual(data["indoor_source"], "Indoor Location Unavailable")
        self.assertEqual(
            data["indoor_message"],
            "Indoor location not identified. Please select your starting location manually.",
        )
        # Seeded sample/demo buildings must NOT appear as genuine nearby buildings!
        self.assertIsNone(data["matched_building"])
        self.assertEqual(data["nearby_buildings"], [])

        # Confirm a genuine admin-created building (is_demo=0) IS matched with accurate distance
        conn = get_db_connection(self.db_path)
        conn.execute(
            """
            INSERT INTO buildings (name, code, category, city, state, country, latitude, longitude, outdoor_radius_m, is_demo, status)
            VALUES ('City Care Hospital', 'CCH-REAL', 'Hospitals and Clinics', 'Hyderabad', 'Telangana', 'India', 17.3852, 78.4869, 200, 0, 'active')
            """
        )
        conn.commit()
        conn.close()
        res_real = self._post_json(
            "/api/locations/gps",
            {"latitude": 17.3850, "longitude": 78.4867, "accuracy": 12.0},
            csrf=csrf,
        ).get_json()
        self.assertIsNotNone(res_real["matched_building"])
        self.assertEqual(res_real["matched_building"]["name"], "City Care Hospital")
        self.assertFalse(res_real["matched_building"]["is_demo"])

    def test_06_multi_floor_dijkstra_and_accessible_route(self):
        rooms = self.client.get("/api/rooms?building_id=1").get_json()["rooms"]
        by_name = {r["name"]: r for r in rooms}
        start_id = by_name["Main Entrance"]["node_id"]
        end_id = by_name["Main Auditorium"]["node_id"]

        csrf = self._get_csrf()
        # Shortest route (likely uses stairs)
        r_std = self._post_json(
            "/api/navigation/route",
            {"building_id": 1, "start_node_id": start_id, "end_node_id": end_id, "accessible_only": False},
            csrf=csrf,
        )
        self.assertEqual(r_std.status_code, 200)
        p_std = r_std.get_json()["primary_route"]
        self.assertTrue(p_std["multi_floor"])
        self.assertGreater(p_std["total_distance_m"], 0)
        self.assertGreaterEqual(len(p_std["floors_visited"]), 3)

        # Accessible step-free route MUST avoid stairs and use lift
        r_acc = self._post_json(
            "/api/navigation/route",
            {"building_id": 1, "start_node_id": start_id, "end_node_id": end_id, "accessible_only": True},
            csrf=csrf,
        )
        self.assertEqual(r_acc.status_code, 200)
        p_acc = r_acc.get_json()["primary_route"]
        self.assertTrue(p_acc["is_accessible"])
        self.assertTrue(p_acc["uses_lift"])
        self.assertFalse(p_acc["uses_stairs"])

    def test_07_dynamic_rerouting_and_session_lifecycle(self):
        self._login("student@cognitivepath.demo", "Student@12345")
        rooms = self.client.get("/api/rooms?building_id=1").get_json()["rooms"]
        by_name = {r["name"]: r for r in rooms}
        start_id = by_name["Reception & Help Desk"]["node_id"]
        end_id = by_name["Main Entrance"]["node_id"]

        csrf = self._get_csrf()
        created = self._post_json(
            "/api/navigation/sessions",
            {
                "building_id": 1,
                "start_node_id": start_id,
                "end_node_id": end_id,
                "start_source": "Manually Selected",
                "accessible_only": True,
            },
            csrf=csrf,
        )
        self.assertEqual(created.status_code, 201)
        sid = created.get_json()["session_id"]
        first_seg_edge = created.get_json()["route"]["segments"][0]["edge_id"]

        # Block an intermediate edge so Dijkstra reroutes via alternate corridor
        mid_edge = created.get_json()["route"]["segments"][min(1, len(created.get_json()["route"]["segments"]) - 1)]["edge_id"]
        rerouted = self._post_json(
            f"/api/navigation/sessions/{sid}/recalculate",
            {"current_node_id": start_id, "blocked_edge_ids": [mid_edge]},
            csrf=csrf,
        )
        self.assertEqual(rerouted.status_code, 200)
        self.assertNotIn(mid_edge, [s["edge_id"] for s in rerouted.get_json()["route"]["segments"]])

        # Confirm arrival & check analytics
        done = self._patch_json(
            f"/api/navigation/sessions/{sid}", {"status": "completed", "current_step_index": 2}, csrf=csrf
        )
        self.assertEqual(done.status_code, 200)
        analytics = self.client.get("/api/analytics").get_json()["analytics"]
        self.assertGreaterEqual(analytics["completed_sessions"], 1)
        self.assertGreaterEqual(analytics["total_reroutes"], 1)

        # Ensure first_seg_edge was integer
        self.assertIsInstance(first_seg_edge, int)

    def test_08_camera_landmark_honesty_and_manual_match(self):
        caps = self.client.get("/api/landmarks/capabilities").get_json()["capabilities"]
        self.assertTrue(caps["opencv_available"])
        self.assertTrue(caps["qr_detector_available"])

        # Send blank image -> must NOT fake a landmark match!
        blank = np.full((240, 320, 3), 200, dtype=np.uint8)
        ok, buf = cv2.imencode(".jpg", blank)
        self.assertTrue(ok)
        csrf = self._get_csrf()
        resp = self.client.post(
            "/api/landmarks/identify",
            data={"building_id": "1", "image": (io.BytesIO(buf.tobytes()), "blank.jpg")},
            content_type="multipart/form-data",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(resp.status_code, 200)
        res = resp.get_json()
        self.assertFalse(res["matched"])
        self.assertFalse(res["position_confirmed"])
        self.assertEqual(res["source_label"], "Indoor Location Unavailable")

        # Manual sign text lookup clearly labeled Manually Selected
        m_resp = self._post_json(
            "/api/landmarks/match-text",
            {"building_id": 1, "sign_text": "CENTRAL LIBRARY"},
            csrf=csrf,
        )
        self.assertEqual(m_resp.status_code, 200)
        m_data = m_resp.get_json()
        self.assertTrue(m_data["matched"])
        self.assertEqual(m_data["source_label"], "Manually Selected")

    def test_08b_registered_demo_qr_payload_sqlite_lookup(self):
        from unittest.mock import patch

        target_qr = "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE"

        # 1. Confirm mapping is persisted in SQLite (not hardcoded)
        lms = self.client.get("/api/landmarks").get_json()["landmarks"]
        matches = [lm for lm in lms if lm.get("qr_code_value") == target_qr]
        self.assertEqual(len(matches), 1)
        lm = matches[0]
        self.assertEqual(lm["name"], "Library Entrance")
        self.assertEqual(lm["building_name"], "Academic Block A (Demo)")
        self.assertEqual(lm["floor_label"], "Ground Floor")
        self.assertEqual(lm["floor_number"], 0)
        self.assertIsNotNone(lm["node_id"])

        # 2. Confirm /api/landmarks/identify matches exact decoded QR payload even from another building selection
        sample = np.full((240, 240, 3), 255, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", sample)
        self.assertTrue(ok)
        csrf = self._get_csrf()

        with patch.object(cv2.QRCodeDetector, "detectAndDecode", return_value=(target_qr, None, None)):
            resp = self.client.post(
                "/api/landmarks/identify",
                data={"building_id": "2", "image": (io.BytesIO(buf.tobytes()), "qr_library.png")},
                content_type="multipart/form-data",
                headers={"X-CSRF-Token": csrf},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["matched"])
        self.assertTrue(data["position_confirmed"])
        self.assertEqual(data["source_label"], "Camera Landmark Identified")
        self.assertEqual(data["detected_text"], target_qr)
        self.assertEqual(data["landmark"]["id"], lm["id"])
        self.assertIn("Academic Block A (Demo)", data["message"])
        self.assertIn("Ground Floor", data["message"])
        self.assertIn("Library Entrance", data["message"])

        # 3. Confirm unregistered QR payload still fails honestly
        with patch.object(cv2.QRCodeDetector, "detectAndDecode", return_value=("COGNITIVEPATH|UNKNOWN|QR", None, None)):
            resp_bad = self.client.post(
                "/api/landmarks/identify",
                data={"building_id": "1", "image": (io.BytesIO(buf.tobytes()), "qr_unknown.png")},
                content_type="multipart/form-data",
                headers={"X-CSRF-Token": csrf},
            )
        self.assertEqual(resp_bad.status_code, 200)
        bad_data = resp_bad.get_json()
        self.assertFalse(bad_data["matched"])
        self.assertFalse(bad_data["position_confirmed"])
        self.assertEqual(bad_data["source_label"], "Indoor Location Unavailable")

    def test_09_admin_crud_block_path_and_svg_upload_guard(self):
        self._login("admin@cognitivepath.demo", "Admin@12345")
        ov = self.client.get("/api/admin/overview")
        self.assertEqual(ov.status_code, 200)
        self.assertTrue(ov.get_json()["graph_validations"]["1"]["healthy"])

        csrf = self._get_csrf()
        # Reject malicious SVG upload
        bad_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        up = self.client.post(
            "/api/admin/floors/1/upload-map",
            data={"map_file": (io.BytesIO(bad_svg), "evil.svg")},
            content_type="multipart/form-data",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(up.status_code, 400)

        # Accept safe PNG floor plan upload
        img = np.full((120, 200, 3), 240, dtype=np.uint8)
        _, png_buf = cv2.imencode(".png", img)
        up_ok = self.client.post(
            "/api/admin/floors/1/upload-map",
            data={"map_file": (io.BytesIO(png_buf.tobytes()), "floor0.png"), "scale_meters_per_unit": "0.1"},
            content_type="multipart/form-data",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(up_ok.status_code, 200)

        # Create & delete a building cleanly
        b_new = self._post_json(
            "/api/admin/buildings",
            {"name": "Temp Annex", "code": "TMP-1", "category": "Office", "is_demo": True},
            csrf=csrf,
        )
        self.assertEqual(b_new.status_code, 201)
        bid = b_new.get_json()["id"]
        self.assertEqual(self._delete(f"/api/admin/buildings/{bid}", csrf=csrf).status_code, 200)

    def test_10_voice_guidance_ui_instructions_and_preferences(self):
        self._login("student@cognitivepath.demo", "Student@12345")
        nav_page = self.client.get("/navigation")
        self.assertEqual(nav_page.status_code, 200)
        html = nav_page.data.decode("utf-8")
        for marker in (
            'id="btn-voice-toggle"',
            'id="btn-voice-test"',
            'id="voice-lang-select"',
            'id="voice-select"',
            'id="voice-rate"',
            'id="voice-volume"',
            'id="voice-status-badge"',
            'id="voice-active-info"',
            'id="ctrl-repeat"',
            'Test Selected Voice',
        ):
            self.assertIn(marker, html)

        # Ensure navigation.js has no hardcoded en-US utterance override
        with open("static/js/navigation.js", "r", encoding="utf-8") as fh:
            js = fh.read()
        self.assertNotIn('"en-US"', js)
        self.assertIn("utter.voice = liveVoice;", js)
        self.assertIn("utter.lang = liveVoice.lang;", js)
        self.assertIn("voiceschanged", js)

        # Verify route instructions come directly from Dijkstra graph and use clear spoken phrasing
        rooms = self.client.get("/api/rooms?building_id=1").get_json()["rooms"]
        by_name = {r["name"]: r for r in rooms}
        csrf = self._get_csrf()
        r_acc = self._post_json(
            "/api/navigation/route",
            {
                "building_id": 1,
                "start_node_id": by_name["Main Entrance"]["node_id"],
                "end_node_id": by_name["Main Auditorium"]["node_id"],
                "accessible_only": True,
            },
            csrf=csrf,
        )
        self.assertEqual(r_acc.status_code, 200)
        steps_text = " | ".join(s["instruction"] for s in r_acc.get_json()["primary_route"]["steps"])
        self.assertIn("Proceed straight", steps_text)
        self.assertIn("Turn right", steps_text)
        self.assertIn("Turn left", steps_text)
        self.assertIn("Use the lift", steps_text)
        self.assertIn("You have reached your destination", steps_text)
        self.assertIn("meters", steps_text)

        # Verify voice preference persistence in SQLite
        p_off = self._patch_json("/api/auth/preferences", {"voice_enabled": 0}, csrf=csrf)
        self.assertEqual(p_off.status_code, 200)
        self.assertEqual(p_off.get_json()["user"]["voice_enabled"], 0)
        p_on = self._patch_json("/api/auth/preferences", {"voice_enabled": 1}, csrf=csrf)
        self.assertEqual(p_on.status_code, 200)
        self.assertEqual(p_on.get_json()["user"]["voice_enabled"], 1)

    def test_11_universal_building_discovery_share_links_onboarding_and_saved_routes(self):
        # 1. Public discovery directory & PWA assets
        self.assertEqual(self.client.get("/buildings").status_code, 200)
        self.assertEqual(self.client.get("/onboard").status_code, 200)
        self.assertEqual(self.client.get("/manifest.json").status_code, 200)
        self.assertEqual(self.client.get("/sw.js").status_code, 200)

        # 2. Public discovery excludes sample/demo rows by default; include_demo=1 returns them for internal tools
        disc_pub = self.client.get("/api/buildings/discover?q=Hyderabad&lat=17.3920&lon=78.4902").get_json()
        self.assertTrue(disc_pub["ok"])
        self.assertEqual(len(disc_pub["buildings"]), 0)

        disc = self.client.get("/api/buildings/discover?q=Hyderabad&lat=17.3920&lon=78.4902&include_demo=1").get_json()
        self.assertTrue(disc["ok"])
        self.assertGreaterEqual(len(disc["buildings"]), 2)
        self.assertEqual(disc["buildings"][0]["code"], "MED-DEMO")
        self.assertTrue(disc["buildings"][0]["within_campus_radius"])

        # 3. Shareable building link redirects cleanly (or prompts login with next=/navigation?building_id=...)
        share_anon = self.client.get("/b/ACAD-DEMO")
        self.assertEqual(share_anon.status_code, 302)
        self.assertIn("building_id%3D1", share_anon.headers["Location"])
        # Unknown building code serves honest 404 onboarding page
        self.assertEqual(self.client.get("/b/UNKNOWN-BLDG").status_code, 404)

        # 4. Submit unregistered building onboarding request
        csrf = self._get_csrf()
        req_res = self._post_json(
            "/api/buildings/requests",
            {
                "building_name": "City Science Museum",
                "organization": "City Trust",
                "category": "Public Building",
                "city": "Pune",
                "contact_name": "Riya Verma",
                "contact_email": "riya@museum.org",
                "floors_estimate": 3,
                "notes": "PDF floor plans available.",
            },
            csrf=csrf,
        )
        self.assertEqual(req_res.status_code, 201)
        req_id = req_res.get_json()["id"]

        # 5. Admin reviews request, checks cross-building validation & unique QR enforcement
        self._login("admin@cognitivepath.demo", "Admin@12345")
        csrf = self._get_csrf()
        reqs = self.client.get("/api/admin/building-requests").get_json()["requests"]
        self.assertTrue(any(r["id"] == req_id and r["status"] == "pending" for r in reqs))
        upd = self._patch_json(f"/api/admin/building-requests/{req_id}", {"status": "approved"}, csrf=csrf)
        self.assertEqual(upd.status_code, 200)

        # Suggest unique building-scoped QR
        s_qr = self.client.get("/api/admin/landmarks/suggest-qr?building_id=1&floor_id=1&name=East+Gate").get_json()
        self.assertTrue(s_qr["ok"])
        self.assertIn("COGNITIVEPATH|ACAD_DEMO|F0|EAST_GATE", s_qr["qr_code_value"])

        # Reject duplicate QR across buildings
        dup_lm = self._post_json(
            "/api/admin/landmarks",
            {
                "building_id": 2,
                "floor_id": 4,
                "name": "Duplicate Marker",
                "qr_code_value": "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE",
            },
            csrf=csrf,
        )
        self.assertEqual(dup_lm.status_code, 409)

        # Reject cross-building edge connection
        bad_edge = self._post_json(
            "/api/admin/edges",
            {"from_node_id": 1, "to_node_id": 48, "distance_m": 10.0, "edge_type": "corridor"},
            csrf=csrf,
        )
        self.assertEqual(bad_edge.status_code, 400)

        # Reject floor-from-wrong-building on room creation
        bad_room = self._post_json(
            "/api/admin/rooms",
            {"building_id": 1, "floor_id": 4, "name": "Wrong Floor Room"},
            csrf=csrf,
        )
        self.assertEqual(bad_room.status_code, 400)

        # 6. Smart Route Memory: Save & delete route
        rooms = self.client.get("/api/rooms?building_id=1").get_json()["rooms"]
        bn = {r["name"]: r for r in rooms}
        sr = self._post_json(
            "/api/saved-routes",
            {
                "building_id": 1,
                "start_node_id": bn["Main Entrance"]["node_id"],
                "end_node_id": bn["Central Library"]["node_id"],
                "accessible_only": True,
            },
            csrf=csrf,
        )
        self.assertEqual(sr.status_code, 201)
        sr_id = sr.get_json()["id"]
        sr_list = self.client.get("/api/saved-routes").get_json()["saved_routes"]
        self.assertEqual(len(sr_list), 1)
        self.assertEqual(self._delete(f"/api/saved-routes/{sr_id}", csrf=csrf).status_code, 200)

    def test_12_global_cities_categories_and_custom_onboarding(self):
        # 1. Dynamic countries, all 28 Indian states + 8 UTs = 36 regions
        countries = [c["name"] for c in self.client.get("/api/locations/countries").get_json()["countries"]]
        for cname in ("India", "United States", "United Kingdom", "Singapore", "United Arab Emirates"):
            self.assertIn(cname, countries)

        india_states = self.client.get("/api/locations/states?country=India").get_json()["states"]
        self.assertEqual(len(india_states), 36)

        # 2. Verify all requested test cities exist dynamically in DB
        all_cities = {c["name"] for c in self.client.get("/api/locations/cities?limit=300").get_json()["cities"]}
        for city in (
            "Hyderabad", "Chennai", "Madurai", "Bengaluru", "Mumbai", "Delhi",
            "Vijayawada", "Visakhapatnam", "Coimbatore",
            "New York", "London", "Singapore", "Dubai",
        ):
            self.assertIn(city, all_cities)

        # 3. Verify all 20 requested categories exist dynamically in DB
        cats = {bc["name"] for bc in self.client.get("/api/categories").get_json()["categories"]}
        for cat in (
            "Colleges and Universities", "Schools", "Hospitals and Clinics", "Shopping Malls",
            "Airports", "Railway Stations", "Bus Terminals", "Government Offices",
            "Private Offices", "Banks", "Hotels", "Libraries", "Museums",
            "Convention Centres", "Industrial Buildings", "Apartment Complexes",
            "Residential Buildings", "Stadiums", "Entertainment Centres", "Other",
        ):
            self.assertIn(cat, cats)

        # 4. Admin adds brand-new city, country & custom category without code changes
        self._login("admin@cognitivepath.demo", "Admin@12345")
        csrf = self._get_csrf()
        self.assertEqual(
            self._post_json("/api/admin/countries", {"name": "Thailand", "iso_code": "TH"}, csrf=csrf).status_code,
            201,
        )
        self.assertEqual(
            self._post_json("/api/admin/cities", {"country": "Thailand", "state": "Bangkok", "name": "Bangkok"}, csrf=csrf).status_code,
            201,
        )
        cat_res = self._post_json(
            "/api/admin/categories",
            {"name": "Botanical Gardens", "description": "Outdoor/indoor conservatory"},
            csrf=csrf,
        )
        self.assertEqual(cat_res.status_code, 201)

        # Register a building using a brand-new city & custom category -> auto-discoverable globally
        b_res = self._post_json(
            "/api/admin/buildings",
            {
                "name": "Madurai Meenakshi Tech Hub",
                "code": "MDU-HUB",
                "country": "India",
                "state": "Tamil Nadu",
                "city": "Madurai",
                "category": "Botanical Gardens",
                "latitude": 9.9252,
                "longitude": 78.1198,
                "is_demo": False,
            },
            csrf=csrf,
        )
        self.assertEqual(b_res.status_code, 201)

        found = self.client.get("/api/buildings/discover?country=India&city=Madurai&category=Botanical+Gardens").get_json()["buildings"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["code"], "MDU-HUB")

        # Filtering an unregistered city returns 0 cleanly
        empty = self.client.get("/api/buildings/discover?city=Singapore").get_json()["buildings"]
        self.assertEqual(len(empty), 0)

        # Registering another city via building creation auto-indexes it into /api/locations/cities
        self.assertEqual(
            self._post_json(
                "/api/admin/buildings",
                {
                    "name": "Changi Demo Terminal",
                    "code": "SIN-T1",
                    "country": "Singapore",
                    "state": "Central Singapore",
                    "city": "Jurong West",
                    "category": "Airports",
                },
                csrf=csrf,
            ).status_code,
            201,
        )
        jw = [c["name"] for c in self.client.get("/api/locations/cities?q=Jurong").get_json()["cities"]]
        self.assertIn("Jurong West", jw)

    def test_13_global_geo_autocomplete_cache_and_building_separation(self):
        from unittest.mock import MagicMock, patch
        import requests as _req

        # 1. Local DB village/town partial search + location_type
        conn = get_db_connection(self.db_path)
        tn_id = conn.execute("SELECT id FROM states WHERE name = 'Tamil Nadu'").fetchone()["id"]
        in_id = conn.execute("SELECT id FROM countries WHERE name = 'India'").fetchone()["id"]
        conn.execute(
            "INSERT INTO cities (country_id, state_id, district, name, location_type, latitude, longitude) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (in_id, tn_id, "Madurai", "Alanganallur", "Town", 10.049, 78.086),
        )
        conn.commit()
        conn.close()

        local_only = self.client.get("/api/geo/search?q=Alanga&external=0").get_json()
        self.assertTrue(local_only["ok"])
        self.assertEqual(len(local_only["results"]), 1)
        self.assertEqual(local_only["results"][0]["name"], "Alanganallur")
        self.assertEqual(local_only["results"][0]["location_type"], "Town")
        self.assertEqual(local_only["results"][0]["district"], "Madurai")
        self.assertEqual(local_only["results"][0]["state"], "Tamil Nadu")
        self.assertEqual(local_only["results"][0]["status_label"], "Location available")
        self.assertFalse(local_only["results"][0]["indoor_navigation_available"])

        # 2. Mocked live Photon/Nominatim response -> normalized, paginated & cached in SQLite
        fake_photon = {
            "features": [
                {
                    "geometry": {"coordinates": [78.338, 10.031]},
                    "properties": {
                        "osm_type": "N", "osm_id": 101, "osm_key": "place", "osm_value": "village",
                        "name": "Melur Village", "county": "Madurai", "state": "Tamil Nadu",
                        "country": "India", "countrycode": "IN",
                    },
                },
                {
                    "geometry": {"coordinates": [78.349, 10.032]},
                    "properties": {
                        "osm_type": "N", "osm_id": 102, "osm_key": "place", "osm_value": "village",
                        "name": "Melur East", "county": "Madurai", "state": "Tamil Nadu",
                        "country": "India", "countrycode": "IN",
                    },
                },
            ]
        }

        def _fake_get(url, **kwargs):
            m = MagicMock(ok=True, status_code=200)
            if "photon" in url:
                m.json.return_value = fake_photon
            else:
                m.json.return_value = []
            return m

        with patch("services.geo_service.requests.get", side_effect=_fake_get) as m_get:
            r1 = self.client.get("/api/geo/search?q=Melur&country=India&state=Tamil+Nadu&page=1&limit=1").get_json()
            self.assertEqual(r1["external_status"], "ok")
            self.assertEqual(len(r1["results"]), 1)
            self.assertTrue(r1["has_more"])
            self.assertEqual(r1["results"][0]["location_type"], "Village")
            first_calls = m_get.call_count
            self.assertGreaterEqual(first_calls, 1)

            # Second call MUST hit persistent SQLite geo_cache (0 extra HTTP calls)
            r2 = self.client.get("/api/geo/search?q=Melur&country=India&state=Tamil+Nadu&page=2&limit=1").get_json()
            self.assertEqual(r2["external_status"], "cached")
            self.assertEqual(len(r2["results"]), 1)
            self.assertEqual(m_get.call_count, first_calls)

        # 3. Graceful offline fallback (never crashes or fakes results)
        with patch("services.geo_service.requests.get", side_effect=_req.ConnectionError("offline")):
            r_off = self.client.get("/api/geo/search?q=SmallvilleTest").get_json()
            self.assertTrue(r_off["ok"])
            self.assertEqual(r_off["external_status"], "unavailable")
            self.assertEqual(r_off["results"], [])

        # 4. Separate registered vs discovered buildings cleanly
        fake_overpass = MagicMock(ok=True, status_code=200)
        fake_overpass.json.return_value = {
            "elements": [
                {"type": "way", "id": 999, "center": {"lat": 17.386, "lon": 78.487}, "tags": {"name": "City Public Hospital", "amenity": "hospital"}}
            ]
        }
        with patch("services.geo_service.requests.post", return_value=fake_overpass):
            gb = self.client.get("/api/geo/buildings?city=Hyderabad&state=Telangana&country=India&lat=17.385&lon=78.4867&include_demo=1").get_json()
            self.assertTrue(gb["ok"])
            self.assertGreaterEqual(len(gb["registered_buildings"]), 1)
            self.assertEqual(gb["registered_buildings"][0]["badge_status"], "Indoor navigation available")
            self.assertTrue(gb["registered_buildings"][0]["indoor_navigation_available"])
            self.assertEqual(len(gb["discovered_buildings"]), 1)
            self.assertEqual(gb["discovered_buildings"][0]["badge_status"], "Building discovered")
            self.assertFalse(gb["discovered_buildings"][0]["indoor_navigation_available"])

            # Default public request excludes sample/demo buildings cleanly
            gb_pub = self.client.get("/api/geo/buildings?city=Hyderabad&state=Telangana&country=India&lat=17.385&lon=78.4867").get_json()
            self.assertEqual(gb_pub["registered_buildings"], [])

    def test_14_camera_navigation_ui_and_error_handling(self):
        self._login("student@cognitivepath.demo", "Student@12345")
        r = self.client.get("/navigation")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode("utf-8")
        for marker in (
            'id="camera-status-badge"',
            'id="camera-device-label"',
            'id="camera-detected-landmark"',
            'id="camera-result"',
            'id="btn-cam-start"',
            'id="btn-cam-scan"',
            'id="btn-cam-capture"',
            'id="btn-cam-switch"',
            'id="btn-cam-stop"',
            'Open Camera',
            'Start Scanning',
            'Scan QR Code',
            'Switch Camera',
            'Stop Camera',
        ):
            self.assertIn(marker, html)

        with open("static/js/navigation.js", "r", encoding="utf-8") as fh:
            js = fh.read()
        for snippet in (
            "navigator.mediaDevices.getUserMedia",
            "enumerateDevices",
            "NotAllowedError",
            "NotFoundError",
            "NotReadableError",
            "OverconstrainedError",
            "pagehide",
            "visibilitychange",
            "Route deviation detected",
        ):
            self.assertIn(snippet, js)

        # Reject invalid/corrupt image payload cleanly (never fake success)
        csrf = self._get_csrf()
        bad = self.client.post(
            "/api/landmarks/identify",
            data={"building_id": "1", "image": (io.BytesIO(b"not-an-image"), "corrupt.jpg")},
            content_type="multipart/form-data",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(bad.get_json()["ok"])

    def test_15_reverse_geocode_hierarchy_and_nearby_places(self):
        from unittest.mock import MagicMock, patch
        import requests as _req

        # 1. Missing coordinates rejected cleanly with 400
        self.assertEqual(self.client.get("/api/geo/nearby").status_code, 400)
        self.assertEqual(self.client.get("/api/geo/reverse").status_code, 400)

        # 2. Reverse geocoding returns FULL exact hierarchy alongside original coordinates
        fake_rev = MagicMock(ok=True, status_code=200)
        fake_rev.json.return_value = {
            "name": "Kollam Tirumangalam",
            "addresstype": "road",
            "display_name": "Kollam Tirumangalam, Krishnankoil, Srivilliputhur, Virudhunagar, Tamil Nadu, 626125, India",
            "address": {
                "road": "Kollam Tirumangalam",
                "village": "Krishnankoil",
                "county": "Srivilliputhur",
                "state_district": "Virudhunagar",
                "state": "Tamil Nadu",
                "postcode": "626125",
                "country": "India",
                "country_code": "in",
            },
        }
        with patch("services.geo_service.requests.get", return_value=fake_rev):
            rv = self.client.get("/api/geo/reverse?lat=9.5668016&lon=77.6896369").get_json()
        self.assertTrue(rv["ok"])
        self.assertEqual(rv["village"], "Krishnankoil")
        self.assertEqual(rv["subdistrict"], "Srivilliputhur")
        self.assertEqual(rv["district"], "Virudhunagar")
        self.assertEqual(rv["state"], "Tamil Nadu")
        self.assertEqual(rv["country"], "India")
        self.assertEqual(rv["postcode"], "626125")
        self.assertEqual(rv["street"], "Kollam Tirumangalam")
        self.assertEqual(rv["location_type"], "Village")
        self.assertAlmostEqual(rv["lat"], 9.566802, places=5)
        self.assertAlmostEqual(rv["lon"], 77.689637, places=5)
        self.assertFalse(rv["indoor_identified"])

        # 3. Nearby hospitals bounded search filters strictly by radius, OSM category/type, excludes blood banks/offices/streets, dedupes campus dupes & recalculates distance on cache hits
        fake_nom = MagicMock(ok=True, status_code=200)
        fake_nom.json.return_value = [
            {
                "osm_type": "way",
                "osm_id": 11,
                "category": "amenity",
                "type": "hospital",
                "name": "Osmania General Hospital",
                "lat": "17.3712",
                "lon": "78.4744",
                "display_name": "Osmania General Hospital, Afzalgunj, Hyderabad, Telangana, India",
                "address": {"city": "Hyderabad", "state_district": "Hyderabad", "state": "Telangana", "country": "India"},
            },
            {
                "osm_type": "node",
                "osm_id": 12,
                "category": "amenity",
                "type": "hospital",
                "name": "Osmania General Hospital",
                "lat": "17.3716",
                "lon": "78.4748",
                "display_name": "Osmania General Hospital, Afzalgunj, Hyderabad, Telangana, India",
                "address": {"city": "Hyderabad", "state_district": "Hyderabad", "state": "Telangana", "country": "India"},
            },
            {
                "osm_type": "way",
                "osm_id": 13,
                "category": "highway",
                "type": "residential",
                "name": "Hospital Road",
                "lat": "17.3860",
                "lon": "78.4870",
                "display_name": "Hospital Road, Koti, Hyderabad, Telangana, India",
                "address": {"city": "Hyderabad", "state": "Telangana", "country": "India"},
            },
            {
                "osm_type": "node",
                "osm_id": 15,
                "category": "amenity",
                "type": "hospital",
                "name": "Office Of The Director Of Health, Telangana",
                "lat": "17.3881",
                "lon": "78.4883",
                "display_name": "Office Of The Director Of Health, Koti, Hyderabad, Telangana, India",
                "address": {"city": "Hyderabad", "state_district": "Hyderabad", "state": "Telangana", "country": "India"},
            },
            {
                "osm_type": "node",
                "osm_id": 16,
                "category": "amenity",
                "type": "hospital",
                "name": "Osmania Blood Bank",
                "lat": "17.3728",
                "lon": "78.4740",
                "display_name": "Osmania Blood Bank, Afzalgunj, Hyderabad, Telangana, India",
                "address": {"city": "Hyderabad", "state_district": "Hyderabad", "state": "Telangana", "country": "India"},
            },
            {
                "osm_type": "way",
                "osm_id": 14,
                "category": "amenity",
                "type": "hospital",
                "name": "Far Away Hospital",
                "lat": "17.5500",
                "lon": "78.6500",
                "display_name": "Far Away Hospital, Outskirts",
                "address": {"state": "Telangana", "country": "India"},
            },
        ]
        with patch("services.geo_service.requests.get", return_value=fake_nom) as m_get:
            nb1 = self.client.get(
                "/api/geo/nearby?lat=17.3850&lon=78.4867&category=Hospitals+and+Clinics&radius_m=3000"
            ).get_json()
            self.assertTrue(nb1["ok"])
            self.assertEqual(nb1["external_status"], "ok")
            # Sample/demo buildings must NOT appear in public nearby hospital results!
            self.assertEqual(nb1["registered_buildings"], [])
            self.assertEqual(len(nb1["nearby_places"]), 1)
            self.assertEqual(nb1["nearby_places"][0]["name"], "Osmania General Hospital")
            self.assertFalse(nb1["nearby_places"][0]["indoor_navigation_available"])
            self.assertEqual(nb1["nearby_places"][0]["badge_status"], "Building discovered")
            d_first = nb1["nearby_places"][0]["distance_m"]
            first_calls = m_get.call_count

            # Slightly shifted GPS hits SQLite geo_cache AND recalculates exact distance (0 extra HTTP calls)
            nb2 = self.client.get(
                "/api/geo/nearby?lat=17.3854&lon=78.4869&category=Hospitals+and+Clinics&radius_m=3000"
            ).get_json()
            self.assertEqual(nb2["external_status"], "cached")
            self.assertEqual(m_get.call_count, first_calls)
            self.assertNotEqual(nb2["nearby_places"][0]["distance_m"], d_first)

        # 3b. Empty hospitals result clearly says "No Nearby Hospitals Found"
        fake_empty = MagicMock(ok=True, status_code=200)
        fake_empty.json.return_value = []
        with patch("services.geo_service.requests.get", return_value=fake_empty):
            nb_none = self.client.get(
                "/api/geo/nearby?lat=9.5668&lon=77.6896&category=Hospitals+and+Clinics&radius_m=1000"
            ).get_json()
            self.assertEqual(nb_none["nearby_places"], [])
            self.assertIn("No Nearby Hospitals Found", nb_none["message"])

        # 3c. Searching building name with NO location filters must NOT crash with IndexError (HTTP 200!)
        def _fake_bldg_get(url, **kwargs):
            m = MagicMock(ok=True, status_code=200)
            if "wikidata" in url:
                m.json.return_value = {"search": []}
            else:
                m.json.return_value = [
                    {
                        "osm_type": "way",
                        "osm_id": 777,
                        "category": "amenity",
                        "type": "university",
                        "name": "Kalasalingam Academy of Research and Education",
                        "lat": "9.5743",
                        "lon": "77.6761",
                        "display_name": "Kalasalingam Academy of Research and Education, Krishnankoil, Virudhunagar, Tamil Nadu, India",
                        "address": {"village": "Krishnankoil", "state_district": "Virudhunagar", "state": "Tamil Nadu", "country": "India"},
                    }
                ]
            return m
        with patch("services.geo_service.requests.get", side_effect=_fake_bldg_get):
            r_no_scope = self.client.get("/api/geo/buildings?q=Kalasalingam+Academy+of+Research+and+Education")
            self.assertEqual(r_no_scope.status_code, 200)
            self.assertEqual(r_no_scope.get_json()["discovered_buildings"][0]["name"], "Kalasalingam Academy of Research and Education")

        # 4. Generic destination search "Hospital" routes to nearby bounded lookup (excludes demo buildings!)
        ds = self.client.get("/api/geo/destination-search?q=Hospital&lat=17.3850&lon=78.4867").get_json()
        self.assertTrue(ds["ok"])
        names = [r["name"] for r in ds["results"]]
        self.assertNotIn("Medical Pavilion (Demo)", names)

        # 5. Offline graceful fallback on /api/geo/nearby
        with patch("services.geo_service.requests.get", side_effect=_req.ConnectionError("offline")):
            nb_off = self.client.get(
                "/api/geo/nearby?lat=9.5668&lon=77.6896&category=Pharmacies&radius_m=5000"
            ).get_json()
            self.assertTrue(nb_off["ok"])
            self.assertEqual(nb_off["external_status"], "unavailable")
            self.assertEqual(nb_off["nearby_places"], [])

        # 6. /navigation renders nearby UI controls cleanly
        self._login("student@cognitivepath.demo", "Student@12345")
        html = self.client.get("/navigation").data.decode("utf-8")
        for marker in (
            'id="nearby-places-panel"',
            'id="nearby-cat-select"',
            'id="nearby-radius-select"',
            'id="btn-find-nearby"',
            'id="nearby-source-badge"',
            'id="nearby-results-grid"',
            'nearby-chip',
        ):
            self.assertIn(marker, html)

        # 7. /api/geo/buildings falls back to Nominatim bounded viewbox when Overpass fails
        with patch("services.geo_service.requests.post", side_effect=_req.ConnectionError("overpass down")), \
             patch("services.geo_service.requests.get", return_value=fake_nom):
            gb_fb = self.client.get(
                "/api/geo/buildings?city=Hyderabad&state=Telangana&country=India&category=Hospitals+and+Clinics&lat=17.3850&lon=78.4867&radius_m=3000"
            ).get_json()
            self.assertTrue(gb_fb["ok"])
            self.assertGreaterEqual(len(gb_fb["discovered_buildings"]), 1)
            self.assertEqual(gb_fb["discovered_buildings"][0]["name"], "Osmania General Hospital")

    def test_16_location_category_auto_discovery_and_mislabeled_school_rescue(self):
        from unittest.mock import MagicMock, patch
        import requests as _req

        # 1. All requested building categories are seeded dynamically in SQLite
        cats = {c["name"] for c in self.client.get("/api/categories").get_json()["categories"]}
        for required in (
            "Schools",
            "Colleges and Universities",
            "Hospitals and Clinics",
            "Pharmacies",
            "Railway Stations",
            "Bus Terminals",
            "Airports",
            "Shopping Malls",
            "Banks and ATMs",
            "Government Offices",
            "Hotels",
            "Libraries",
            "Restaurants",
            "Religious Buildings",
            "Museums",
            "Public Buildings",
            "Other",
        ):
            self.assertIn(required, cats)

        # 2. /buildings renders radius selector (1km/3km/5km/10km/Entire locality) & Leaflet discovery map
        html = self.client.get("/buildings").data.decode("utf-8")
        for marker in (
            'id="dir-radius"',
            'Entire locality',
            'id="dir-map-section"',
            'id="dir-map"',
            'leaflet@1.9.4',
            'id="dir-discover-btn"',
        ):
            self.assertIn(marker, html)

        # 3. Auto-discovery with NO manual building name rescues mis-tagged real school (Linga Global School)
        fake_photon_schools = {
            "features": [
                {
                    "geometry": {"coordinates": [77.6829558, 9.5750421]},
                    "properties": {
                        "osm_type": "W",
                        "osm_id": 501,
                        "osm_key": "building",
                        "osm_value": "apartments",
                        "name": "Linga Global School",
                        "city": "Krishnankoil",
                        "county": "Virudhunagar",
                        "state": "Tamil Nadu",
                        "country": "India",
                    },
                },
                {
                    "geometry": {"coordinates": [77.6319495, 9.514714]},
                    "properties": {
                        "osm_type": "W",
                        "osm_id": 502,
                        "osm_key": "building",
                        "osm_value": "yes",
                        "name": "Sacred Heart Girls Higher Secondary School",
                        "city": "Srivilliputhur",
                        "county": "Virudhunagar",
                        "state": "Tamil Nadu",
                        "country": "India",
                    },
                },
                {
                    "geometry": {"coordinates": [77.685, 9.570]},
                    "properties": {
                        "osm_type": "W",
                        "osm_id": 503,
                        "osm_key": "highway",
                        "osm_value": "residential",
                        "name": "School Road",
                        "city": "Krishnankoil",
                        "state": "Tamil Nadu",
                        "country": "India",
                    },
                },
            ]
        }

        def _fake_get(url, **kwargs):
            m = MagicMock(ok=True, status_code=200)
            if "photon" in url:
                m.json.return_value = fake_photon_schools
            else:
                m.json.return_value = []
            return m

        with patch("services.geo_service.requests.post", side_effect=_req.ConnectionError("overpass down")), \
             patch("services.geo_service.requests.get", side_effect=_fake_get):
            d10 = self.client.get(
                "/api/geo/buildings?city=Krishnankoil&district=Virudhunagar&state=Tamil+Nadu&country=India&category=Schools&lat=9.566802&lon=77.689637&radius_m=10000"
            ).get_json()
            names = [b["name"] for b in d10["discovered_buildings"]]
            self.assertIn("Linga Global School", names)
            self.assertIn("Sacred Heart Girls Higher Secondary School", names)
            self.assertNotIn("School Road", names)
            # Nearest first: Linga Global School (~1.17 km) MUST come before Sacred Heart (~8.6 km)
            self.assertEqual(names[0], "Linga Global School")

            # Strict 1 km radius excludes both (~1.17 km & ~8.6 km)
            d1 = self.client.get(
                "/api/geo/buildings?city=Krishnankoil&district=Virudhunagar&state=Tamil+Nadu&country=India&category=Schools&lat=9.566802&lon=77.689637&radius_m=1000"
            ).get_json()
            self.assertEqual(d1["discovered_buildings"], [])

            # radius_m=0 ("Entire locality") searches up to 15 km and returns both
            d_all = self.client.get(
                "/api/geo/buildings?city=Krishnankoil&district=Virudhunagar&state=Tamil+Nadu&country=India&category=Schools&lat=9.566802&lon=77.689637&radius_m=0"
            ).get_json()
            self.assertEqual(len(d_all["discovered_buildings"]), 2)

    def test_17_smart_memory_safety_alerts_and_caregiver(self):
        # 1. Protected routes when logged out
        self.assertEqual(self.client.get("/caregiver").status_code, 302)
        self.assertEqual(self.client.get("/api/alerts/settings").status_code, 401)

        self._login("student@cognitivepath.demo", "Student@12345")
        csrf = self._get_csrf()

        # 2. Caregiver dashboard HTML contains all required controls & honest browser note
        cg_html = self.client.get("/caregiver").data.decode("utf-8")
        for marker in (
            'id="cg-scheduled-enabled"',
            'id="cg-inactivity-enabled"',
            'id="cg-deviation-enabled"',
            'id="cg-buzzer-enabled"',
            'id="cg-inactivity-mins"',
            'id="cg-cooldown-mins"',
            'id="cg-buzzer-vol"',
            'id="cg-test-buzzer"',
            'id="cg-lang"',
            'id="cg-voice"',
            'id="cg-voice-rate"',
            'id="cg-test-voice"',
            'id="cg-ec-name"',
            'id="cg-ec-phone"',
            'id="cg-reminder-form"',
            'id="cg-history-body"',
            'id="cg-save-contact"',
            'Family Support Dashboard',
            'Alert Settings',
            'Reminder Settings',
            'Voice Settings',
            'Emergency Contact',
            'Alert History',
        ):
            self.assertIn(marker, cg_html)

        # 3. Persist caregiver settings in SQLite (Tamil mother tongue, buzzer vol, inactivity, emergency contact)
        save_res = self.client.put(
            "/api/alerts/settings",
            json={
                "scheduled_enabled": True,
                "inactivity_enabled": True,
                "deviation_enabled": True,
                "inactivity_minutes": 4,
                "inactivity_cooldown_minutes": 6,
                "buzzer_enabled": True,
                "buzzer_volume": 0.55,
                "preferred_language": "ta",
                "voice_rate": 0.85,
                "voice_volume": 0.9,
                "emergency_contact_name": "Lakshmi Devi",
                "emergency_contact_relation": "Daughter",
                "emergency_contact_phone": "+91 9876543210",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(save_res.status_code, 200)
        got = self.client.get("/api/alerts/settings").get_json()["settings"]
        self.assertEqual(got["inactivity_minutes"], 4)
        self.assertEqual(got["inactivity_cooldown_minutes"], 6)
        self.assertAlmostEqual(got["buzzer_volume"], 0.55, places=2)
        self.assertEqual(got["preferred_language"], "ta")
        self.assertEqual(got["emergency_contact_name"], "Lakshmi Devi")

        # 4. Scheduled reminders validation + CRUD (multiple reminders + selected days)
        bad_time = self._post_json(
            "/api/alerts/reminders",
            {"title": "Bad Time", "reminder_time": "25:99"},
            csrf=csrf,
        )
        self.assertEqual(bad_time.status_code, 400)

        r1 = self._post_json(
            "/api/alerts/reminders",
            {
                "title": "Morning Medicine",
                "message": "Take tablet near the kitchen.",
                "reminder_time": "08:30",
                "days": [0, 2, 4],
                "target_building_id": 1,
            },
            csrf=csrf,
        )
        self.assertEqual(r1.status_code, 201)
        rid = r1.get_json()["reminder"]["id"]

        r2 = self._post_json(
            "/api/alerts/reminders",
            {"title": "Evening Walk", "reminder_time": "17:15", "days": [0, 1, 2, 3, 4, 5, 6]},
            csrf=csrf,
        )
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(len(self.client.get("/api/alerts/reminders").get_json()["reminders"]), 2)

        # 5. Atomic trigger deduplication (prevents duplicate alerts across tabs)
        t1 = self._post_json(f"/api/alerts/reminders/{rid}/trigger", {"trigger_stamp": "2026-12-27 08:30"}, csrf=csrf)
        self.assertTrue(t1.get_json()["claimed"])
        ev_id = t1.get_json()["event"]["id"]
        t2 = self._post_json(f"/api/alerts/reminders/{rid}/trigger", {"trigger_stamp": "2026-12-27 08:30"}, csrf=csrf)
        self.assertFalse(t2.get_json()["claimed"])

        # 6. Snooze & Dismiss
        sn = self._post_json(f"/api/alerts/reminders/{rid}/snooze", {"minutes": 5}, csrf=csrf)
        self.assertEqual(sn.status_code, 200)
        self.assertTrue(sn.get_json()["reminder"]["snooze_until"])
        dm = self._post_json(f"/api/alerts/reminders/{rid}/dismiss", {"event_id": ev_id}, csrf=csrf)
        self.assertEqual(dm.status_code, 200)
        self.assertIsNone(dm.get_json()["reminder"]["snooze_until"])

        # 7. Log & resolve inactivity + route deviation events and filter history
        dev_ev = self._post_json(
            "/api/alerts/events",
            {"alert_type": "deviation", "title": "Off Route", "message": "Detected off planned route", "building_id": 1},
            csrf=csrf,
        ).get_json()["event"]
        self.client.patch(
            f"/api/alerts/events/{dev_ev['id']}",
            json={"status": "guide_back"},
            headers={"X-CSRF-Token": csrf},
        )
        self._post_json(
            "/api/alerts/events",
            {"alert_type": "inactivity", "title": "Gentle Check-In", "message": "Inactive for 4 min"},
            csrf=csrf,
        )

        dev_hist = self.client.get("/api/alerts/history?type=deviation").get_json()["events"]
        self.assertEqual(len(dev_hist), 1)
        self.assertEqual(dev_hist[0]["status"], "guide_back")

        all_hist = self.client.get("/api/alerts/history").get_json()["events"]
        self.assertGreaterEqual(len(all_hist), 4)

        # Delete single reminder & clear history
        self.assertEqual(
            self.client.delete(f"/api/alerts/reminders/{rid}", headers={"X-CSRF-Token": csrf}).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete("/api/alerts/history", headers={"X-CSRF-Token": csrf}).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/alerts/history").get_json()["events"], [])

        # 8. Confirm global JS & SW support mother-tongue voices (ta/te/hi/en), buzzer, Guide Me Back, notifications
        with open("static/js/alerts.js", "r", encoding="utf-8") as fh:
            ajs = fh.read()
        for snippet in ("AudioContext", "Open Navigation", "Snooze (5 min)", "Resume Navigation", "Guide Me Back", "Tamil", "Telugu", "Hindi"):
            self.assertIn(snippet, ajs)
        with open("static/sw.js", "r", encoding="utf-8") as fh:
            swjs = fh.read()
        self.assertIn("notificationclick", swjs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
