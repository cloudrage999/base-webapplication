# Database migrations

Put one `.sql` file per schema change here, named `NNNN_what_it_does.sql`
(`0001_add_user_theme.sql`, `0002_...`). Numbers 0001-0499 belong to the App Base
platform; a product numbers its own migrations from 0500 up, so platform
migrations can be added to every product without a clash. `migrate.py` applies the ones a
database has not seen yet, in order, each in its own transaction; the deploy
script runs it automatically after taking a backup and before switching the
backends to the new version.

Rules that keep updates safe:
1. **Never edit a migration after it has shipped.** Its checksum is recorded;
   an edited file is refused. Fix forward with a new file.
2. **Make changes backward compatible ("expand, then contract").** Add columns
   with defaults / nullable, add tables; do not drop or rename in the same
   release that stops using them. Then a rollback to the previous release still
   runs against the migrated database.
3. **Idempotent where cheap**: `ADD COLUMN IF NOT EXISTS`, `CREATE TABLE IF NOT EXISTS`.
4. Do not edit `backend/schema.sql` to change an existing deployment -- it only
   runs on an empty database. (Keep it as the baseline for brand-new installs and
   put the same change in a migration.)

Example `0001_add_user_theme.sql`:

    ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_theme text NOT NULL DEFAULT 'system';

## Automatic at startup
The backend runs this same runner when it starts (`app/auto_migrate.py`), so recreating the containers on an existing database brings the schema up to date
by itself. It is safe with several backends (advisory lock) and idempotent. Set `AUTO_MIGRATE=0` to turn it off and use `./manage.sh migrate` instead.
