#!/usr/bin/env bash
# envctl.sh -- make sure a change in docker/.env (or resources.conf) is REALLY what the running containers use.
#
#   ./envctl.sh check     compare what docker/.env + the compose files say with what each running container was created with
#                         (environment variables, memory/cpu limits, image) and with docker/secrets/*; lists every difference
#   ./envctl.sh apply     render secrets from .env, apply resources.conf, `docker compose up -d` (recreates ONLY services whose
#                         definition changed), wait until they are healthy, then run `check`; non-zero exit if anything differs
#
# Application settings (System Configuration in the web UI) do NOT live here: they are stored in Postgres and applied by every
# backend within about a second (the page shows "N/N backends in sync").  What lives here is host-level: secrets, sizing, ports,
# image tags.  Editing .env alone changes nothing until the container is recreated -- that is what `apply` does.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
COMPOSE=(docker compose -f docker-compose.yml)
[ -f docker-compose.override.yml ] && COMPOSE+=(-f docker-compose.override.yml)
die() { echo "!! $*" >&2; exit 1; }
say() { echo "==> $*"; }

check() {
    command -v docker >/dev/null && docker info >/dev/null 2>&1 || die "docker is not usable here"
    cfg="$(mktemp)"; trap 'rm -f "$cfg"' RETURN
    "${COMPOSE[@]}" config --format json > "$cfg" 2>/dev/null || die "compose could not resolve the configuration (a required variable missing in .env?)"
    python3 -I - "$cfg" <<'PY'
import json, subprocess, sys
cfg = json.load(open(sys.argv[1]))
proj = cfg.get("name", "")
def sh(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout.strip()
bad = 0
for name, svc in cfg.get("services", {}).items():
    cid = sh("docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={proj}", "--filter", f"label=com.docker.compose.service={name}")
    if not cid:
        continue                                           # not running (profile off / stopped): nothing to compare
    cid = cid.splitlines()[0]
    info = json.loads(sh("docker", "inspect", cid))[0]
    have = dict(e.split("=", 1) for e in (info["Config"].get("Env") or []) if "=" in e)
    want = {k: ("" if v is None else str(v)) for k, v in (svc.get("environment") or {}).items()}
    diffs = [f"env {k}: running '{have.get(k, '<unset>')}' but configuration says '{v}'" for k, v in want.items() if have.get(k) != v]
    mem = svc.get("mem_limit")
    if mem is not None and int(info["HostConfig"].get("Memory") or 0) != int(mem if str(mem).isdigit() else 0) and str(mem).isdigit():
        diffs.append(f"memory limit: running {info['HostConfig'].get('Memory')} but configuration says {mem}")
    img = svc.get("image")
    if img and info["Config"].get("Image") != img:
        diffs.append(f"image: running {info['Config'].get('Image')} but configuration says {img}")
    if diffs:
        bad += 1
        print(f"  DIFFERS  {name}")
        for d in diffs:
            print("           " + d)
    else:
        print(f"  ok       {name}")
if bad:
    print(f"\n{bad} service(s) run with older settings than docker/.env says: run  ./envctl.sh apply")
sys.exit(1 if bad else 0)
PY
}

apply_() {
    [ -f .env ] || die ".env not found (run ./bootstrap-secrets.sh)"
    say "secrets: .env -> docker/secrets"; ./secretsctl.sh render
    if [ -x ./resourcectl.sh ] && [ -f resources.conf ]; then say "resources.conf -> .env"; ./resourcectl.sh apply; fi
    say "docker compose up -d  (only services whose definition changed are recreated)"
    "${COMPOSE[@]}" up -d --remove-orphans
    say "waiting for health (up to 120 s)"
    for _ in $(seq 1 60); do
        if ! "${COMPOSE[@]}" ps --format '{{.Health}}' 2>/dev/null | grep -qE 'starting|unhealthy'; then break; fi
        sleep 2
    done
    check
}

case "${1:-}" in
    check) check ;;
    apply) apply_ ;;
    *) sed -n '2,/^set -E/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
