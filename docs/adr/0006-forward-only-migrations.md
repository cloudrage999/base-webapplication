# 0006 Forward-only SQL migrations applied at start-up

Status: Accepted

## Context

Updates happen on servers without a DBA, often unattended. A rollback must be possible without a database restore in the common case.

## Decision

`backend/schema.sql` creates a brand-new database. Every later change is a numbered SQL file in `backend/scripts/migrations/`, applied once, in order, each in its own transaction, and recorded with its checksum (`scripts/migrate.py`). The installer takes a verified backup first; the backend also applies pending migrations at start-up (`AUTO_MIGRATE=1`). Changes are backward compatible ("expand, then contract").

## Consequences

- An edited, already-shipped migration is refused.
- A rollback runs the old code against the migrated schema; if that is not possible, the pre-update backup is restored.
- There are no down-migrations.
