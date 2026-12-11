-- Database Comparison Studio (dbcompare/). Idempotent: applied at every start under an advisory lock (see store.ensure_schema).
-- Large difference payloads are capped per dataset by policy (counts are always exact); see dbc_policies.max_stored_differences.

CREATE TABLE IF NOT EXISTS dbc_projects (
    id BIGSERIAL PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    owner_id INTEGER NOT NULL,
    status VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    default_source_id BIGINT,
    default_target_id BIGINT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS dbc_projects_name ON dbc_projects (owner_id, lower(name)) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS dbc_project_members (
    project_id BIGINT NOT NULL REFERENCES dbc_projects(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    role VARCHAR(8) NOT NULL CHECK (role IN ('owner', 'editor', 'viewer')),
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE IF NOT EXISTS dbc_connections (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES dbc_projects(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    engine VARCHAR(10) NOT NULL CHECK (engine IN ('postgres', 'oracle')),
    environment VARCHAR(12) NOT NULL CHECK (environment IN ('production', 'staging', 'test', 'development')),
    params JSONB NOT NULL,                 -- host, port, database | service_name | sid, username, tls, timeouts (never the password)
    secret TEXT NOT NULL DEFAULT '',       -- the password, Fernet-encrypted with ENCRYPTION_KEY (kept outside this database)
    secret_rotated_at TIMESTAMPTZ,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    last_test JSONB,
    last_ok_at TIMESTAMPTZ,
    created_by INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS dbc_connections_project ON dbc_connections (project_id) WHERE NOT archived;

CREATE TABLE IF NOT EXISTS dbc_snapshots (
    id BIGSERIAL PRIMARY KEY,
    connection_id BIGINT NOT NULL REFERENCES dbc_connections(id) ON DELETE CASCADE,
    metadata_version INTEGER NOT NULL,     -- 1, 2, 3 ... per connection
    identity JSONB NOT NULL,               -- database name, version, server
    meta JSONB NOT NULL,                   -- schemas -> tables -> columns, keys, indexes, estimates
    checksum VARCHAR(64) NOT NULL,
    table_count INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (connection_id, metadata_version)
);

CREATE TABLE IF NOT EXISTS dbc_mappings (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES dbc_projects(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    source_connection_id BIGINT NOT NULL REFERENCES dbc_connections(id),
    target_connection_id BIGINT NOT NULL REFERENCES dbc_connections(id),
    draft JSONB NOT NULL DEFAULT '{"datasets": []}'::jsonb,
    draft_version INTEGER NOT NULL DEFAULT 1,     -- optimistic concurrency for the editable draft
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_by INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dbc_mapping_versions (
    id BIGSERIAL PRIMARY KEY,
    mapping_id BIGINT NOT NULL REFERENCES dbc_mappings(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    doc JSONB NOT NULL,                    -- immutable copy of the draft at the time it was versioned
    doc_hash VARCHAR(64) NOT NULL,
    status VARCHAR(10) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'retired')),
    source_snapshot_id BIGINT REFERENCES dbc_snapshots(id),
    target_snapshot_id BIGINT REFERENCES dbc_snapshots(id),
    note TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL,
    approved_by INTEGER,
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (mapping_id, version)
);

-- learned mapping decisions (project-scoped): improve suggestions, never approve anything by themselves
CREATE TABLE IF NOT EXISTS dbc_dictionary (
    project_id BIGINT NOT NULL REFERENCES dbc_projects(id) ON DELETE CASCADE,
    src_name VARCHAR(200) NOT NULL,
    tgt_name VARCHAR(200) NOT NULL,
    accepted INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, src_name, tgt_name)
);

CREATE TABLE IF NOT EXISTS dbc_runs (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES dbc_projects(id) ON DELETE CASCADE,
    mapping_id BIGINT NOT NULL REFERENCES dbc_mappings(id),
    mapping_version_id BIGINT NOT NULL REFERENCES dbc_mapping_versions(id),
    name VARCHAR(160) NOT NULL DEFAULT '',
    config JSONB NOT NULL,                 -- datasets in scope, mode, filters, normalization, limits, snapshot strategy
    config_hash VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'queued',
    phase VARCHAR(40) NOT NULL DEFAULT '',
    progress JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary JSONB NOT NULL DEFAULT '{}'::jsonb,
    consistency JSONB NOT NULL DEFAULT '{}'::jsonb,
    warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    canon_version VARCHAR(16) NOT NULL,
    hash_alg VARCHAR(24) NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    error_code VARCHAR(40) NOT NULL DEFAULT '',
    owner VARCHAR(120) NOT NULL DEFAULT '',          -- the worker that holds it
    heartbeat_at TIMESTAMPTZ,
    idempotency_key VARCHAR(80),
    created_by INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS dbc_runs_idem ON dbc_runs (created_by, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS dbc_runs_project ON dbc_runs (project_id, id DESC);
CREATE INDEX IF NOT EXISTS dbc_runs_active ON dbc_runs (status) WHERE status IN ('queued', 'running', 'resume_requested', 'pause_requested', 'cancel_requested');

CREATE TABLE IF NOT EXISTS dbc_run_datasets (
    run_id BIGINT NOT NULL REFERENCES dbc_runs(id) ON DELETE CASCADE,
    dataset_id VARCHAR(40) NOT NULL,
    name VARCHAR(200) NOT NULL,
    status VARCHAR(12) NOT NULL DEFAULT 'pending',
    counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    partitions INTEGER NOT NULL DEFAULT 0,
    truncated BOOLEAN NOT NULL DEFAULT FALSE,
    meta JSONB NOT NULL DEFAULT '{}'::jsonb,      -- compared columns (names, types, key, mask) and the snapshots its rows were read under
    error TEXT NOT NULL DEFAULT '',
    error_code VARCHAR(40) NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    PRIMARY KEY (run_id, dataset_id)
);

CREATE TABLE IF NOT EXISTS dbc_partitions (
    run_id BIGINT NOT NULL REFERENCES dbc_runs(id) ON DELETE CASCADE,
    dataset_id VARCHAR(40) NOT NULL,
    part_no INTEGER NOT NULL,                -- -2 = source extraction, -1 = target extraction, 0..N-1 = hash buckets
    status VARCHAR(10) NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    rows BIGINT NOT NULL DEFAULT 0,
    worker VARCHAR(120) NOT NULL DEFAULT '',
    checkpoint JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    PRIMARY KEY (run_id, dataset_id, part_no)
);

CREATE TABLE IF NOT EXISTS dbc_differences (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES dbc_runs(id) ON DELETE CASCADE,
    dataset_id VARCHAR(40) NOT NULL,
    part_no INTEGER NOT NULL,
    diff_type VARCHAR(20) NOT NULL,
    key_text TEXT NOT NULL,                  -- display form of the matching key
    key_json JSONB NOT NULL,
    identity CHAR(40) NOT NULL,              -- sha1(dataset | key | type | columns): stable across runs (history)
    columns JSONB NOT NULL DEFAULT '[]'::jsonb,
    src JSONB,
    tgt JSONB,
    reviewed BOOLEAN NOT NULL DEFAULT FALSE,
    disposition VARCHAR(20) NOT NULL DEFAULT '',
    review_comment TEXT NOT NULL DEFAULT '',
    reviewed_by INTEGER,
    reviewed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS dbc_diff_browse ON dbc_differences (run_id, dataset_id, diff_type, id);
CREATE INDEX IF NOT EXISTS dbc_diff_identity ON dbc_differences (run_id, identity);

CREATE TABLE IF NOT EXISTS dbc_run_events (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT NOT NULL REFERENCES dbc_runs(id) ON DELETE CASCADE,
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    level VARCHAR(8) NOT NULL DEFAULT 'info',
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dbc_run_events_run ON dbc_run_events (run_id, id);

CREATE TABLE IF NOT EXISTS dbc_policies (
    key VARCHAR(60) PRIMARY KEY,
    value JSONB NOT NULL,
    updated_by INTEGER,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
