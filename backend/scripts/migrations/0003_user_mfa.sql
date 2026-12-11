-- Multi-factor sign-in (TOTP, RFC 6238). Expand-only: new nullable / defaulted columns; older releases ignore them.
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_secret text;            -- encrypted with ENCRYPTION_KEY, never sent to a browser
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_recovery text;          -- JSON list of SHA-256 hashes of unused recovery codes
ALTER TABLE users ADD COLUMN IF NOT EXISTS mfa_enrolled_at timestamptz;
