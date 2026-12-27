PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    preferred_accessible_route INTEGER NOT NULL DEFAULT 0,
    voice_enabled INTEGER NOT NULL DEFAULT 1,
    high_contrast INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS buildings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    organization TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT 'India',
    postal_code TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'College',
    description TEXT NOT NULL DEFAULT '',
    accessibility_notes TEXT NOT NULL DEFAULT '',
    latitude REAL,
    longitude REAL,
    outdoor_radius_m REAL NOT NULL DEFAULT 150.0,
    is_demo INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'draft', 'archived')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS floors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id INTEGER NOT NULL,
    floor_number INTEGER NOT NULL,
    label TEXT NOT NULL,
    map_image_path TEXT,
    map_width REAL NOT NULL DEFAULT 1000.0,
    map_height REAL NOT NULL DEFAULT 620.0,
    scale_meters_per_unit REAL NOT NULL DEFAULT 0.08,
    calibration_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE CASCADE,
    UNIQUE (building_id, floor_number)
);

CREATE TABLE IF NOT EXISTS navigation_nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    floor_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    node_type TEXT NOT NULL DEFAULT 'corridor'
        CHECK (node_type IN ('corridor', 'room', 'entrance', 'exit', 'stairs', 'lift', 'landmark', 'junction')),
    svg_x REAL NOT NULL,
    svg_y REAL NOT NULL,
    accessible INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (floor_id) REFERENCES floors(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rooms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id INTEGER NOT NULL,
    floor_id INTEGER NOT NULL,
    node_id INTEGER,
    name TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    room_type TEXT NOT NULL DEFAULT 'room'
        CHECK (room_type IN ('department', 'room', 'facility', 'entrance', 'exit', 'restroom', 'lab', 'office', 'auditorium', 'library', 'stairs', 'lift', 'reception')),
    description TEXT NOT NULL DEFAULT '',
    svg_x REAL NOT NULL DEFAULT 100.0,
    svg_y REAL NOT NULL DEFAULT 100.0,
    width REAL NOT NULL DEFAULT 130.0,
    height REAL NOT NULL DEFAULT 90.0,
    is_accessible INTEGER NOT NULL DEFAULT 1,
    keywords TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE CASCADE,
    FOREIGN KEY (floor_id) REFERENCES floors(id) ON DELETE CASCADE,
    FOREIGN KEY (node_id) REFERENCES navigation_nodes(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS landmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    building_id INTEGER NOT NULL,
    floor_id INTEGER NOT NULL,
    node_id INTEGER,
    name TEXT NOT NULL,
    sign_text TEXT NOT NULL DEFAULT '',
    landmark_type TEXT NOT NULL DEFAULT 'sign'
        CHECK (landmark_type IN ('sign', 'qr', 'entrance', 'stairs', 'lift', 'department', 'facility', 'exit', 'reception', 'lab', 'library')),
    qr_code_value TEXT,
    reference_image_path TEXT,
    svg_x REAL NOT NULL DEFAULT 100.0,
    svg_y REAL NOT NULL DEFAULT 100.0,
    description TEXT NOT NULL DEFAULT '',
    confidence_threshold REAL NOT NULL DEFAULT 0.65,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE CASCADE,
    FOREIGN KEY (floor_id) REFERENCES floors(id) ON DELETE CASCADE,
    FOREIGN KEY (node_id) REFERENCES navigation_nodes(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS navigation_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_node_id INTEGER NOT NULL,
    to_node_id INTEGER NOT NULL,
    distance_m REAL NOT NULL CHECK (distance_m >= 0),
    edge_type TEXT NOT NULL DEFAULT 'corridor'
        CHECK (edge_type IN ('corridor', 'stairs', 'lift', 'entrance', 'ramp')),
    is_accessible INTEGER NOT NULL DEFAULT 1,
    is_blocked INTEGER NOT NULL DEFAULT 0,
    block_reason TEXT NOT NULL DEFAULT '',
    bidirectional INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (from_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (to_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE,
    CHECK (from_node_id != to_node_id)
);

CREATE TABLE IF NOT EXISTS navigation_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    building_id INTEGER NOT NULL,
    start_node_id INTEGER NOT NULL,
    end_node_id INTEGER NOT NULL,
    start_label TEXT NOT NULL,
    end_label TEXT NOT NULL,
    start_source TEXT NOT NULL DEFAULT 'Manually Selected',
    accessible_only INTEGER NOT NULL DEFAULT 0,
    total_distance_m REAL NOT NULL DEFAULT 0.0,
    estimated_time_s INTEGER NOT NULL DEFAULT 0,
    route_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'completed', 'cancelled')),
    current_node_id INTEGER,
    current_step_index INTEGER NOT NULL DEFAULT 0,
    reroute_count INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE CASCADE,
    FOREIGN KEY (start_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (end_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (current_node_id) REFERENCES navigation_nodes(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS admin_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS user_favorites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    room_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE,
    UNIQUE (user_id, room_id)
);

CREATE TABLE IF NOT EXISTS saved_routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    building_id INTEGER NOT NULL,
    start_node_id INTEGER NOT NULL,
    end_node_id INTEGER NOT NULL,
    start_label TEXT NOT NULL,
    end_label TEXT NOT NULL,
    label TEXT NOT NULL,
    accessible_only INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE CASCADE,
    FOREIGN KEY (start_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE,
    FOREIGN KEY (end_node_id) REFERENCES navigation_nodes(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS building_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    building_name TEXT NOT NULL,
    organization TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'College',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT 'India',
    address TEXT NOT NULL DEFAULT '',
    contact_name TEXT NOT NULL,
    contact_email TEXT NOT NULL,
    floors_estimate INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'reviewed', 'approved', 'declined')),
    requested_by_user_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (requested_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_saved_routes_user ON saved_routes(user_id);
CREATE INDEX IF NOT EXISTS idx_bldg_requests_status ON building_requests(status);

CREATE TABLE IF NOT EXISTS countries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    iso_code TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    country_id INTEGER NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    region_type TEXT NOT NULL DEFAULT 'State',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (country_id) REFERENCES countries(id) ON DELETE CASCADE,
    UNIQUE (country_id, name)
);

CREATE TABLE IF NOT EXISTS cities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    country_id INTEGER NOT NULL,
    state_id INTEGER,
    district TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL COLLATE NOCASE,
    location_type TEXT NOT NULL DEFAULT 'City',
    latitude REAL,
    longitude REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (country_id) REFERENCES countries(id) ON DELETE CASCADE,
    FOREIGN KEY (state_id) REFERENCES states(id) ON DELETE SET NULL,
    UNIQUE (country_id, state_id, name)
);

CREATE TABLE IF NOT EXISTS geo_cache (
    cache_key TEXT PRIMARY KEY,
    query_type TEXT NOT NULL,
    response_json TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'OpenStreetMap',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_geo_cache_expires ON geo_cache(expires_at);

CREATE TABLE IF NOT EXISTS building_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_custom INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_states_country ON states(country_id);
CREATE INDEX IF NOT EXISTS idx_cities_country ON cities(country_id);
CREATE INDEX IF NOT EXISTS idx_cities_state ON cities(state_id);
CREATE INDEX IF NOT EXISTS idx_cities_name ON cities(name);

CREATE INDEX IF NOT EXISTS idx_floors_building ON floors(building_id);
CREATE INDEX IF NOT EXISTS idx_nodes_floor ON navigation_nodes(floor_id);
CREATE INDEX IF NOT EXISTS idx_rooms_floor ON rooms(floor_id);
CREATE INDEX IF NOT EXISTS idx_rooms_building ON rooms(building_id);
CREATE INDEX IF NOT EXISTS idx_landmarks_floor ON landmarks(floor_id);
CREATE INDEX IF NOT EXISTS idx_edges_from ON navigation_edges(from_node_id);
CREATE INDEX IF NOT EXISTS idx_edges_to ON navigation_edges(to_node_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON navigation_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON navigation_sessions(status);
CREATE INDEX IF NOT EXISTS idx_buildings_city ON buildings(city);
CREATE INDEX IF NOT EXISTS idx_buildings_status ON buildings(status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_landmarks_qr_unique ON landmarks(qr_code_value) WHERE qr_code_value IS NOT NULL AND TRIM(qr_code_value) != '';

/* ---- Smart Memory & Safety Alerts (Caregiver Settings, Scheduled Reminders, Alert History) ---- */
CREATE TABLE IF NOT EXISTS alert_settings (
    user_id INTEGER PRIMARY KEY,
    scheduled_enabled INTEGER NOT NULL DEFAULT 1,
    inactivity_enabled INTEGER NOT NULL DEFAULT 1,
    deviation_enabled INTEGER NOT NULL DEFAULT 1,
    inactivity_minutes INTEGER NOT NULL DEFAULT 5,
    inactivity_cooldown_minutes INTEGER NOT NULL DEFAULT 5,
    buzzer_enabled INTEGER NOT NULL DEFAULT 1,
    buzzer_volume REAL NOT NULL DEFAULT 0.7,
    preferred_language TEXT NOT NULL DEFAULT 'en',
    preferred_voice_key TEXT NOT NULL DEFAULT '',
    voice_rate REAL NOT NULL DEFAULT 0.95,
    voice_volume REAL NOT NULL DEFAULT 1.0,
    emergency_contact_name TEXT NOT NULL DEFAULT '',
    emergency_contact_phone TEXT NOT NULL DEFAULT '',
    emergency_contact_relation TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scheduled_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    reminder_time TEXT NOT NULL,
    days_json TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]',
    target_building_id INTEGER,
    target_node_id INTEGER,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    snooze_until TEXT,
    last_triggered_on TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (target_building_id) REFERENCES buildings(id) ON DELETE SET NULL,
    FOREIGN KEY (target_node_id) REFERENCES navigation_nodes(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    alert_type TEXT NOT NULL CHECK (alert_type IN ('scheduled', 'inactivity', 'deviation', 'test')),
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'triggered' CHECK (status IN ('triggered', 'dismissed', 'snoozed', 'resumed', 'guide_back', 'rerouted')),
    building_id INTEGER,
    node_id INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (building_id) REFERENCES buildings(id) ON DELETE SET NULL,
    FOREIGN KEY (node_id) REFERENCES navigation_nodes(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_reminders_user ON scheduled_reminders(user_id);
CREATE INDEX IF NOT EXISTS idx_alert_events_user ON alert_events(user_id);
CREATE INDEX IF NOT EXISTS idx_alert_events_created ON alert_events(created_at);
