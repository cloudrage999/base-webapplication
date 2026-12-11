-- Team Workspace (workspace/): idempotent, applied by workspace.store.Store.ensure_schema() at startup
-- (this project has no migration runner). Statements are separated by a line holding only "-- GO" because
-- the trigger function body contains semicolons.
-- Nothing here stores secrets or credentials: shares hold only item type + id + a snapshot title.

CREATE TABLE IF NOT EXISTS ws_groups (
    id SERIAL PRIMARY KEY,
    name VARCHAR(80) NOT NULL,
    description VARCHAR(1000) NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL,
    created_by_name VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE UNIQUE INDEX IF NOT EXISTS ws_groups_name_uq ON ws_groups (lower(name))
-- GO
CREATE TABLE IF NOT EXISTS ws_members (
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    username VARCHAR(50) NOT NULL,
    role VARCHAR(12) NOT NULL CHECK (role IN ('Admin','Maintainer','Tester','Analyst','Viewer')),
    added_by INTEGER,
    added_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (group_id, user_id)
)
-- GO
CREATE INDEX IF NOT EXISTS ws_members_user ON ws_members (user_id)
-- GO
CREATE TABLE IF NOT EXISTS ws_shares (
    id SERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    item_type VARCHAR(20) NOT NULL CHECK (item_type IN ('orders_file','scenario','run','comparison','config')),
    item_ref VARCHAR(120) NOT NULL,
    title VARCHAR(200) NOT NULL,
    permission VARCHAR(10) NOT NULL CHECK (permission IN ('view','comment','edit')),
    shared_by INTEGER NOT NULL,
    shared_by_name VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ws_shares_uq UNIQUE (group_id, item_type, item_ref)
)
-- GO
CREATE TABLE IF NOT EXISTS ws_threads (
    id SERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    title VARCHAR(200) NOT NULL,
    target_type VARCHAR(20) NOT NULL CHECK (target_type IN ('scenario','run','comparison','time_range','generic')),
    target_ref VARCHAR(120),
    t_from_s DOUBLE PRECISION,
    t_to_s DOUBLE PRECISION,
    status VARCHAR(10) NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
    created_by INTEGER NOT NULL,
    created_by_name VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_by_name VARCHAR(50),
    resolved_at TIMESTAMPTZ
)
-- GO
CREATE INDEX IF NOT EXISTS ws_threads_group ON ws_threads (group_id, updated_at DESC)
-- GO
CREATE TABLE IF NOT EXISTS ws_tasks (
    id SERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    title VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    assignee_id INTEGER,
    assignee_name VARCHAR(50),
    priority VARCHAR(8) NOT NULL DEFAULT 'med' CHECK (priority IN ('low','med','high','urgent')),
    status VARCHAR(8) NOT NULL DEFAULT 'todo' CHECK (status IN ('todo','doing','blocked','done')),
    due_date DATE,
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by INTEGER NOT NULL,
    created_by_name VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_tasks_group ON ws_tasks (group_id, status)
-- GO
CREATE TABLE IF NOT EXISTS ws_comments (
    id SERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    thread_id INTEGER REFERENCES ws_threads(id) ON DELETE CASCADE,
    task_id INTEGER REFERENCES ws_tasks(id) ON DELETE CASCADE,
    parent_id INTEGER REFERENCES ws_comments(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL,
    author_name VARCHAR(50),
    body TEXT NOT NULL,
    mentions JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ws_comments_one_parent CHECK ((thread_id IS NULL) <> (task_id IS NULL))
)
-- GO
CREATE INDEX IF NOT EXISTS ws_comments_thread ON ws_comments (thread_id, id)
-- GO
CREATE INDEX IF NOT EXISTS ws_comments_task ON ws_comments (task_id, id)
-- GO
CREATE TABLE IF NOT EXISTS ws_notifications (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    group_id INTEGER,
    kind VARCHAR(12) NOT NULL,
    ref_type VARCHAR(12),
    ref_id INTEGER,
    actor_name VARCHAR(50),
    text VARCHAR(300) NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_notif_user ON ws_notifications (user_id, is_read, id DESC)
-- GO
CREATE TABLE IF NOT EXISTS ws_activity (
    id BIGSERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    actor_id INTEGER,
    actor_name VARCHAR(50),
    verb VARCHAR(30) NOT NULL,
    ref_type VARCHAR(12),
    ref_id INTEGER,
    summary VARCHAR(300) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_activity_group ON ws_activity (group_id, id DESC)
-- GO
-- Append-only: no foreign keys (rows outlive deleted groups/items) and a trigger that refuses change.
CREATE TABLE IF NOT EXISTS ws_audit (
    id BIGSERIAL PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    actor_id INTEGER,
    actor_name VARCHAR(50),
    action VARCHAR(40) NOT NULL,
    group_id INTEGER,
    ref_type VARCHAR(12),
    ref_id VARCHAR(120),
    detail JSONB NOT NULL DEFAULT '{}'::jsonb
)
-- GO
CREATE INDEX IF NOT EXISTS ws_audit_group ON ws_audit (group_id, id DESC)
-- GO
CREATE OR REPLACE FUNCTION ws_audit_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'ws_audit is append-only';
END;
$$ LANGUAGE plpgsql
-- GO
DROP TRIGGER IF EXISTS ws_audit_no_change ON ws_audit
-- GO
CREATE TRIGGER ws_audit_no_change BEFORE UPDATE OR DELETE ON ws_audit FOR EACH ROW EXECUTE PROCEDURE ws_audit_immutable()
-- GO
DROP TRIGGER IF EXISTS ws_audit_no_truncate ON ws_audit
-- GO
CREATE TRIGGER ws_audit_no_truncate BEFORE TRUNCATE ON ws_audit FOR EACH STATEMENT EXECUTE PROCEDURE ws_audit_immutable()
-- GO
-- ===== v11: shared library (real content, never secrets) and chat =====
CREATE TABLE IF NOT EXISTS ws_items (
    id BIGSERIAL PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES ws_groups(id) ON DELETE CASCADE,
    kind VARCHAR(16) NOT NULL CHECK (kind IN ('orders_file','scenario','hub_config','db_config','note','file')),
    title VARCHAR(200) NOT NULL,
    description VARCHAR(2000) NOT NULL DEFAULT '',
    payload JSONB,
    filename VARCHAR(200),
    size_bytes BIGINT NOT NULL DEFAULT 0,
    stored_bytes BIGINT NOT NULL DEFAULT 0,
    line_count BIGINT,
    sha256 VARCHAR(64),
    imports INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL,
    created_by_name VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_items_group ON ws_items (group_id, id DESC)
-- GO
CREATE TABLE IF NOT EXISTS ws_item_blobs (
    item_id BIGINT PRIMARY KEY REFERENCES ws_items(id) ON DELETE CASCADE,
    data BYTEA NOT NULL
)
-- GO
CREATE TABLE IF NOT EXISTS ws_chat (
    id BIGSERIAL PRIMARY KEY,
    channel VARCHAR(40) NOT NULL,
    group_id INTEGER REFERENCES ws_groups(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL,
    author_name VARCHAR(50),
    kind VARCHAR(8) NOT NULL DEFAULT 'text' CHECK (kind IN ('text','item','task','result','system')),
    body VARCHAR(4000) NOT NULL DEFAULT '',
    ref_type VARCHAR(12),
    ref_id BIGINT,
    meta JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_chat_channel ON ws_chat (channel, id DESC)
-- GO
CREATE TABLE IF NOT EXISTS ws_chat_reads (
    channel VARCHAR(40) NOT NULL,
    user_id INTEGER NOT NULL,
    last_id BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (channel, user_id)
)
-- GO
ALTER TABLE ws_groups ADD COLUMN IF NOT EXISTS kind VARCHAR(8) NOT NULL DEFAULT 'normal'
-- GO
ALTER TABLE ws_groups ADD COLUMN IF NOT EXISTS owner_user_id INTEGER
-- GO
CREATE UNIQUE INDEX IF NOT EXISTS ws_groups_one_admins ON ws_groups ((1)) WHERE kind = 'admins'
-- GO
CREATE UNIQUE INDEX IF NOT EXISTS ws_groups_one_per_user ON ws_groups (owner_user_id) WHERE kind = 'user'

-- GO
CREATE TABLE IF NOT EXISTS ws_profiles (
    user_id INTEGER PRIMARY KEY,
    display_name VARCHAR(60) NOT NULL DEFAULT '',
    job_title VARCHAR(80) NOT NULL DEFAULT '',
    bio VARCHAR(500) NOT NULL DEFAULT '',
    avatar_emoji VARCHAR(8) NOT NULL DEFAULT '',
    avatar_color VARCHAR(16) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)

-- GO
CREATE TABLE IF NOT EXISTS ws_avatars (
    user_id INTEGER PRIMARY KEY,
    mime VARCHAR(30) NOT NULL,
    size_bytes INTEGER NOT NULL,
    data BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE TABLE IF NOT EXISTS ws_chat_hidden (
    user_id INTEGER NOT NULL,
    message_id BIGINT NOT NULL REFERENCES ws_chat(id) ON DELETE CASCADE,
    hidden_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, message_id)
)
-- GO
CREATE TABLE IF NOT EXISTS ws_user_quota (
    user_id INTEGER PRIMARY KEY,
    quota_bytes BIGINT NOT NULL CHECK (quota_bytes >= 0),
    set_by VARCHAR(50),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_items_creator ON ws_items (created_by)

-- GO
ALTER TABLE ws_chat ADD COLUMN IF NOT EXISTS edited_at TIMESTAMPTZ
-- GO
ALTER TABLE ws_chat ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ
-- GO
ALTER TABLE ws_chat ADD COLUMN IF NOT EXISTS reply_to BIGINT
-- GO
ALTER TABLE ws_chat ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMPTZ
-- GO
CREATE TABLE IF NOT EXISTS ws_chat_reactions (
    message_id BIGINT NOT NULL REFERENCES ws_chat(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    emoji VARCHAR(16) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (message_id, user_id, emoji)
)
-- GO
CREATE INDEX IF NOT EXISTS ws_chat_pinned ON ws_chat (channel) WHERE pinned_at IS NOT NULL
-- GO
CREATE TABLE IF NOT EXISTS ws_chat_files (
    id BIGSERIAL PRIMARY KEY,
    channel VARCHAR(40) NOT NULL,
    uploader_id INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    mime VARCHAR(100) NOT NULL DEFAULT 'application/octet-stream',
    size_bytes BIGINT NOT NULL,
    stored_bytes BIGINT NOT NULL,
    gz BOOLEAN NOT NULL DEFAULT TRUE,
    sha256 CHAR(64),
    data BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
-- GO
CREATE INDEX IF NOT EXISTS ws_chat_files_uploader ON ws_chat_files (uploader_id)
-- GO
CREATE INDEX IF NOT EXISTS ws_chat_files_channel ON ws_chat_files (channel)
-- GO
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ws_tasks_status_check' AND conrelid = 'ws_tasks'::regclass AND pg_get_constraintdef(oid) LIKE '%review%') THEN
        ALTER TABLE ws_tasks DROP CONSTRAINT IF EXISTS ws_tasks_status_check;
        ALTER TABLE ws_tasks ADD CONSTRAINT ws_tasks_status_check CHECK (status IN ('todo','doing','blocked','review','done'));
    END IF;
END
$$
-- GO
ALTER TABLE ws_tasks ADD COLUMN IF NOT EXISTS result_note TEXT NOT NULL DEFAULT ''
-- GO
ALTER TABLE ws_tasks ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ
-- GO
ALTER TABLE ws_tasks ADD COLUMN IF NOT EXISTS reviewed_by_name VARCHAR(50)
-- GO
ALTER TABLE ws_tasks ADD COLUMN IF NOT EXISTS review_note TEXT NOT NULL DEFAULT ''
-- GO
ALTER TABLE ws_tasks ADD COLUMN IF NOT EXISTS submitted_by INTEGER
-- GO
-- Database Comparison Studio diff reports (2026-11): widen the kind check on existing databases too
ALTER TABLE ws_items DROP CONSTRAINT IF EXISTS ws_items_kind_check
-- GO
ALTER TABLE ws_items ADD CONSTRAINT ws_items_kind_check CHECK (kind IN ('orders_file','scenario','hub_config','db_config','note','file','db_diff_report'))
