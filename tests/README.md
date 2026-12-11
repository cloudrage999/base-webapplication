# Deployment-kit tests

Run from the repo root. Needs bash, python3, openssl and the `docker` CLI **with the compose plugin** (no daemon):

    ./tests/test_export_flow.sh      # export-for-offline.sh: bundle contents, secret leakage, unshipped-path guard
    ./tests/test_deploy_flow.sh      # fresh install, update, seeded install, legacy adoption, migration failure,
                                     # unhealthy release + rollback, refusals, manage.sh guards
    ./tests/test_transfer_flow.sh    # moving a bundle between machines: damaged packages refused
    ./tests/test_backup_layout.sh    # backup retention: age and size limits, the newest set always kept
    ./tests/test_redpanda_switch.sh  # Redpanda canary / switch / rollback
    python3 -m pytest tests/test_dockerproxy_rules.py   # the Docker API allow-list (needs haproxy)

Real-PostgreSQL drills (PostgreSQL server binaries on PATH, run as a NON-root user; no Docker):

    ./tests/test_pitr_drill.sh       # continuous WAL + base backup, restore to an exact moment, new timeline, prune
    ./tests/test_replica.sh          # hot standby entrypoint: copy, stream, restart, password kept out of the config, promote
    ./tests/test_replica_failover.sh # the real drctl.sh replica-enable/-status/-promote/-disable, incl. the volume swap

    python3 -m pytest tests/test_migrate.py   # migration runner on a throw-away Postgres (pip install pgserver pytest asyncpg)

`docker compose config` is the REAL one (so the project's real compose file is exercised); everything that needs a
daemon is simulated by tests/fakedocker/docker (state in a JSON file, every call logged so ordering can be asserted).
