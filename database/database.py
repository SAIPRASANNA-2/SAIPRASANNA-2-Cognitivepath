import json
import sqlite3
from pathlib import Path
from werkzeug.security import generate_password_hash
from flask import current_app, g

from database.db_adapter import connect_postgres, is_postgres_url

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
PG_SCHEMA_PATH = Path(__file__).resolve().parent / "schema_pg.sql"


def get_db_connection(db_path: str | None = None, database_url: str | None = None):
    if database_url is None and db_path is None:
        try:
            database_url = current_app.config.get("ACTIVE_DB_URL") or ""
        except RuntimeError:
            database_url = ""
    if is_postgres_url(database_url):
        return connect_postgres(database_url)

    path = db_path or current_app.config["DATABASE_PATH"]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_db():
    if "db" not in g:
        g.db = get_db_connection()
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(db_path: str | None = None, seed_demo: bool = True, database_url: str | None = None) -> None:
    using_pg = is_postgres_url(database_url)
    conn = get_db_connection(db_path=db_path, database_url=database_url)
    try:
        if using_pg:
            pg_schema_sql = PG_SCHEMA_PATH.read_text(encoding="utf-8")
            conn.executescript(pg_schema_sql)
            conn.commit()
        else:
            schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
            # Run additive column migrations BEFORE creating indexes on new columns
            _apply_safe_migrations(conn)
            conn.executescript(schema_sql)
            conn.commit()
        if seed_demo:
            _seed_if_empty(conn)
            _ensure_demo_qr_landmarks(conn)
            _seed_global_reference_data(conn)
            _backfill_demo_building_locations(conn)
    finally:
        conn.close()


