-- Per-hub profile (window, rate), per-user/per-hub rate limiting, and the per-hub fault-injection opt-in.
-- Backward compatible: every new column has a default that reproduces the previous behaviour
-- (global MMTP_WINDOW_SIZE, no rate limit, no fault injection).
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS window_size INTEGER;                              -- NULL = use the global MMTP_WINDOW_SIZE
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_limit INTEGER NOT NULL DEFAULT 0;            -- orders/second for this user on this hub; 0 = unlimited
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_burst INTEGER NOT NULL DEFAULT 0;            -- bucket size; 0 = one second of rate
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS hub_rate_limit INTEGER NOT NULL DEFAULT 0;        -- orders/second shared by everyone on this hub login; 0 = unlimited
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS rate_mode VARCHAR(10) NOT NULL DEFAULT 'shape';   -- shape (delay) | refuse (reject the excess)
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS profile VARCHAR(20) NOT NULL DEFAULT 'custom';    -- custom | app | cap (a preset the form applied; informational)
ALTER TABLE hub_configs ADD COLUMN IF NOT EXISTS allow_fault_injection BOOLEAN NOT NULL DEFAULT FALSE;
