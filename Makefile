# make <target>   (works on any Linux box; same gates as CI)
.PHONY: ci test lint audit infra frontend nginx-test bundle secrets help release clean
help:           ## list targets
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*##/ -/'
ci:             ## everything available locally (backend, frontend, infra, security)
	scripts/ci-local.sh
test:           ## backend tests (start Redis first: redis-server --port 6390 --save "" --daemonize yes)
	cd backend/app && ENVIRONMENT=development python3 -m pytest ../tests -q -W ignore
lint:           ## ruff (real bugs only)
	ruff check backend
audit:          ## known vulnerabilities in Python and npm dependencies
	scripts/ci-local.sh backend && scripts/ci-local.sh frontend
infra:          ## shellcheck, hadolint, yamllint, compose config, nginx -t, promtool
	scripts/ci-local.sh infra
frontend:       ## typecheck + build + contrast + npm audit
	scripts/ci-local.sh frontend
bundle:         ## offline update bundle for the air-gapped server
	./export-for-offline.sh
secrets:        ## create/verify docker/.env secrets
	cd docker && ./bootstrap-secrets.sh && ./bootstrap-secrets.sh --check

release:        ## ONE package for any server: build/marketsim-release_<version>.tar.gz (see make-release.sh)
	./make-release.sh

clean:          ## remove generated artefacts (build/, bundles, transfer folders, caches); never touches data or secrets
	rm -rf build offline-bundle_* marketsim-transfer_* marketsim-release_* performance .ruff_cache .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