def _apply_safe_migrations(conn: sqlite3.Connection) -> None:
    """Safely add new Universal Platform columns to existing SQLite tables without losing data."""
    cur = conn.cursor()
    tbl_exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='buildings'"
    ).fetchone()
    if tbl_exists:
        existing_cols = {r[1] for r in cur.execute("PRAGMA table_info(buildings)").fetchall()}
        additions = [
            ("organization", "TEXT NOT NULL DEFAULT ''"),
            ("city", "TEXT NOT NULL DEFAULT ''"),
            ("state", "TEXT NOT NULL DEFAULT ''"),
            ("country", "TEXT NOT NULL DEFAULT 'India'"),
            ("postal_code", "TEXT NOT NULL DEFAULT ''"),
            ("accessibility_notes", "TEXT NOT NULL DEFAULT ''"),
            ("status", "TEXT NOT NULL DEFAULT 'active'"),
            ("updated_at", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col, col_def in additions:
            if col not in existing_cols:
                cur.execute(f"ALTER TABLE buildings ADD COLUMN {col} {col_def}")
        cur.execute("UPDATE buildings SET updated_at = created_at WHERE updated_at = ''")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_buildings_city ON buildings(city)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_buildings_status ON buildings(status)")

    lm_exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='landmarks'"
    ).fetchone()
    if lm_exists:
        # Check for any duplicate non-empty qr_code_value before adding unique index
        dups = cur.execute(
            """
            SELECT qr_code_value, COUNT(*) AS cnt FROM landmarks
            WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''
            GROUP BY qr_code_value HAVING cnt > 1
            """
        ).fetchall()
        if not dups:
            cur.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_landmarks_qr_unique
                ON landmarks(qr_code_value)
                WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != ''
                """
            )

    # Upgrade cities table with location_type and district for global settlements (villages/towns/districts)
    cities_exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cities'"
    ).fetchone()
    if cities_exists:
        city_cols = {r[1] for r in cur.execute("PRAGMA table_info(cities)").fetchall()}
        if "district" not in city_cols:
            cur.execute("ALTER TABLE cities ADD COLUMN district TEXT NOT NULL DEFAULT ''")
        if "location_type" not in city_cols:
            cur.execute("ALTER TABLE cities ADD COLUMN location_type TEXT NOT NULL DEFAULT 'City'")

    # Add optional district column to buildings & building_requests
    for tbl in ("buildings", "building_requests"):
        exists = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
        ).fetchone()
        if exists:
            cols = {r[1] for r in cur.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if "district" not in cols:
                cur.execute(f"ALTER TABLE {tbl} ADD COLUMN district TEXT NOT NULL DEFAULT ''")

    # Create persistent geo_cache table for external OSM Nominatim / Overpass responses
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS geo_cache (
            cache_key TEXT PRIMARY KEY,
            query_type TEXT NOT NULL,
            response_json TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'OpenStreetMap',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at TEXT NOT NULL
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_geo_cache_expires ON geo_cache(expires_at)")
    conn.commit()


def _seed_global_reference_data(conn: sqlite3.Connection) -> None:
    """Idempotently seed dynamic countries, Indian states/UTs, global cities, and building categories."""
    cur = conn.cursor()

    countries = [
        ("India", "IN"),
        ("United States", "US"),
        ("United Kingdom", "GB"),
        ("Singapore", "SG"),
        ("United Arab Emirates", "AE"),
        ("Australia", "AU"),
        ("Canada", "CA"),
        ("Germany", "DE"),
        ("France", "FR"),
        ("Japan", "JP"),
        ("Malaysia", "MY"),
        ("Qatar", "QA"),
        ("Saudi Arabia", "SA"),
        ("Netherlands", "NL"),
        ("Switzerland", "CH"),
        ("South Korea", "KR"),
        ("New Zealand", "NZ"),
        ("Ireland", "IE"),
        ("Italy", "IT"),
        ("Spain", "ES"),
        ("South Africa", "ZA"),
    ]
    for name, iso in countries:
        cur.execute(
            "INSERT OR IGNORE INTO countries (name, iso_code) VALUES (?, ?)",
            (name, iso),
        )

    country_ids = {
        r["name"]: r["id"]
        for r in cur.execute("SELECT id, name FROM countries").fetchall()
    }

    india_id = country_ids.get("India")
    if india_id:
        indian_states = [
            "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
            "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand",
            "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur",
            "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab",
            "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
            "Uttar Pradesh", "Uttarakhand", "West Bengal",
        ]
        indian_uts = [
            "Andaman and Nicobar Islands", "Chandigarh",
            "Dadra and Nagar Haveli and Daman and Diu", "Delhi (NCT)",
            "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry",
        ]
        for st in indian_states:
            cur.execute(
                "INSERT OR IGNORE INTO states (country_id, name, region_type) VALUES (?, ?, 'State')",
                (india_id, st),
            )
        for ut in indian_uts:
            cur.execute(
                "INSERT OR IGNORE INTO states (country_id, name, region_type) VALUES (?, ?, 'Union Territory')",
                (india_id, ut),
            )

    intl_regions = [
        ("United States", "New York", "State"),
        ("United States", "California", "State"),
        ("United States", "Illinois", "State"),
        ("United States", "Texas", "State"),
        ("United States", "Massachusetts", "State"),
        ("United Kingdom", "England", "Region"),
        ("United Kingdom", "Scotland", "Region"),
        ("United Kingdom", "Wales", "Region"),
        ("Singapore", "Central Singapore", "Region"),
        ("United Arab Emirates", "Dubai", "Emirate"),
        ("United Arab Emirates", "Abu Dhabi", "Emirate"),
        ("Australia", "New South Wales", "State"),
        ("Australia", "Victoria", "State"),
        ("Canada", "Ontario", "Province"),
        ("Canada", "British Columbia", "Province"),
        ("Germany", "Berlin", "State"),
        ("France", "Île-de-France", "Region"),
        ("Japan", "Tokyo", "Prefecture"),
        ("Malaysia", "Kuala Lumpur", "Federal Territory"),
        ("Qatar", "Doha", "Municipality"),
        ("Saudi Arabia", "Riyadh", "Province"),
    ]
    for cname, sname, rtype in intl_regions:
        cid = country_ids.get(cname)
        if cid:
            cur.execute(
                "INSERT OR IGNORE INTO states (country_id, name, region_type) VALUES (?, ?, ?)",
                (cid, sname, rtype),
            )

    state_lookup = {}
    for r in cur.execute("SELECT id, country_id, name FROM states").fetchall():
        state_lookup[(r["country_id"], r["name"])] = r["id"]

    # Seed broad Indian & international city examples (never restrictive — admins can add unlimited more)
    seed_cities = [
        ("India", "Telangana", "Hyderabad", 17.3850, 78.4867),
        ("India", "Telangana", "Warangal", 17.9689, 79.5941),
        ("India", "Andhra Pradesh", "Vijayawada", 16.5062, 80.6480),
        ("India", "Andhra Pradesh", "Visakhapatnam", 17.6868, 83.2185),
        ("India", "Andhra Pradesh", "Tirupati", 13.6288, 79.4192),
        ("India", "Andhra Pradesh", "Guntur", 16.3067, 80.4365),
        ("India", "Tamil Nadu", "Chennai", 13.0827, 80.2707),
        ("India", "Tamil Nadu", "Madurai", 9.9252, 78.1198),
        ("India", "Tamil Nadu", "Coimbatore", 11.0168, 76.9558),
        ("India", "Tamil Nadu", "Tiruchirappalli", 10.7905, 78.7047),
        ("India", "Karnataka", "Bengaluru", 12.9716, 77.5946),
        ("India", "Karnataka", "Mysuru", 12.2958, 76.6394),
        ("India", "Karnataka", "Mangaluru", 12.9141, 74.8560),
        ("India", "Maharashtra", "Mumbai", 19.0760, 72.8777),
        ("India", "Maharashtra", "Pune", 18.5204, 73.8567),
        ("India", "Maharashtra", "Nagpur", 21.1458, 79.0882),
        ("India", "Delhi (NCT)", "Delhi", 28.6139, 77.2090),
        ("India", "Delhi (NCT)", "New Delhi", 28.6139, 77.2090),
        ("India", "Uttar Pradesh", "Noida", 28.5355, 77.3910),
        ("India", "Uttar Pradesh", "Lucknow", 26.8467, 80.9462),
        ("India", "Haryana", "Gurugram", 28.4595, 77.0266),
        ("India", "West Bengal", "Kolkata", 22.5726, 88.3639),
        ("India", "Gujarat", "Ahmedabad", 23.0225, 72.5714),
        ("India", "Gujarat", "Surat", 21.1702, 72.8311),
        ("India", "Rajasthan", "Jaipur", 26.9124, 75.7873),
        ("India", "Kerala", "Kochi", 9.9312, 76.2673),
        ("India", "Kerala", "Thiruvananthapuram", 8.5241, 76.9366),
        ("India", "Madhya Pradesh", "Indore", 22.7196, 75.8577),
        ("India", "Madhya Pradesh", "Bhopal", 23.2599, 77.4126),
        ("India", "Chandigarh", "Chandigarh", 30.7333, 76.7794),
        ("India", "Odisha", "Bhubaneswar", 20.2961, 85.8245),
        ("India", "Bihar", "Patna", 25.5941, 85.1376),
        ("India", "Assam", "Guwahati", 26.1445, 91.7362),
        ("India", "Goa", "Panaji", 15.4909, 73.8278),
        ("United States", "New York", "New York", 40.7128, -74.0060),
        ("United States", "California", "San Francisco", 37.7749, -122.4194),
        ("United States", "California", "Los Angeles", 34.0522, -118.2437),
        ("United States", "Illinois", "Chicago", 41.8781, -87.6298),
        ("United States", "Massachusetts", "Boston", 42.3601, -71.0589),
        ("United Kingdom", "England", "London", 51.5074, -0.1278),
        ("United Kingdom", "England", "Manchester", 53.4808, -2.2426),
        ("United Kingdom", "Scotland", "Edinburgh", 55.9533, -3.1883),
        ("Singapore", "Central Singapore", "Singapore", 1.3521, 103.8198),
        ("United Arab Emirates", "Dubai", "Dubai", 25.2048, 55.2708),
        ("United Arab Emirates", "Abu Dhabi", "Abu Dhabi", 24.4539, 54.3773),
        ("Australia", "New South Wales", "Sydney", -33.8688, 151.2093),
        ("Australia", "Victoria", "Melbourne", -37.8136, 144.9631),
        ("Canada", "Ontario", "Toronto", 43.6532, -79.3832),
        ("Canada", "British Columbia", "Vancouver", 49.2827, -123.1207),
        ("Germany", "Berlin", "Berlin", 52.5200, 13.4050),
        ("France", "Île-de-France", "Paris", 48.8566, 2.3522),
        ("Japan", "Tokyo", "Tokyo", 35.6762, 139.6503),
        ("Malaysia", "Kuala Lumpur", "Kuala Lumpur", 3.1390, 101.6869),
        ("Qatar", "Doha", "Doha", 25.2854, 51.5310),
        ("Saudi Arabia", "Riyadh", "Riyadh", 24.7136, 46.6753),
    ]
    for cname, sname, city_name, lat, lon in seed_cities:
        cid = country_ids.get(cname)
        if not cid:
            continue
        sid = state_lookup.get((cid, sname))
        existing = cur.execute(
            "SELECT id FROM cities WHERE country_id = ? AND LOWER(name) = LOWER(?) AND (state_id IS ? OR state_id = ?)",
            (cid, city_name, sid, sid),
        ).fetchone()
        if not existing:
            cur.execute(
                "INSERT OR IGNORE INTO cities (country_id, state_id, name, latitude, longitude) VALUES (?, ?, ?, ?, ?)",
                (cid, sid, city_name, lat, lon),
            )

    # Seed all 20 requested universal building categories
    categories = [
        ("Colleges and Universities", "Higher education campuses, academic blocks, and faculties"),
        ("Schools", "Primary, secondary, and high school buildings"),
        ("Hospitals and Clinics", "Hospitals, diagnostic centers, and outpatient clinics"),
        ("Shopping Malls", "Retail centers, arcades, and multi-floor malls"),
        ("Airports", "Terminals, gates, lounges, and arrival/departure halls"),
        ("Railway Stations", "Train stations, platforms, concourses, and ticket halls"),
        ("Bus Terminals", "Intercity and municipal bus stands and terminals"),
        ("Government Offices", "Public service departments, courthouses, and civic offices"),
        ("Private Offices", "Corporate towers, tech parks, and co-working offices"),
        ("Banks", "Bank branches, headquarters, and customer service centers"),
        ("Hotels", "Hotels, resorts, and hospitality venues"),
        ("Libraries", "Public, academic, and research library buildings"),
        ("Museums", "Museums, galleries, and exhibition buildings"),
        ("Convention Centres", "Auditoriums, trade halls, and conference venues"),
        ("Industrial Buildings", "Factories, warehouses, and industrial campuses"),
        ("Apartment Complexes", "Multi-block residential apartment communities"),
        ("Residential Buildings", "Housing societies, hostels, and residential towers"),
        ("Stadiums", "Sports arenas, stadiums, and indoor complexes"),
        ("Entertainment Centres", "Cinemas, theaters, gaming zones, and recreation centers"),
        ("Pharmacies", "Pharmacies, medical stores, and chemists"),
        ("ATMs", "Automated teller machines and cash kiosks"),
        ("Banks and ATMs", "Banks, ATM kiosks, and financial branches"),
        ("Restaurants", "Restaurants, cafes, and dining establishments"),
        ("Religious Buildings", "Temples, churches, mosques, and places of worship"),
        ("Public Buildings", "Community halls, post offices, police stations, and civic buildings"),
        ("Other", "Other or custom building type"),
    ]
    for cname, desc in categories:
        cur.execute(
            "INSERT OR IGNORE INTO building_categories (name, is_custom, description) VALUES (?, 0, ?)",
            (cname, desc),
        )
    conn.commit()


def ensure_location_and_category_registered(
    conn: sqlite3.Connection,
    country_name: str = "",
    state_name: str = "",
    city_name: str = "",
    category_name: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
) -> None:
    """Auto-register any new country/state/city/custom category entered by an admin so it appears globally."""
    cur = conn.cursor()
    country_name = (country_name or "").strip()
    state_name = (state_name or "").strip()
    city_name = (city_name or "").strip()
    category_name = (category_name or "").strip()

    country_id = None
    if country_name:
        cur.execute("INSERT OR IGNORE INTO countries (name) VALUES (?)", (country_name,))
        row = cur.execute("SELECT id FROM countries WHERE LOWER(name) = LOWER(?)", (country_name,)).fetchone()
        country_id = row["id"] if row else None

    state_id = None
    if country_id and state_name:
        cur.execute(
            "INSERT OR IGNORE INTO states (country_id, name, region_type) VALUES (?, ?, 'Region')",
            (country_id, state_name),
        )
        row = cur.execute(
            "SELECT id FROM states WHERE country_id = ? AND LOWER(name) = LOWER(?)",
            (country_id, state_name),
        ).fetchone()
        state_id = row["id"] if row else None

    if country_id and city_name:
        existing = cur.execute(
            "SELECT id FROM cities WHERE country_id = ? AND LOWER(name) = LOWER(?) AND (state_id IS ? OR state_id = ?)",
            (country_id, city_name, state_id, state_id),
        ).fetchone()
        if not existing:
            cur.execute(
                "INSERT INTO cities (country_id, state_id, name, latitude, longitude) VALUES (?, ?, ?, ?, ?)",
                (country_id, state_id, city_name, latitude, longitude),
            )

    if category_name:
        cur.execute(
            "INSERT OR IGNORE INTO building_categories (name, is_custom, description) VALUES (?, 1, 'Custom category')",
            (category_name,),
        )
    conn.commit()


def _backfill_demo_building_locations(conn: sqlite3.Connection) -> None:
    """Populate city/state/country/organization and align demo building categories cleanly."""
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE buildings
        SET organization = CASE WHEN organization = '' THEN 'CognitivePath Demo Campus' ELSE organization END,
            city = CASE WHEN city = '' THEN 'Hyderabad' ELSE city END,
            state = CASE WHEN state = '' THEN 'Telangana' ELSE state END,
            country = CASE WHEN country = '' THEN 'India' ELSE country END,
            category = CASE WHEN category = 'College' THEN 'Colleges and Universities' ELSE category END,
            accessibility_notes = CASE WHEN accessibility_notes = '' THEN 'Step-free entrance ramp, Braille-equipped accessible lift across all 3 floors, accessible restrooms.' ELSE accessibility_notes END
        WHERE code = 'ACAD-DEMO'
        """
    )
    cur.execute(
        """
        UPDATE buildings
        SET organization = CASE WHEN organization = '' THEN 'CognitivePath Demo Healthcare' ELSE organization END,
            city = CASE WHEN city = '' THEN 'Hyderabad' ELSE city END,
            state = CASE WHEN state = '' THEN 'Telangana' ELSE state END,
            country = CASE WHEN country = '' THEN 'India' ELSE country END,
            category = CASE WHEN category = 'Hospital' THEN 'Hospitals and Clinics' ELSE category END,
            accessibility_notes = CASE WHEN accessibility_notes = '' THEN 'Automatic sliding entrance doors, wide stretcher-accessible patient lift between Ground and First Floor.' ELSE accessibility_notes END
        WHERE code = 'MED-DEMO'
        """
    )
    conn.commit()


