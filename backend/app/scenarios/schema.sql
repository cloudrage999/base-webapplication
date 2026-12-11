-- Design Scenarios (scenarios/): idempotent, applied by scenarios.store.Store.ensure_schema() at startup
-- (this project has no migration runner, and schema.sql only runs on a brand-new Postgres volume).
-- Redis order records are short-lived and evictable, so nothing here is derived from them: evidence is the
-- raw captured responses of a run, everything else can be recomputed from it.

CREATE TABLE IF NOT EXISTS scn_scenarios (
    id SERIAL PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    owner_name VARCHAR(50),
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    shared BOOLEAN NOT NULL DEFAULT FALSE,
    current_version INTEGER NOT NULL DEFAULT 0,
    draft JSONB,
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT scn_scenarios_owner_name_unique UNIQUE (owner_id, name)
);

CREATE TABLE IF NOT EXISTS scn_versions (
    id SERIAL PRIMARY KEY,
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    spec JSONB NOT NULL,                 -- cohorts (name, recipe, seed, size), rules, policy
    orders_blob BYTEA,                   -- zlib of the frozen order messages, one per line
    orders_from INTEGER,                 -- when the orders did not change: the version holding them
    order_count INTEGER NOT NULL,
    spec_hash VARCHAR(40),
    orders_hash VARCHAR(40),
    note TEXT NOT NULL DEFAULT '',
    created_by VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT scn_versions_unique UNIQUE (scenario_id, version)
);

CREATE TABLE IF NOT EXISTS scn_runs (
    id VARCHAR(36) PRIMARY KEY,
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    username VARCHAR(50),
    hub_name VARCHAR(100),
    target VARCHAR(20) NOT NULL DEFAULT 'hub',      -- hub | sim-clean | sim-mutated
    build_label VARCHAR(120) NOT NULL DEFAULT '',
    purpose VARCHAR(20) NOT NULL DEFAULT 'design',  -- design | regression | certify
    campaign_id INTEGER,
    certify_group VARCHAR(36),
    status VARCHAR(20) NOT NULL DEFAULT 'queued',
    phase VARCHAR(30) NOT NULL DEFAULT '',
    error TEXT,
    order_count INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    responses BIGINT NOT NULL DEFAULT 0,
    expected_total BIGINT,
    options JSONB,
    blocks JSONB,
    env JSONB,
    summary JSONB,
    rule_results JSONB,
    verdict JSONB,
    evidence_bytes BIGINT NOT NULL DEFAULT 0,
    evidence_chunks INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS scn_runs_scenario_idx ON scn_runs (scenario_id, started_at DESC);
CREATE INDEX IF NOT EXISTS scn_runs_campaign_idx ON scn_runs (campaign_id);

CREATE TABLE IF NOT EXISTS scn_evidence (
    run_id VARCHAR(36) NOT NULL REFERENCES scn_runs(id) ON DELETE CASCADE,
    kind VARCHAR(48) NOT NULL,           -- responses | grade:<policy hash>
    seq INTEGER NOT NULL,
    nrows INTEGER NOT NULL DEFAULT 0,
    data BYTEA NOT NULL,
    PRIMARY KEY (run_id, kind, seq)
);

CREATE TABLE IF NOT EXISTS scn_baselines (
    id SERIAL PRIMARY KEY,
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    run_id VARCHAR(36) NOT NULL REFERENCES scn_runs(id),
    run2_id VARCHAR(36) REFERENCES scn_runs(id),    -- the second clean run that certified it
    certified BOOLEAN NOT NULL DEFAULT FALSE,
    build_label VARCHAR(120) NOT NULL DEFAULT '',
    approved_by VARCHAR(50),
    approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reason TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    known_issue JSONB,                   -- {reference, expires, acknowledged_by, rules:[...]}
    policy_hash VARCHAR(40),
    summary JSONB
);
CREATE INDEX IF NOT EXISTS scn_baselines_scenario_idx ON scn_baselines (scenario_id, approved_at DESC);

CREATE TABLE IF NOT EXISTS scn_campaigns (
    id SERIAL PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    owner_name VARCHAR(50),
    name VARCHAR(120) NOT NULL,
    build_label VARCHAR(120) NOT NULL DEFAULT '',
    hub_name VARCHAR(100),
    target VARCHAR(20) NOT NULL DEFAULT 'hub',
    status VARCHAR(20) NOT NULL DEFAULT 'queued',   -- queued running awaiting_reset done error cancelled
    suite JSONB NOT NULL,                -- [{scenario_id, name}]
    results JSONB NOT NULL DEFAULT '[]'::jsonb,
    current_index INTEGER NOT NULL DEFAULT 0,
    options JSONB,
    summary JSONB,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS scn_campaigns_created_idx ON scn_campaigns (created_at DESC);

ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS name VARCHAR(160) NOT NULL DEFAULT '';
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '';
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS kind VARCHAR(12) NOT NULL DEFAULT 'run';
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS timeline JSONB
;

CREATE TABLE IF NOT EXISTS scn_groups (
    id SERIAL PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    owner_name VARCHAR(50),
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    items JSONB NOT NULL DEFAULT '[]'::jsonb,       -- ordered [{scenario_id}]
    shared BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT scn_groups_owner_name_unique UNIQUE (owner_id, name)
);
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS manual JSONB;
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS repeat_group VARCHAR(36);
CREATE INDEX IF NOT EXISTS scn_runs_repeat_idx ON scn_runs (repeat_group);

-- baselines as links: a run may be compared against any finished run (default: the scenario's base run)
ALTER TABLE scn_runs ADD COLUMN IF NOT EXISTS base_run_id VARCHAR(36);
ALTER TABLE scn_scenarios ADD COLUMN IF NOT EXISTS base_run_id VARCHAR(36);
CREATE INDEX IF NOT EXISTS scn_runs_base_idx ON scn_runs (base_run_id);

-- expected behaviour per order (pass = a 0172 arrives, fail = a 0144/0147 arrives), per scenario version
CREATE TABLE IF NOT EXISTS scn_expected (
    scenario_id INTEGER NOT NULL REFERENCES scn_scenarios(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    data JSONB NOT NULL,
    updated_by VARCHAR(50),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (scenario_id, version)
);
