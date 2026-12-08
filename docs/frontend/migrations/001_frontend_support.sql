-- 001_frontend_support.sql
-- Additive migration on top of waresight/db.py SCHEMA. Run once. Needs the db.py upsert fix (add_camera/add_slot use explicit columns), already in the project zip.
-- Everything here is new tables or nullable/defaulted columns, so current code keeps working.
-- Apply inside one transaction, then INSERT the schema_version row (last statement).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------------------------------------------------------- zones, cameras, slots
CREATE TABLE IF NOT EXISTS zones (
    zone_id     TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    grid_rows   INTEGER NOT NULL DEFAULT 2 CHECK (grid_rows >= 1),
    grid_cols   INTEGER NOT NULL DEFAULT 3 CHECK (grid_cols >= 1),
    created_at  TEXT NOT NULL
);

ALTER TABLE cameras ADD COLUMN zone_id TEXT REFERENCES zones(zone_id);
ALTER TABLE cameras ADD COLUMN source_type TEXT NOT NULL DEFAULT 'upload';   -- upload | http_poll | rtsp
ALTER TABLE cameras ADD COLUMN source_url TEXT;
ALTER TABLE cameras ADD COLUMN poll_interval_s INTEGER;

ALTER TABLE slots ADD COLUMN grid_row INTEGER;   -- 0-based position inside the zone grid
ALTER TABLE slots ADD COLUMN grid_col INTEGER;

-- ---------------------------------------------------------------- frames, jobs, observations
CREATE TABLE IF NOT EXISTS frames (
    frame_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id TEXT NOT NULL REFERENCES cameras(camera_id),
    ts        TEXT NOT NULL,
    path      TEXT NOT NULL,            -- relative to WARESIGHT_MEDIA_DIR
    width     INTEGER,
    height    INTEGER,
    source    TEXT NOT NULL DEFAULT 'upload',
    simulated INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id       TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,         -- ingest_frame | reread_slot | reread_zone | demo_scenario
    camera_id    TEXT REFERENCES cameras(camera_id),
    status       TEXT NOT NULL,         -- queued | running | done | failed | cancelled
    created_by   TEXT,
    created_at   TEXT NOT NULL,
    finished_at  TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}'
);

ALTER TABLE observations ADD COLUMN frame_id  INTEGER REFERENCES frames(frame_id);
ALTER TABLE observations ADD COLUMN crop_path TEXT;
ALTER TABLE observations ADD COLUMN latency_s REAL;
ALTER TABLE observations ADD COLUMN attempts  INTEGER;
ALTER TABLE observations ADD COLUMN model     TEXT;
ALTER TABLE observations ADD COLUMN simulated INTEGER NOT NULL DEFAULT 0;
ALTER TABLE observations ADD COLUMN job_id    TEXT REFERENCES jobs(job_id);
-- A review item groups repeated sightings of the same problem instead of duplicating it:
-- review_sightings counts the frames behind the item, last_seen_at is the most recent one.
ALTER TABLE observations ADD COLUMN review_sightings INTEGER NOT NULL DEFAULT 1;
ALTER TABLE observations ADD COLUMN last_seen_at     TEXT;

CREATE TABLE IF NOT EXISTS review_resolutions (
    obs_id      INTEGER PRIMARY KEY REFERENCES observations(obs_id),
    decision    TEXT NOT NULL CHECK (decision IN ('accept','reject','edit')),
    edits_json  TEXT,
    note        TEXT,
    resolved_by TEXT NOT NULL,
    resolved_at TEXT NOT NULL
);