def _ensure_demo_qr_landmarks(conn: sqlite3.Connection) -> None:
    """Idempotently register required sample QR landmarks against existing SQLite records."""
    cur = conn.cursor()
    target_qr = "COGNITIVEPATH|DEMO|BUILDING_A|GROUND_FLOOR|LIBRARY_ENTRANCE"
    exists = cur.execute(
        "SELECT id FROM landmarks WHERE qr_code_value = ?",
        (target_qr,),
    ).fetchone()
    if exists:
        return

    building = cur.execute(
        "SELECT id FROM buildings WHERE code = ? OR name = ?",
        ("ACAD-DEMO", "Academic Block A (Demo)"),
    ).fetchone()
    if not building:
        return
    building_id = building["id"]

    floor = cur.execute(
        "SELECT id FROM floors WHERE building_id = ? AND floor_number = 0",
        (building_id,),
    ).fetchone()
    if not floor:
        return
    floor_id = floor["id"]

    node = cur.execute(
        """
        SELECT id, svg_x, svg_y FROM navigation_nodes
        WHERE floor_id = ? AND label LIKE '%Library%'
        ORDER BY id ASC LIMIT 1
        """,
        (floor_id,),
    ).fetchone()
    node_id = node["id"] if node else None
    svg_x = node["svg_x"] if node else 420.0
    svg_y = node["svg_y"] if node else 220.0

    cur.execute(
        """
        INSERT INTO landmarks (
            building_id, floor_id, node_id, name, sign_text, landmark_type,
            qr_code_value, svg_x, svg_y, description, confidence_threshold
        ) VALUES (?, ?, ?, ?, ?, 'qr', ?, ?, ?, ?, 0.65)
        """,
        (
            building_id,
            floor_id,
            node_id,
            "Library Entrance",
            "LIBRARY ENTRANCE",
            target_qr,
            svg_x,
            svg_y,
            "Sample demonstration QR marker registered at the Ground Floor Library Entrance of Academic Block A (Demo).",
        ),
    )
    conn.commit()


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    # Seed admin settings
    default_settings = [
        ("walking_speed_mps", "1.2", "Average walking speed in meters/second for route ETA"),
        ("accessible_speed_mps", "0.9", "Accessible route walking speed in meters/second"),
        ("landmark_confidence_threshold", "0.65", "Minimum confidence score to auto-confirm indoor landmark"),
        ("cv_model_path", "", "Optional path to a trained ONNX/YOLO landmark object-detection model"),
        ("tesseract_cmd", "", "Optional path to Tesseract OCR executable if not on system PATH"),
        ("demo_mode_banner", "1", "Display notice indicating demonstration campus map data is active"),
        ("default_accessible_routing", "0", "Prefer step-free accessible routes by default"),
    ]
    for key, val, desc in default_settings:
        cur.execute(
            "INSERT OR IGNORE INTO admin_settings (key, value, description) VALUES (?, ?, ?)",
            (key, val, desc),
        )

    # Seed demo accounts only if users table is empty
    user_count = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if user_count == 0:
        cur.execute(
            """
            INSERT INTO users (full_name, email, password_hash, role, preferred_accessible_route, voice_enabled)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "Campus Administrator",
                "admin@cognitivepath.demo",
                generate_password_hash("Admin@12345"),
                "admin",
                0,
                1,
            ),
        )
        cur.execute(
            """
            INSERT INTO users (full_name, email, password_hash, role, preferred_accessible_route, voice_enabled)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "Demo Student User",
                "student@cognitivepath.demo",
                generate_password_hash("Student@12345"),
                "user",
                0,
                1,
            ),
        )

    # Seed demo buildings only if buildings table is empty
    bldg_count = cur.execute("SELECT COUNT(*) FROM buildings").fetchone()[0]
    if bldg_count > 0:
        conn.commit()
        return

    # ------------------------------------------------------------------
    # Building 1: Demonstration Academic Block (3 Floors)
    # ------------------------------------------------------------------
    cur.execute(
        """
        INSERT INTO buildings (name, code, address, category, description, latitude, longitude, outdoor_radius_m, is_demo)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (
            "Academic Block A (Demo)",
            "ACAD-DEMO",
            "Demonstration Campus – Replace with actual building address in Admin",
            "College",
            "Clearly labelled 3-floor demonstration academic building showcasing accessible indoor maps, lifts, stairs, QR/sign landmarks, and multi-floor Dijkstra routing.",
            17.3850,
            78.4867,
            250.0,
        ),
    )
    b1_id = cur.lastrowid

    def add_floor(bldg_id, num, label):
        cur.execute(
            """
            INSERT INTO floors (building_id, floor_number, label, map_width, map_height, scale_meters_per_unit, calibration_json)
            VALUES (?, ?, ?, 1000, 620, 0.08, ?)
            """,
            (bldg_id, num, label, json.dumps({"origin_x": 0, "origin_y": 0, "calibrated": False, "note": "Demonstration grid"})),
        )
        return cur.lastrowid

    def add_node(floor_id, label, node_type, x, y, accessible=1):
        cur.execute(
            """
            INSERT INTO navigation_nodes (floor_id, label, node_type, svg_x, svg_y, accessible)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (floor_id, label, node_type, x, y, accessible),
        )
        return cur.lastrowid

    def add_edge(n1, n2, dist, edge_type="corridor", accessible=1, blocked=0, reason="", bidir=1):
        cur.execute(
            """
            INSERT INTO navigation_edges (from_node_id, to_node_id, distance_m, edge_type, is_accessible, is_blocked, block_reason, bidirectional)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (n1, n2, dist, edge_type, accessible, blocked, reason, bidir),
        )

    def add_room(bldg_id, floor_id, node_id, name, code, rtype, desc, x, y, w, h, accessible=1, keywords=""):
        cur.execute(
            """
            INSERT INTO rooms (building_id, floor_id, node_id, name, code, room_type, description, svg_x, svg_y, width, height, is_accessible, keywords)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bldg_id, floor_id, node_id, name, code, rtype, desc, x, y, w, h, accessible, keywords),
        )
        return cur.lastrowid

    def add_landmark(bldg_id, floor_id, node_id, name, sign_text, ltype, qr, x, y, desc, thresh=0.65):
        cur.execute(
            """
            INSERT INTO landmarks (building_id, floor_id, node_id, name, sign_text, landmark_type, qr_code_value, svg_x, svg_y, description, confidence_threshold)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (bldg_id, floor_id, node_id, name, sign_text, ltype, qr, x, y, desc, thresh),
        )
        return cur.lastrowid

    # --- Floors for Building 1 ---
    f0 = add_floor(b1_id, 0, "Ground Floor")
    f1 = add_floor(b1_id, 1, "First Floor")
    f2 = add_floor(b1_id, 2, "Second Floor")

    # ==================== GROUND FLOOR (f0) ====================
    f0_ent = add_node(f0, "Main Entrance", "entrance", 500, 535, 1)
    f0_lob_s = add_node(f0, "South Atrium", "junction", 500, 395, 1)
    f0_c_w = add_node(f0, "West Corridor Junction", "junction", 200, 310, 1)
    f0_c_midw = add_node(f0, "Central West Corridor", "corridor", 350, 310, 1)
    f0_c_ctr = add_node(f0, "Central Lobby", "junction", 500, 310, 1)
    f0_c_mide = add_node(f0, "Central East Corridor", "corridor", 650, 310, 1)
    f0_c_e = add_node(f0, "East Corridor Junction", "junction", 800, 310, 1)
    f0_c_lift = add_node(f0, "Lift Vestibule (G)", "corridor", 890, 310, 1)

    # Alternate south gallery corridor for rerouting
    f0_gal_w = add_node(f0, "Reception Foyer", "junction", 200, 395, 1)
    f0_gal_mid = add_node(f0, "South Gallery Path", "corridor", 350, 395, 1)
    f0_gal_e = add_node(f0, "East Gallery Path", "corridor", 730, 395, 1)

    # Room door nodes
    f0_admin = add_node(f0, "Administrative Office", "room", 170, 220, 1)
    f0_lib = add_node(f0, "Central Library", "room", 420, 220, 1)
    f0_wc = add_node(f0, "Accessible Restroom (G)", "room", 620, 220, 1)
    f0_stair = add_node(f0, "Main Staircase (G)", "stairs", 765, 220, 0)
    f0_lift = add_node(f0, "Accessible Lift (G)", "lift", 890, 220, 1)
    f0_rec = add_node(f0, "Reception & Help Desk", "landmark", 160, 445, 1)
    f0_sem = add_node(f0, "Seminar Hall", "room", 730, 445, 1)
    f0_exit = add_node(f0, "East Accessible Exit", "exit", 890, 445, 1)

    # Edges on Ground Floor
    add_edge(f0_ent, f0_lob_s, 11.2, "entrance", 1)
    add_edge(f0_lob_s, f0_c_ctr, 6.8, "corridor", 1)
    add_edge(f0_c_w, f0_c_midw, 12.0, "corridor", 1)
    add_edge(f0_c_midw, f0_c_ctr, 12.0, "corridor", 1)
    add_edge(f0_c_ctr, f0_c_mide, 12.0, "corridor", 1)
    add_edge(f0_c_mide, f0_c_e, 12.0, "corridor", 1)
    add_edge(f0_c_e, f0_c_lift, 7.2, "corridor", 1)

    # Alternate south gallery edges
    add_edge(f0_c_w, f0_gal_w, 6.8, "corridor", 1)
    add_edge(f0_gal_w, f0_gal_mid, 12.0, "corridor", 1)
    add_edge(f0_gal_mid, f0_lob_s, 12.0, "corridor", 1)
    add_edge(f0_lob_s, f0_gal_e, 18.4, "corridor", 1)
    add_edge(f0_gal_e, f0_c_e, 8.8, "corridor", 1)

    # Room connections
    add_edge(f0_admin, f0_c_w, 7.6, "corridor", 1)
    add_edge(f0_lib, f0_c_midw, 9.2, "corridor", 1)
    add_edge(f0_lib, f0_c_ctr, 9.6, "corridor", 1)
    add_edge(f0_wc, f0_c_mide, 7.6, "corridor", 1)
    add_edge(f0_stair, f0_c_e, 7.7, "corridor", 1)
    add_edge(f0_lift, f0_c_lift, 7.2, "corridor", 1)
    add_edge(f0_rec, f0_gal_w, 5.2, "corridor", 1)
    add_edge(f0_sem, f0_gal_e, 4.0, "corridor", 1)
    add_edge(f0_exit, f0_c_lift, 10.8, "entrance", 1)

    # Rooms on Ground Floor
    r_admin = add_room(b1_id, f0, f0_admin, "Administrative Office", "G-01", "office", "Admissions, certificates, and student records.", 65, 65, 200, 145, 1, "admin office records admissions fees")
    r_lib = add_room(b1_id, f0, f0_lib, "Central Library", "G-02", "library", "Quiet reading hall, book lending, and digital archives.", 285, 65, 260, 145, 1, "library books reading study")
    add_room(b1_id, f0, f0_wc, "Accessible Restroom", "G-WC", "restroom", "Wheelchair-accessible restroom with grab rails.", 565, 65, 125, 145, 1, "restroom toilet washroom accessible wc")
    add_room(b1_id, f0, f0_stair, "Main Staircase A", "ST-G", "stairs", "Stairs connecting Ground, First, and Second Floors.", 710, 65, 110, 145, 0, "stairs staircase steps")
    add_room(b1_id, f0, f0_lift, "Accessible Lift", "LF-G", "lift", "Step-free elevator with Braille buttons and audio floor announcements.", 840, 65, 100, 145, 1, "lift elevator accessible step-free")
    r_rec = add_room(b1_id, f0, f0_rec, "Reception & Help Desk", "G-REC", "reception", "Main inquiry desk and indoor navigation marker station.", 65, 420, 235, 135, 1, "reception help desk info inquiry")
    add_room(b1_id, f0, f0_ent, "Main Entrance", "G-ENT", "entrance", "Primary campus entrance with accessible entry ramp.", 400, 460, 200, 105, 1, "main entrance gate ramp entry")
    add_room(b1_id, f0, f0_sem, "Seminar Hall", "G-03", "auditorium", "Accessible seminar room with assistive listening loop.", 645, 420, 180, 135, 1, "seminar hall auditorium events")
    add_room(b1_id, f0, f0_exit, "East Exit", "G-EXT", "exit", "Step-free east exit to parking courtyard.", 845, 420, 95, 135, 1, "exit emergency courtyard")

    # Landmarks on Ground Floor
    add_landmark(b1_id, f0, f0_rec, "Reception Sign", "RECEPTION", "reception", "CP:ACAD:F0:RECEPTION", 160, 445, "Blue & ivory sign above the Ground Floor Help Desk.")
    add_landmark(b1_id, f0, f0_lib, "Library Entrance Sign", "CENTRAL LIBRARY", "library", "CP:ACAD:F0:LIBRARY", 420, 220, "Mounted overhead sign at the Central Library glass doors.")
    add_landmark(b1_id, f0, f0_stair, "Ground Staircase Sign", "STAIRCASE A", "stairs", "CP:ACAD:F0:STAIRS", 765, 220, "Tactile staircase sign beside Ground Floor stairs.")
    add_landmark(b1_id, f0, f0_lift, "Ground Lift Marker", "ACCESSIBLE LIFT", "lift", "CP:ACAD:F0:LIFT", 890, 220, "Lift call-panel QR marker for step-free navigation.")
    add_landmark(b1_id, f0, f0_exit, "East Exit Sign", "EXIT", "exit", "CP:ACAD:F0:EXIT", 890, 445, "Illuminated green exit sign at east courtyard doors.")
    add_landmark(b1_id, f0, f0_ent, "Main Entrance Marker", "MAIN ENTRANCE", "entrance", "CP:ACAD:F0:ENTRANCE", 500, 535, "Welcome kiosk QR marker inside the main doors.")

    # ==================== FIRST FLOOR (f1) ====================
    f1_c_w = add_node(f1, "West Corridor (F1)", "junction", 200, 310, 1)
    f1_c_midw = add_node(f1, "Central West Corridor (F1)", "corridor", 350, 310, 1)
    f1_c_ctr = add_node(f1, "Central Landing (F1)", "junction", 500, 310, 1)
    f1_c_mide = add_node(f1, "Central East Corridor (F1)", "corridor", 650, 310, 1)
    f1_c_e = add_node(f1, "East Corridor (F1)", "junction", 800, 310, 1)
    f1_c_lift = add_node(f1, "Lift Vestibule (F1)", "corridor", 890, 310, 1)

    f1_cse = add_node(f1, "Computer Science Dept", "room", 170, 220, 1)
    f1_ai = add_node(f1, "AI & Robotics Lab", "room", 420, 220, 1)
    f1_wc = add_node(f1, "Restroom (F1)", "room", 620, 220, 1)
    f1_stair = add_node(f1, "Main Staircase (F1)", "stairs", 765, 220, 0)
    f1_lift = add_node(f1, "Accessible Lift (F1)", "lift", 890, 220, 1)
    f1_elec = add_node(f1, "Electronics Lab", "room", 200, 415, 1)
    f1_study = add_node(f1, "Quiet Study Lounge", "room", 500, 415, 1)
    f1_fac = add_node(f1, "Faculty Lounge", "room", 780, 415, 1)

    add_edge(f1_c_w, f1_c_midw, 12.0, "corridor", 1)
    add_edge(f1_c_midw, f1_c_ctr, 12.0, "corridor", 1)
    add_edge(f1_c_ctr, f1_c_mide, 12.0, "corridor", 1)
    add_edge(f1_c_mide, f1_c_e, 12.0, "corridor", 1)
    add_edge(f1_c_e, f1_c_lift, 7.2, "corridor", 1)

    add_edge(f1_cse, f1_c_w, 7.6, "corridor", 1)
    add_edge(f1_ai, f1_c_midw, 9.2, "corridor", 1)
    add_edge(f1_wc, f1_c_mide, 7.6, "corridor", 1)
    add_edge(f1_stair, f1_c_e, 7.7, "corridor", 1)
    add_edge(f1_lift, f1_c_lift, 7.2, "corridor", 1)
    add_edge(f1_elec, f1_c_w, 8.4, "corridor", 1)
    add_edge(f1_study, f1_c_ctr, 8.4, "corridor", 1)
    add_edge(f1_fac, f1_c_e, 8.6, "corridor", 1)

    # Alternate south link on F1
    add_edge(f1_elec, f1_study, 24.0, "corridor", 1)

    r_cse = add_room(b1_id, f1, f1_cse, "Computer Science Department", "1-01", "department", "Department office, HOD cabin, and student advising desk.", 65, 65, 210, 145, 1, "computer science cse department hod")
    r_ai = add_room(b1_id, f1, f1_ai, "AI & Robotics Laboratory", "1-02", "lab", "Computer vision, robotics, and machine learning lab.", 295, 65, 250, 145, 1, "ai robotics lab laboratory computer vision")
    add_room(b1_id, f1, f1_wc, "Accessible Restroom", "1-WC", "restroom", "First floor accessible restroom.", 565, 65, 125, 145, 1, "restroom washroom toilet")
    add_room(b1_id, f1, f1_stair, "Main Staircase A", "ST-1", "stairs", "Staircase to Ground and Second Floors.", 710, 65, 110, 145, 0, "stairs staircase")
    add_room(b1_id, f1, f1_lift, "Accessible Lift", "LF-1", "lift", "Step-free elevator to Ground and Second Floors.", 840, 65, 100, 145, 1, "lift elevator")
    add_room(b1_id, f1, f1_elec, "Electronics Lab", "1-03", "lab", "Embedded systems and hardware prototyping lab.", 65, 420, 260, 135, 1, "electronics lab hardware embedded")
    add_room(b1_id, f1, f1_study, "Quiet Study Lounge", "1-04", "facility", "Sensory-friendly calm seating area for focused study.", 355, 420, 290, 135, 1, "quiet study lounge calm sensory friendly")
    add_room(b1_id, f1, f1_fac, "Faculty Lounge", "1-05", "office", "Staff meeting and consultation rooms.", 675, 420, 265, 135, 1, "faculty lounge staff professors")

    add_landmark(b1_id, f1, f1_cse, "CS Department Sign", "COMPUTER SCIENCE DEPARTMENT", "department", "CP:ACAD:F1:CSE", 170, 220, "Department nameplate beside Room 1-01.")
    add_landmark(b1_id, f1, f1_ai, "AI Lab Sign", "AI AND ROBOTICS LAB", "lab", "CP:ACAD:F1:AILAB", 420, 220, "Glass door signage outside the AI & Robotics Lab.")
    add_landmark(b1_id, f1, f1_stair, "First Floor Staircase Sign", "STAIRCASE A", "stairs", "CP:ACAD:F1:STAIRS", 765, 220, "Stairwell landing marker on First Floor.")
    add_landmark(b1_id, f1, f1_lift, "First Floor Lift Marker", "ACCESSIBLE LIFT", "lift", "CP:ACAD:F1:LIFT", 890, 220, "Lift QR marker on First Floor.")

    # ==================== SECOND FLOOR (f2) ====================
    f2_c_w = add_node(f2, "West Corridor (F2)", "junction", 200, 310, 1)
    f2_c_ctr = add_node(f2, "Central Corridor (F2)", "junction", 500, 310, 1)
    f2_c_e = add_node(f2, "East Corridor (F2)", "junction", 800, 310, 1)
    f2_c_lift = add_node(f2, "Lift Vestibule (F2)", "corridor", 890, 310, 1)

    f2_aud = add_node(f2, "Main Auditorium", "room", 220, 220, 1)
    f2_innov = add_node(f2, "Innovation Hub", "room", 520, 220, 1)
    f2_stair = add_node(f2, "Main Staircase (F2)", "stairs", 765, 220, 0)
    f2_lift = add_node(f2, "Accessible Lift (F2)", "lift", 890, 220, 1)
    f2_sem2 = add_node(f2, "Lecture Hall 201", "room", 240, 415, 1)
    f2_roof = add_node(f2, "Skyline Terrace & Rest Area", "room", 650, 415, 1)

    add_edge(f2_c_w, f2_c_ctr, 24.0, "corridor", 1)
    add_edge(f2_c_ctr, f2_c_e, 24.0, "corridor", 1)
    add_edge(f2_c_e, f2_c_lift, 7.2, "corridor", 1)
    add_edge(f2_aud, f2_c_w, 7.4, "corridor", 1)
    add_edge(f2_innov, f2_c_ctr, 7.4, "corridor", 1)
    add_edge(f2_stair, f2_c_e, 7.7, "corridor", 1)
    add_edge(f2_lift, f2_c_lift, 7.2, "corridor", 1)
    add_edge(f2_sem2, f2_c_w, 9.0, "corridor", 1)
    add_edge(f2_roof, f2_c_ctr, 14.5, "corridor", 1)
    add_edge(f2_roof, f2_c_e, 14.5, "corridor", 1)

    r_aud = add_room(b1_id, f2, f2_aud, "Main Auditorium", "2-01", "auditorium", "400-seat accessible auditorium with front wheelchair bays.", 65, 65, 310, 145, 1, "auditorium main hall stage events")
    add_room(b1_id, f2, f2_innov, "Innovation & CSP Hub", "2-02", "lab", "Community service project workspace and collaboration studio.", 395, 65, 290, 145, 1, "innovation hub csp project lab studio")
    add_room(b1_id, f2, f2_stair, "Main Staircase A", "ST-2", "stairs", "Staircase to First and Ground Floors.", 710, 65, 110, 145, 0, "stairs staircase")
    add_room(b1_id, f2, f2_lift, "Accessible Lift", "LF-2", "lift", "Step-free elevator to First and Ground Floors.", 840, 65, 100, 145, 1, "lift elevator")
    add_room(b1_id, f2, f2_sem2, "Lecture Hall 201", "2-03", "room", "Tiered accessible classroom with hearing loop.", 65, 420, 350, 135, 1, "lecture hall classroom 201")
    add_room(b1_id, f2, f2_roof, "Rest Area & Terrace", "2-04", "facility", "Bright shaded rest area with seating and water station.", 445, 420, 495, 135, 1, "rest area terrace seating water")

    add_landmark(b1_id, f2, f2_aud, "Auditorium Sign", "MAIN AUDITORIUM", "department", "CP:ACAD:F2:AUDITORIUM", 220, 220, "Large contrast sign outside the Main Auditorium doors.")
    add_landmark(b1_id, f2, f2_lift, "Second Floor Lift Marker", "ACCESSIBLE LIFT", "lift", "CP:ACAD:F2:LIFT", 890, 220, "Lift QR marker on Second Floor.")

    # ==================== MULTI-FLOOR CONNECTIONS ====================
    # Stairs (shorter distance, NOT accessible)
    add_edge(f0_stair, f1_stair, 6.0, "stairs", 0)
    add_edge(f1_stair, f2_stair, 6.0, "stairs", 0)
    # Accessible Lift (slightly longer wait/travel cost, ACCESSIBLE)
    add_edge(f0_lift, f1_lift, 9.0, "lift", 1)
    add_edge(f1_lift, f2_lift, 9.0, "lift", 1)

    # ------------------------------------------------------------------
    # Building 2: Demo Medical Pavilion (2 Floors)
    # ------------------------------------------------------------------
    cur.execute(
        """
        INSERT INTO buildings (name, code, address, category, description, latitude, longitude, outdoor_radius_m, is_demo)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (
            "Medical Pavilion (Demo)",
            "MED-DEMO",
            "Demonstration Healthcare Wing – Sample multi-building layout",
            "Hospital",
            "Two-floor demonstration clinic demonstrating accessible routes to Emergency, Pharmacy, Diagnostics, and Outpatient wards.",
            17.3920,
            78.4902,
            200.0,
        ),
    )
    b2_id = cur.lastrowid
    m0 = add_floor(b2_id, 0, "Ground Floor")
    m1 = add_floor(b2_id, 1, "First Floor")

    m0_ent = add_node(m0, "Hospital Entrance", "entrance", 500, 530, 1)
    m0_c_ctr = add_node(m0, "Central Concourse", "junction", 500, 310, 1)
    m0_c_w = add_node(m0, "West Wing Junction", "junction", 220, 310, 1)
    m0_c_e = add_node(m0, "East Wing Junction", "junction", 780, 310, 1)
    m0_pharm = add_node(m0, "Pharmacy", "room", 220, 215, 1)
    m0_emerg = add_node(m0, "Emergency Triage", "room", 500, 215, 1)
    m0_lift = add_node(m0, "Patient Lift (G)", "lift", 840, 215, 1)
    m0_stair = add_node(m0, "Staircase (G)", "stairs", 730, 215, 0)
    m0_rec = add_node(m0, "Patient Registration", "landmark", 220, 420, 1)

    add_edge(m0_ent, m0_c_ctr, 17.6, "entrance", 1)
    add_edge(m0_c_w, m0_c_ctr, 22.4, "corridor", 1)
    add_edge(m0_c_ctr, m0_c_e, 22.4, "corridor", 1)
    add_edge(m0_pharm, m0_c_w, 7.6, "corridor", 1)
    add_edge(m0_emerg, m0_c_ctr, 7.6, "corridor", 1)
    add_edge(m0_stair, m0_c_e, 8.6, "corridor", 1)
    add_edge(m0_lift, m0_c_e, 9.0, "corridor", 1)
    add_edge(m0_rec, m0_c_w, 8.8, "corridor", 1)

    add_room(b2_id, m0, m0_pharm, "Pharmacy", "M-01", "facility", "Prescription counter with priority accessible lane.", 80, 65, 270, 140, 1, "pharmacy medicine counter")
    add_room(b2_id, m0, m0_emerg, "Emergency Triage", "M-ER", "facility", "24/7 rapid triage and urgent care desk.", 375, 65, 250, 140, 1, "emergency triage urgent care")
    add_room(b2_id, m0, m0_stair, "Staircase B", "MS-0", "stairs", "Stairs to First Floor wards.", 655, 65, 120, 140, 0, "stairs")
    add_room(b2_id, m0, m0_lift, "Patient Lift", "ML-0", "lift", "Wide wheelchair & stretcher-compatible elevator.", 800, 65, 125, 140, 1, "lift elevator patient")
    add_room(b2_id, m0, m0_rec, "Patient Registration", "M-REG", "reception", "Check-in and appointment confirmation desk.", 80, 425, 270, 125, 1, "registration check-in reception")
    add_room(b2_id, m0, m0_ent, "Main Hospital Entrance", "M-ENT", "entrance", "Covered drop-off with automatic doors.", 395, 455, 210, 100, 1, "entrance drop off")

    add_landmark(b2_id, m0, m0_rec, "Hospital Reception Sign", "PATIENT REGISTRATION", "reception", "CP:MED:F0:REG", 220, 420, "Signage above patient registration desk.")
    add_landmark(b2_id, m0, m0_pharm, "Pharmacy Sign", "PHARMACY", "facility", "CP:MED:F0:PHARMACY", 220, 215, "High-contrast Pharmacy counter sign.")

    m1_c_w = add_node(m1, "West Corridor (F1)", "junction", 220, 310, 1)
    m1_c_ctr = add_node(m1, "Central Waiting (F1)", "junction", 500, 310, 1)
    m1_c_e = add_node(m1, "East Corridor (F1)", "junction", 780, 310, 1)
    m1_diag = add_node(m1, "Diagnostics & Imaging", "room", 220, 215, 1)
    m1_opd = add_node(m1, "Outpatient Clinic", "room", 500, 215, 1)
    m1_stair = add_node(m1, "Staircase (F1)", "stairs", 730, 215, 0)
    m1_lift = add_node(m1, "Patient Lift (F1)", "lift", 840, 215, 1)

    add_edge(m1_c_w, m1_c_ctr, 22.4, "corridor", 1)
    add_edge(m1_c_ctr, m1_c_e, 22.4, "corridor", 1)
    add_edge(m1_diag, m1_c_w, 7.6, "corridor", 1)
    add_edge(m1_opd, m1_c_ctr, 7.6, "corridor", 1)
    add_edge(m1_stair, m1_c_e, 8.6, "corridor", 1)
    add_edge(m1_lift, m1_c_e, 9.0, "corridor", 1)

    add_edge(m0_stair, m1_stair, 6.0, "stairs", 0)
    add_edge(m0_lift, m1_lift, 9.0, "lift", 1)

    add_room(b2_id, m1, m1_diag, "Diagnostics & Imaging", "M-101", "lab", "X-Ray, MRI, and laboratory sample collection.", 80, 65, 270, 140, 1, "diagnostics imaging xray mri lab")
    add_room(b2_id, m1, m1_opd, "Outpatient Clinic", "M-102", "department", "General physician and specialist consultation rooms.", 375, 65, 250, 140, 1, "outpatient clinic opd doctor")
    add_room(b2_id, m1, m1_stair, "Staircase B", "MS-1", "stairs", "Stairs to Ground Floor.", 655, 65, 120, 140, 0, "stairs")
    add_room(b2_id, m1, m1_lift, "Patient Lift", "ML-1", "lift", "Step-free elevator to Ground Floor.", 800, 65, 125, 140, 1, "lift elevator")

    add_landmark(b2_id, m1, m1_diag, "Diagnostics Sign", "DIAGNOSTICS", "lab", "CP:MED:F1:DIAG", 220, 215, "Imaging department entrance sign.")

    # Seed default favourites for Demo Student User
    student_row = cur.execute("SELECT id FROM users WHERE email = ?", ("student@cognitivepath.demo",)).fetchone()
    if student_row:
        student_id = student_row["id"]
        for rid in (r_lib, r_cse, r_ai, r_aud):
            cur.execute("INSERT OR IGNORE INTO user_favorites (user_id, room_id) VALUES (?, ?)", (student_id, rid))

    conn.commit()
