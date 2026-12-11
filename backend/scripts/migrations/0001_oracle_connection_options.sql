-- Oracle DB configuration: connection style, login mode, driver mode, TLS, timeout.
-- Backward compatible: every new column has a default that reproduces the previous behaviour
-- (SID if given else service name, normal login, auto driver mode, plain TCP, 10 s connect timeout).
ALTER TABLE user_db_configs ALTER COLUMN db_server_ip TYPE VARCHAR(255);
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_connect_type VARCHAR(10) NOT NULL DEFAULT 'auto';
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_dsn VARCHAR(2000);
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_auth_mode VARCHAR(10) NOT NULL DEFAULT 'default';
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_client_mode VARCHAR(10) NOT NULL DEFAULT 'auto';
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_protocol VARCHAR(5) NOT NULL DEFAULT 'tcp';
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_ssl_dn_match BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_wallet_location VARCHAR(255);
ALTER TABLE user_db_configs ADD COLUMN IF NOT EXISTS db_connect_timeout INTEGER NOT NULL DEFAULT 10;