-- ---------------------------------------------------------------- chat and approvals
CREATE TABLE IF NOT EXISTS conversations (
    conv_id    TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT 'New chat',
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    msg_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id         TEXT NOT NULL REFERENCES conversations(conv_id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content         TEXT NOT NULL,
    context_json    TEXT,
    references_json TEXT NOT NULL DEFAULT '[]',
    usage_json      TEXT,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tool_calls (
    call_id        TEXT PRIMARY KEY,
    msg_id         INTEGER NOT NULL REFERENCES messages(msg_id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    level          TEXT NOT NULL DEFAULT 'L0' CHECK (level IN ('L0','L1','L2')),
    status         TEXT NOT NULL,       -- ok | error | pending_approval | denied
    result_json    TEXT,
    duration_ms    INTEGER,
    created_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    conv_id     TEXT NOT NULL REFERENCES conversations(conv_id) ON DELETE CASCADE,
    call_id     TEXT REFERENCES tool_calls(call_id),
    action      TEXT NOT NULL,
    args_json   TEXT NOT NULL,
    level       TEXT NOT NULL CHECK (level IN ('L1','L2')),
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied','expired')),
    decided_by  TEXT,
    decided_at  TEXT,
    created_at  TEXT NOT NULL
);

-- ---------------------------------------------------------------- alerts and notifications
CREATE TABLE IF NOT EXISTS alert_rules (
    rule_id       TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 1,
    match_json    TEXT NOT NULL,        -- {event_types[], severities[], zone_ids[], skus[]}
    channels_json TEXT NOT NULL,        -- ["in_app","slack"]
    cooldown_s    INTEGER NOT NULL DEFAULT 300,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alert_deliveries (
    delivery_id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id     TEXT REFERENCES alert_rules(rule_id) ON DELETE SET NULL,
    event_id    INTEGER REFERENCES events(event_id),
    channel     TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('sent','suppressed_shadow','suppressed_cooldown','failed')),
    detail      TEXT,
    ts          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    notif_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id   INTEGER REFERENCES events(event_id),
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    severity   TEXT NOT NULL DEFAULT 'info',
    created_at TEXT NOT NULL,
    read_at    TEXT
);

-- ---------------------------------------------------------------- pilot audit and KPIs
CREATE TABLE IF NOT EXISTS audits (
    audit_id    TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_by  TEXT,
    created_at  TEXT NOT NULL,
    sample_size INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed'))
);
CREATE TABLE IF NOT EXISTS audit_entries (
    audit_id   TEXT NOT NULL REFERENCES audits(audit_id) ON DELETE CASCADE,
    slot_id    TEXT NOT NULL REFERENCES slots(slot_id),
    ledger_json TEXT NOT NULL,          -- snapshot of the ledger when the audit was created
    truth_json  TEXT,                   -- what the auditor saw on the shelf
    match       INTEGER,                -- 1 / 0 / NULL (not checked yet)
    checked_by  TEXT,
    checked_at  TEXT,
    PRIMARY KEY (audit_id, slot_id)
);
CREATE TABLE IF NOT EXISTS locate_trials (
    trial_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    sku        TEXT,
    method     TEXT NOT NULL CHECK (method IN ('chat','manual')),
    seconds    REAL NOT NULL,
    created_by TEXT,
    created_at TEXT NOT NULL
);

-- ---------------------------------------------------------------- annotation (ground-truth builder)
CREATE TABLE IF NOT EXISTS annotation_sets (
    set_id     TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS annotation_items (
    item_id      TEXT PRIMARY KEY,
    set_id       TEXT NOT NULL REFERENCES annotation_sets(set_id) ON DELETE CASCADE,
    image_path   TEXT NOT NULL,
    pallet_count INTEGER,
    pallets_json TEXT NOT NULL DEFAULT '[]',
    notes        TEXT,
    annotator    TEXT,
    updated_at   TEXT NOT NULL
);

-- ---------------------------------------------------------------- identity, settings, audit log
CREATE TABLE IF NOT EXISTS users (
    user_id       TEXT PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('viewer','operator','reviewer','admin')),
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    key_id       TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    key_hash     TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('viewer','operator','reviewer','admin')),
    created_at   TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at   TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
    target      TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

-- ---------------------------------------------------------------- indexes
CREATE INDEX IF NOT EXISTS idx_cameras_zone      ON cameras(zone_id);
CREATE INDEX IF NOT EXISTS idx_obs_frame         ON observations(frame_id);
CREATE INDEX IF NOT EXISTS idx_obs_status        ON observations(status, obs_id);
CREATE INDEX IF NOT EXISTS idx_events_type       ON events(type, event_id);
CREATE INDEX IF NOT EXISTS idx_events_slot       ON events(slot_id, event_id);
CREATE INDEX IF NOT EXISTS idx_messages_conv     ON messages(conv_id, msg_id);
CREATE INDEX IF NOT EXISTS idx_deliveries_event  ON alert_deliveries(event_id);
CREATE INDEX IF NOT EXISTS idx_notifs_unread     ON notifications(read_at, notif_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_ts      ON audit_log(ts);

INSERT OR REPLACE INTO app_meta(key, value) VALUES ('schema_version', '2');
