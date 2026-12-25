# Architecture decision records

One file per decision that shaped the platform: the context, the decision, and what it costs. A decision that is replaced keeps its file, marked *Superseded by …*.

| # | Decision | Status |
|---|---|---|
| [0001](0001-single-host-compose-stack.md) | One host, one Docker Compose stack, offline install | Accepted |
| [0002](0002-opaque-session-tokens.md) | Opaque session tokens in Redis, not JWTs | Accepted |
| [0003](0003-backend-slots.md) | Several backend processes ("slots") with sticky placement in the token | Accepted |
| [0004](0004-separate-control-redis.md) | A separate Redis for sessions and placement | Accepted |
| [0005](0005-platform-as-template.md) | Products are copies of the platform, kept in step with patches | Accepted |
| [0006](0006-forward-only-migrations.md) | Forward-only SQL migrations applied at start-up | Accepted |
