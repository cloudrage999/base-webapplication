-- backend/schema.sql
-- ============================================================================
-- item 18-1 (2026-08): this is now the ONLY schema file in the project --
-- the migrations/ folder (000_initial_schema.sql + 001_add_security_tables.py
-- + its own README) has been removed. This file already contained every
-- table/column 001 used to add (must_change_password, user_db_configs,
-- password_history, audit_log, app_config) -- verified before deleting
-- anything, not assumed -- so 001 was genuinely redundant for a fresh
-- install, and per your note that the migration has already been applied
-- to the live database, there's no reason to keep a migration-sequence
-- concept around for a single-schema project.
--
-- Applied automatically by docker-compose.yml's postgres service via
-- docker-entrypoint-initdb.d on a BRAND NEW postgres volume only -- it has
-- no effect against an existing database with data already in its volume
-- (that's standard Postgres init-script behavior, not specific to this
-- file). After this runs, use scripts/reset_admin_password.py to create
-- the initial admin login (see that script's own docstring).
-- ============================================================================
-- Secure password handling
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,  -- Bcrypt hash
    role VARCHAR(20) NOT NULL DEFAULT 'user',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    last_login TIMESTAMP WITH TIME ZONE,
    is_active BOOLEAN DEFAULT TRUE,
    -- SECURITY (2026-07): forced password change after admin create/reset
    must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
    mfa_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    mfa_secret TEXT,
    mfa_recovery TEXT,
    mfa_enrolled_at TIMESTAMPTZ,
    CONSTRAINT users_role_check CHECK (role IN ('user', 'admin'))
);

CREATE TABLE IF NOT EXISTS hub_configs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    hub_name VARCHAR(100) NOT NULL,
    server_ip VARCHAR(45) NOT NULL,
    sender_port INTEGER NOT NULL,
    receiver_port INTEGER NOT NULL,
    sender_username VARCHAR(100) NOT NULL,
    sender_password_encrypted TEXT NOT NULL,  -- Fernet encrypted
    receiver_username VARCHAR(100) NOT NULL,
    receiver_password_encrypted TEXT NOT NULL,  -- Fernet encrypted
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    -- NOTE (2026-07): this table used to also carry db_name / db_server_ip /
    -- db_port / db_sid / db_username / db_password_encrypted for a
    -- per-hub Oracle connection. That design changed: Oracle refdata is
    -- now a single GLOBAL configuration shared by every user, stored in
    -- Redis (see main.py: REDIS_DB_CONFIG_KEY / _load_global_db_config /
    -- save_db_config), not a Postgres column at all. Deliberately not
    -- declared here anymore -- matches the current models.py HubConfig.
    CONSTRAINT hub_configs_user_hub_unique UNIQUE(user_id, hub_name)
);


CREATE TABLE IF NOT EXISTS order_counters (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    last_counter BIGINT DEFAULT 0,
    updated_at TIMESTAMP DEFAULT NOW()
);

-- PER-USER ORACLE DB CONFIG (2026-07, multi-set): a user can save several
-- named DB config sets (like several hub configs) and mark exactly one
-- active at a time. Not a "connection" the way a hub session is: no
-- connect/disconnect state, just credentials used to open a query when
-- needed.
CREATE TABLE IF NOT EXISTS user_db_configs (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    config_name VARCHAR(100) NOT NULL,
    db_name VARCHAR(100),
    db_server_ip VARCHAR(255),
    db_port INTEGER DEFAULT 1521,
    db_sid VARCHAR(100),
    db_connect_type VARCHAR(10) NOT NULL DEFAULT 'auto',
    db_dsn VARCHAR(2000),
    db_auth_mode VARCHAR(10) NOT NULL DEFAULT 'default',
    db_client_mode VARCHAR(10) NOT NULL DEFAULT 'auto',
    db_protocol VARCHAR(5) NOT NULL DEFAULT 'tcp',
    db_ssl_dn_match BOOLEAN NOT NULL DEFAULT TRUE,
    db_wallet_location VARCHAR(255),
    db_connect_timeout INTEGER NOT NULL DEFAULT 10,
    db_username VARCHAR(100),
    db_password_encrypted TEXT,  -- Fernet encrypted
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    CONSTRAINT user_db_configs_user_name_unique UNIQUE(user_id, config_name)
);
CREATE INDEX IF NOT EXISTS idx_user_db_configs_user_id ON user_db_configs(user_id);

-- SECURITY/CONFIG (2026-07): password history, audit log, app config -------

CREATE TABLE IF NOT EXISTS password_history (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    password_hash VARCHAR(255) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_password_history_user_id ON password_history(user_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username VARCHAR(50),
    event_type VARCHAR(50) NOT NULL,
    severity VARCHAR(20) DEFAULT 'info',
    detail TEXT,
    ip_address VARCHAR(45),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_audit_log_user_id ON audit_log(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_event_type ON audit_log(event_type);
CREATE INDEX IF NOT EXISTS idx_audit_log_created_at ON audit_log(created_at);

CREATE TABLE IF NOT EXISTS app_config (
    key VARCHAR(100) PRIMARY KEY,
    value TEXT,
    is_secret BOOLEAN NOT NULL DEFAULT FALSE,
    description VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_by VARCHAR(50)
);

-- Create indexes
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE INDEX IF NOT EXISTS idx_hub_configs_user_id ON hub_configs(user_id);
CREATE INDEX IF NOT EXISTS idx_hub_configs_hub_name ON hub_configs(hub_name);

-- Don't insert default users here -- run scripts/reset_admin_password.py
-- after this schema is applied to create the initial admin login.
-- 2026-11: per-hub profile / rate limit / fault-injection opt-in (also shipped as migrations/0002 for existing databases)
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS window_size INTEGER;
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_limit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_burst INTEGER NOT NULL DEFAULT 0;
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS hub_rate_limit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_mode VARCHAR(10) NOT NULL DEFAULT 'shape';
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS profile VARCHAR(20) NOT NULL DEFAULT 'custom';
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS allow_fault_injection BOOLEAN NOT NULL DEFAULT FALSE;

-- Market View chart history (also created on first use by market_history.py)
CREATE TABLE IF NOT EXISTS mv_ticks (
    isin TEXT NOT NULL, ts TIMESTAMPTZ NOT NULL,
    last DOUBLE PRECISION, bid DOUBLE PRECISION, ask DOUBLE PRECISION,
    bq DOUBLE PRECISION NOT NULL DEFAULT 0, aq DOUBLE PRECISION NOT NULL DEFAULT 0,
    lv JSONB, PRIMARY KEY (isin, ts));
