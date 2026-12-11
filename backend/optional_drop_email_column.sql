-- OPTIONAL: run this by hand only if you want the `email` column
-- physically removed from Postgres, not just unused by the app.
--
-- The app itself (models.py, main.py, admin.js) no longer reads, writes,
-- or displays this column as of the 2026-09 input-bounds pass -- leaving
-- the column in place is completely harmless, since nothing touches it
-- anymore. This script is only for a genuinely clean schema, e.g. before
-- taking a fresh export for a new offline deployment.
--
-- This is NOT run automatically by anything -- this project deliberately
-- has no migration runner (see schema.sql's own header comment), and
-- dropping a live column is a one-way action better left to you to run
-- deliberately, on a database you've backed up first.
--
-- Usage:
--   docker exec -i marketsim-postgres psql -U postgres -d trading_db \
--     < optional_drop_email_column.sql

ALTER TABLE users DROP COLUMN IF EXISTS email;
