-- Audit events: correlation id, category, target, outcome, session id, and a hash chain for tamper evidence.
-- Existing rows keep NULL hashes ("unchained"); the chain starts with the first event written after this migration.
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS correlation_id VARCHAR(64);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS category VARCHAR(30);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS target VARCHAR(200);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS outcome VARCHAR(20);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS session_id VARCHAR(64);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS prev_hash VARCHAR(64);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS row_hash VARCHAR(64);
CREATE INDEX IF NOT EXISTS idx_audit_log_correlation ON audit_log(correlation_id) WHERE correlation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_audit_log_session ON audit_log(session_id) WHERE session_id IS NOT NULL;
