# Contributing

Thank you for helping. App Base is the platform several products are built on, so a change here reaches all of them. Please keep changes small, tested and explained.

## Before you start

- Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the part of the code you will touch. Preserve working behaviour unless the change is about that behaviour.
- For anything larger than a fix, open an issue first and describe the problem, not only the solution.
- Security problems: do not open a public issue. Write to the maintainers privately (see [SECURITY.md](SECURITY.md)).

## Making a change

1. Branch from `develop`.
2. Run it locally ([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)).
3. Add or update tests with the change ([docs/TESTING.md](docs/TESTING.md)). A bug fix comes with a test that failed before it.
4. Run at least:
   - `cd backend && python -m pytest -q tests`
   - `cd frontend-src && npx tsc -b && npx eslint src && npx vite build`
   - the shell suites under `tests/` if you touched `docker/` or a root script.
5. Update the documentation the change affects, and add a line to [CHANGELOG.md](CHANGELOG.md) under *Unreleased*.
6. Open a merge request against `develop` that says what changed, why, and how you tested it.

## Rules the reviewers check

- Permissions are enforced on the server. Hiding a control is not a permission.
- No SQL built from input; bound parameters only.
- No secrets in code, tests, fixtures or logs. Test values must be obviously fake and refused outside `ENVIRONMENT=development`.
- Shipped migrations are never edited; add a new one.
- No new dependency without a reason in the merge request. Pin it.
- Do not describe a feature as done unless it is tested. Say *partial*, *experimental* or *not verified* when that is the truth.
- Keep platform files identical across products where possible, so fixes can be applied as patches.

## Style

- Python: `ruff check backend` (configuration in `ruff.toml`).
- TypeScript: `npx eslint src`.
- Comments explain *why*. Names and structure explain *what*.
- User-facing text: short, concrete, says what happened and what to do next.

## Licence

The repository has no licence file yet. Until the maintainers add one, contributions are accepted on the understanding that they may be published under the licence the project later adopts.
